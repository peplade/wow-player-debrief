#!/usr/bin/env python3
"""verify.py — GATE de vérification du pipeline Player-CR, class-agnostic.

PORT générique fusionné de ~/raids/jakpit-warlock/{verify.py, verify_gate3_phases.py}.
Remplace tout ID/nom/boss-list warlock par le registre via prcr ; lit les digests via ctx.dig ;
re-dérive depuis raid.db (jp_*/tp_* via phaselib) — on NE FAIT PAS CONFIANCE, on PROUVE.

Ce fichier orchestre TROIS gates (cf WORKFLOW.md étapes 1+3) et rend un verdict + un rapport :

  GATE 1 — INVARIANTS DE BALANCE (résiduel de l'étape 1, BLOCKER si déséquilibre)
    • coverage.kills (Σ n_kills_chosen)  ==  lignes jp_kill  ==  digests rendus
    • nb boss couverts  ==  nb (boss,diff) jp_kill  ==  nb dossiers  ==  nb cartes phases_v2
                         ==  nb boss foundation  ==  nb entrées phases_v2.standing
    • top-20 demandé  ==  parses fetchées (tp_kill par cohorte == cohort.n de foundation, =20)
    • field-pct HM présent pour EXACTEMENT les boss HM (percentiles.json[boss].percentile ⟺ diff HM)
    → tout déséquilibre est listé ; exit≠0.

  GATE 3 — RE-DÉRIVATION (BLOCKER sur MISMATCH)
    headline (ce module)  : foundation.dps_best, phases_v2.standing.{jp_dps,cohort_med},
                            dossier.standing.jp_full_dps + décomposition opener (0-20s),
                            EP (primary=max & hit/exp cap=0), plafond ST monotone & ≈ sim,
                            morts par boss (dossier.survie.deaths) re-dérivées de jp_death.
    phase-à-phase         : délégué à verify_phases.run() (jp_dps/uptime/casts par phase).

  CANARY CLAIMS — détecteur de vérificateur lazy
    --canaries fichier.json : liste de claims FAUX injectés. Le gate DOIT TOUS les flagger.
    Si UN SEUL canary passe (n'est pas détecté comme MISMATCH/violation) → verdict VOID.

SORTIE
    • {workdir}/verification.md  (rapport opposable : balance + headline + phases + canaries)
    • verdict GO / GO-avec-corrections / NO-GO / VOID, imprimé ; exit≠0 si NO-GO ou VOID.

GARDE-FOUS WCL gravés : DPS lu UNIQUEMENT du graph DamageDone (le graph DamageTaken est
empoisonné ×100) via phaselib ; sanity_ratio par kill ; uptime RE-calculé (jamais le champ WCL).
Zéro cap silencieux : tout claim non re-dérivable est explicitement marqué SKIP avec la raison,
jamais avalé. Read-only sur les originaux ; le seul write est verification.md dans le workdir.
"""
import os
import sys
import glob
import json
import statistics as st

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import prcr            # noqa: E402
import phaselib as P   # noqa: E402
import verify_phases   # noqa: E402

# tolérance de re-dérivation headline : ABSOLUE par défaut faible, RELATIVE sur les DPS.
DPS_TOL = 0.05         # 5 % sur un DPS plein recalculé exactement depuis jp_dmg/graph (doit coller)
OPENER_TOL = 0.20      # 20 % sur la fenêtre 0-20s (band/échantillon, plus bruitée)


# ════════════════════════════════ collecteur de findings ════════════════════════════════
class Findings:
    """accumulateur de records atomiques. Chaque record porte un schéma de preuve FORCÉ
    {valeur_recalculée, valeur_CR, match} (preuve vide interdite côté Gate 3)."""

    def __init__(self):
        self.recs = []  # (gate, level, name, message, proof)

    def add(self, gate, level, name, message, proof=None):
        self.recs.append((gate, level, name, message, proof or {}))

    def ok(self, gate, name, claim, got, detail=""):
        self.add(gate, "OK", name, f"{name}: CR={claim} recalc={got}{(' ' + detail) if detail else ''}",
                 {"claim": claim, "recalc": got, "match": True})

    def block(self, gate, name, claim, got, detail=""):
        self.add(gate, "BLOCKER", name, f"{name}: CR={claim} recalc={got}{(' ' + detail) if detail else ''}",
                 {"claim": claim, "recalc": got, "match": False})

    def skip(self, gate, name, why):
        self.add(gate, "SKIP", name, f"{name}: {why}", None)

    def cmp_rel(self, gate, name, claim, got, tol, detail=""):
        """diff relatif → OK/BLOCKER. got=None → SKIP (non re-dérivable, pas un échec muet)."""
        if got is None:
            self.skip(gate, name, f"non re-dérivable (CR={claim})")
            return None
        if claim in (0, None):
            (self.ok if got in (0, None) else self.block)(gate, name, claim, got, detail)
            return got in (0, None)
        d = abs(got - claim) / abs(claim)
        ok = d <= tol
        (self.ok if ok else self.block)(gate, name, claim, got, f"(écart {d*100:.1f}%) {detail}".strip())
        return ok

    def cmp_eq(self, gate, name, claim, got):
        ok = (claim == got)
        (self.ok if ok else self.block)(gate, name, claim, got)
        return ok

    def by_level(self, level):
        return [r for r in self.recs if r[1] == level]

    def count(self, level):
        return len(self.by_level(level))


# ════════════════════════════════ EP : normalisation cross-schéma ════════════════════════════════
def _ep_token(stat_name, primary):
    """mappe un nom de stat EP (toute convention) → token canonique class-agnostic.
    Conventions vues : camelCase (intellect/hitRating), TitleCase (Intellect/Hit/Exp),
    stat-index (StatIntellect/StatHitRating/StatExpertiseRating). `primary` = ep_primary_stat
    du registre (intellect|agility|strength)."""
    s = stat_name.lower().replace("stat", "").replace("rating", "").strip()
    prim = primary.lower()
    if s in (prim, prim[:3]) or s.startswith(prim):
        return "primary"
    if s in ("hit",):
        return "hit"
    if s in ("exp", "expertise"):
        return "exp"
    if s in ("crit",):
        return "crit"
    if s in ("haste",):
        return "haste"
    if s in ("mastery",):
        return "mastery"
    if s in ("spellpower", "sp", "attackpower", "ap", "power"):
        return "power"
    return s


def _ep_dict(sim, gear, primary):
    """retourne ({token: value}, source_label) du jeu de poids EP de la spé principale,
    quel que soit le schéma. Préférence : gear_sim.ep_weights (toujours présent côté driver)
    > sim_summary.ep_by_spec[mainspec] (schéma rich) > sim_summary.specs[mainspec].ep (schéma B).
    None si aucun."""
    # gear_sim.ep_weights (camelCase) — produit par les deux schémas de sim_driver
    if gear and isinstance(gear.get("ep_weights"), dict):
        return ({_ep_token(k, primary): v for k, v in gear["ep_weights"].items()}, "gear_sim.ep_weights")
    if not sim:
        return None, None
    return None, None  # complété par l'appelant qui connaît MAIN_SPEC (voir _ep_for_spec)


def _ep_for_spec(sim, gear, primary, main_spec, main_spec_fr):
    d, src = _ep_dict(sim, gear, primary)
    if d:
        return d, src
    if not sim:
        return None, None
    # schéma rich : ep_by_spec[<spec>] (TitleCase)
    eps = sim.get("ep_by_spec")
    if isinstance(eps, dict):
        for cand in (main_spec, main_spec_fr, main_spec.lower(), main_spec_fr.lower()):
            for dk, dv in eps.items():
                if dk.lower() == cand.lower() and isinstance(dv, dict):
                    return ({_ep_token(k, primary): v for k, v in dv.items()}, f"sim_summary.ep_by_spec[{dk}]")
    # schéma B : specs[<spec>].ep (stat-index)
    sp = sim.get("specs")
    if isinstance(sp, dict):
        for dk, dv in sp.items():
            if dk.lower() in (main_spec.lower(), main_spec_fr.lower()) and isinstance(dv, dict) and dv.get("ep"):
                return ({_ep_token(k, primary): v for k, v in dv["ep"].items()}, f"sim_summary.specs[{dk}].ep")
    return None, None


# ════════════════════════════════ sim : plafond ST cross-schéma ════════════════════════════════
def _ceil_st(sim, gear, main_spec, main_spec_fr):
    """(plafond_ST_dps, source) de la spé principale, ou (None,None). Tolère les deux schémas."""
    if gear and gear.get("ceiling_dps_st"):
        return gear["ceiling_dps_st"], "gear_sim.ceiling_dps_st"
    if not sim:
        return None, None
    dbt = sim.get("dps_by_spec_targets")
    if isinstance(dbt, dict):
        for cand in (main_spec.lower(), main_spec_fr.lower()):
            for k, v in dbt.items():
                if k.lower() == cand and isinstance(v, dict):
                    val = v.get("1") or v.get(1)
                    if val:
                        return val, f"sim_summary.dps_by_spec_targets[{k}]['1']"
    sp = sim.get("specs")
    if isinstance(sp, dict):
        for k, v in sp.items():
            if k.lower() in (main_spec.lower(), main_spec_fr.lower()) and isinstance(v, dict) and v.get("dps"):
                return v["dps"], f"sim_summary.specs[{k}].dps"
    return None, None


# ════════════════════════════════ GATE 1 — invariants de balance ════════════════════════════════
def gate1_balance(ctx, F):
    c = ctx.be.con
    gate = "GATE1-balance"

    # --- coverage.json ---
    cov_p = os.path.join(ctx.workdir, "coverage.json")
    cov = json.load(open(cov_p, encoding="utf-8")) if os.path.exists(cov_p) else None
    if cov is None:
        F.add(gate, "BLOCKER", "coverage.json", "coverage.json ABSENT — périmètre exhaustif non déclaré", {})
        return
    cov_bosses = cov.get("bosses", {})
    cov_kills = sum(int(v.get("n_kills_chosen", 0)) for v in cov_bosses.values())
    n_cov_boss = len(cov_bosses)

    # --- jp_kill ---
    jp_rows = c.execute("SELECT COUNT(*) n FROM jp_kill").fetchone()["n"]
    jp_bd = c.execute("SELECT COUNT(*) n FROM (SELECT DISTINCT boss,diff FROM jp_kill)").fetchone()["n"]
    jp_boss = c.execute("SELECT COUNT(DISTINCT boss) n FROM jp_kill").fetchone()["n"]

    # --- digests rendus ---
    found_p = ctx.dig("foundation.json")
    found = json.load(open(found_p, encoding="utf-8")) if os.path.exists(found_p) else {}
    n_found = len([k for k in found if k != "_meta"])
    pv_p = ctx.dig("phases_v2.json")
    pv = json.load(open(pv_p, encoding="utf-8")) if os.path.exists(pv_p) else None
    n_cards = len(pv.get("bosses", {})) if pv else 0
    n_standing = len(pv.get("standing", [])) if pv else 0
    n_dossiers = len(glob.glob(ctx.dig("dossier_*.json")))

    # INVARIANT A — kills : coverage Σchosen == jp_kill rows
    F.cmp_eq(gate, "kills: coverage Σ n_kills_chosen == jp_kill rows", cov_kills, jp_rows)

    # INVARIANT B — boss : coverage == jp_kill(distinct boss) == jp_kill(distinct boss,diff)
    F.cmp_eq(gate, "boss: coverage == jp_kill distinct boss", n_cov_boss, jp_boss)
    F.cmp_eq(gate, "boss: jp_kill distinct boss == distinct (boss,diff)", jp_boss, jp_bd)

    # INVARIANT C — digests rendus : foundation == standing == cartes == dossiers == boss
    #   (chaque maillon comparé au nb de boss couverts ; un trou se lit immédiatement)
    if found:
        F.cmp_eq(gate, "digests: foundation boss == jp_kill distinct (boss,diff)", n_found, jp_bd)
    else:
        F.skip(gate, "digests: foundation", "foundation.json absent (analyze pas encore lancé)")
    if pv:
        F.cmp_eq(gate, "digests: phases_v2 cartes == standing", n_cards, n_standing)
        F.cmp_eq(gate, "digests: phases_v2 cartes == boss couverts", n_cards, n_cov_boss)
    else:
        F.skip(gate, "digests: phases_v2", "phases_v2.json absent (contenu IA pas encore produit)")
    if n_dossiers:
        F.cmp_eq(gate, "digests: dossiers == boss couverts", n_dossiers, n_cov_boss)
    else:
        F.skip(gate, "digests: dossiers", "aucun dossier_<slug>.json (contenu IA pas encore produit)")

    # INVARIANT D — top-20 : parses fetchées par cohorte. Demandé = cohort.n de foundation (=20).
    #   On vérifie pour CHAQUE (boss,diff) couvert que tp_kill == cohort.n attendu.
    #   PORTABILITÉ (2026-06-26, joueur hybride BM/SV) : la cohorte de standing est le top-20 de la
    #   spé PRINCIPALE (toujours stockée sous une seule spé dans tp_kill), indépendamment de la spé
    #   que le joueur a jouée sur ce boss. foundation.spec = la spé du JOUEUR par-boss (ex Survival sur
    #   Paragons/Thok) ≠ la spé de la cohorte → filtrer tp_kill par foundation.spec donnait 0 (faux
    #   BLOCKER). L'invariant réel = « 20 parses cohorte fetchées par (boss,diff) » : on compte donc
    #   par (boss,diff), spec-agnostique (la cohorte est homogène par boss).
    if found:
        bad = []
        for fk, fv in found.items():
            if fk == "_meta":
                continue
            boss, diff = fv.get("boss"), fv.get("diff")
            want = (fv.get("cohort") or {}).get("n")
            if not (boss and diff and want):
                continue
            got = c.execute("SELECT COUNT(*) n FROM tp_kill WHERE boss=? AND diff=?",
                            (boss, diff)).fetchone()["n"]
            if got != want:
                bad.append(f"{boss}|{diff}: tp_kill={got} ≠ cohort.n={want}")
        if bad:
            F.add(gate, "BLOCKER", "top-20: parses fetchées == cohorte demandée",
                  "déséquilibres cohorte: " + " ; ".join(bad), {"mismatches": bad})
        else:
            F.add(gate, "OK", "top-20: parses fetchées == cohorte demandée",
                  f"toutes les cohortes == cohort.n (top-20) sur {n_found} boss", {"match": True})
    else:
        F.skip(gate, "top-20: cohorte", "foundation.json absent")

    # INVARIANT E — field-pct HM : le percentile WCL « champ global » (population complète de la
    # classe/spé, pas la cohorte top-20) est présent pour EXACTEMENT les boss HM.
    #
    # SOURCE CORRIGÉE (2026-06-26) : ce percentile est produit par percentiles.py dans le digest
    # DÉDIÉ digests/percentiles.json (clé = boss EN, champ `percentile`, via pagination de la
    # distribution complète worldData). foundation.json ne porte QUE `pct_in_cohort` = le rang
    # INTERNE à la cohorte top-20 (sémantique différente, A9 caveat (3) du dossier). L'ancienne
    # CHECK lisait foundation['rank_pct_field'] — un champ qu'AUCUN étage n'écrit (artefact de port
    # depuis jakpit-warlock, où le field-pct était fusionné dans foundation) → toujours absent →
    # faux BLOCKER. On lit désormais la VRAIE source. L'invariant reste STRICT : un boss HM sans
    # percentile global, ou une distribution tronquée (capped), reste un BLOCKER (pas masqué).
    # PORTABILITÉ (2026-06-26, joueur multi-difficulté HM+NM) : percentiles.py calcule le percentile
    # WCL global pour CHAQUE boss couvert, à sa difficulté d'analyse (HM ou NM), pas seulement les HM.
    # L'ancienne CHECK comparait le set HM (sous-ensemble) au set percentiles (tous les boss) → faux
    # BLOCKER dès qu'un boss est en NM (Sedakah=100% HM masquait le bug). L'invariant réel = « field-pct
    # présent pour EXACTEMENT les boss couverts (toutes diff confondues), 0 tronqué ».
    perc_p = ctx.dig("percentiles.json")
    perc = _loadj(perc_p)
    if found and perc is not None:
        cov_en = {fv.get("boss") for fk, fv in found.items() if fk != "_meta"}
        with_pct = {b for b, v in perc.items()
                    if isinstance(v, dict) and v.get("percentile") is not None}
        capped = sorted(b for b, v in perc.items() if isinstance(v, dict) and v.get("capped"))
        if cov_en == with_pct and not capped:
            F.add(gate, "OK", "field-pct ⟺ boss couverts",
                  f"percentile WCL (percentiles.json) présent pour exactement les {len(cov_en)} boss couverts, 0 tronqué",
                  {"covered": sorted(cov_en), "with_pct": sorted(with_pct), "match": True})
        else:
            detail = f"désaccord : boss couverts={sorted(cov_en)} vs field-pct(percentiles.json)={sorted(with_pct)}"
            if capped:
                detail += f" ; distributions tronquées (capped): {capped}"
            F.add(gate, "BLOCKER", "field-pct ⟺ boss couverts", detail,
                  {"covered": sorted(cov_en), "with_pct": sorted(with_pct), "capped": capped, "match": False})
    elif not found:
        F.skip(gate, "field-pct HM", "foundation.json absent")
    else:
        F.skip(gate, "field-pct HM", "percentiles.json absent (percentiles.py pas encore lancé)")


# ════════════════════════════════ GATE 3 — re-dérivation headline ════════════════════════════════
def _jp_full_dps_from_dmg(c, report, fid, dur):
    """DPS plein du JOUEUR PRINCIPAL = Σ jp_dmg.total / dur (jp_dmg est pré-filtré joueur)."""
    t = c.execute("SELECT COALESCE(SUM(total),0) t FROM jp_dmg WHERE report=? AND fid=?",
                  (report, fid)).fetchone()["t"]
    return t / dur if dur else 0


def _cohort_full_dps_from_dmg(c, report, fid, player, dur):
    """DPS plein d'un parse COHORTE = Σ tp_dmg.total / dur — tp_dmg est par-PLAYER (filtrer player).
    (Ne JAMAIS lire jp_dmg pour la cohorte : jp_dmg n'a aucune ligne pour les (report,fid) cohorte.)"""
    t = c.execute("SELECT COALESCE(SUM(total),0) t FROM tp_dmg WHERE report=? AND fid=? AND player=?",
                  (report, fid, player)).fetchone()["t"]
    return t / dur if dur else 0


def boss_spec_diff(c, found, en):
    """(spec, diff) CANONIQUE du boss = celui que les digests ANALYSENT, lu de foundation.json
    (clé '<boss EN>|<diff>'.spec). Indispensable pour les JOUEURS MULTI-SPEC : un même boss peut
    avoir plusieurs kills de specs différentes (ex Siegecrafter Démo+Aff) ; SELECT … LIMIT 1 sur
    jp_kill renverrait une spé ARBITRAIRE et donc le mauvais kill. Fallback : spé la + jouée du boss."""
    for fk, fv in (found or {}).items():
        if fk == "_meta":
            continue
        if fv.get("boss") == en and fv.get("spec"):
            return fv["spec"], fv.get("diff")
    r = c.execute("SELECT spec, diff, COUNT(*) n FROM jp_kill WHERE boss=? GROUP BY spec ORDER BY n DESC LIMIT 1",
                  (en,)).fetchone()
    return (r["spec"], r["diff"]) if r else (None, None)


def gate3_headline(ctx, F):
    c = ctx.be.con
    gate = "GATE3-headline"
    REG = ctx.reg
    primary = REG.get("ep_primary_stat", "intellect")

    sim = _loadj(ctx.dig("sim_summary.json"))
    gear = _loadj(ctx.dig("gear_sim.json"))
    found = _loadj(ctx.dig("foundation.json")) or {}
    pv = _loadj(ctx.dig("phases_v2.json"))

    # spec principale = celle la plus jouée (max boss) — pour résoudre sim/EP/ceiling
    specs_played = [r["spec"] for r in c.execute("SELECT spec, COUNT(*) n FROM jp_kill GROUP BY spec ORDER BY n DESC")]
    main_spec = specs_played[0] if specs_played else None
    main_spec_fr = main_spec  # wcl_spec_name == clé d'affichage ; le registre n'a pas de FR de spé

    # ---- (1) foundation.dps_best re-dérivé = max DPS plein sur les kills du boss ----
    for fk, fv in found.items():
        if fk == "_meta":
            continue
        boss, diff, spec = fv.get("boss"), fv.get("diff"), fv.get("spec")
        claim = (fv.get("jakpit") or {}).get("dps_best")
        if claim is None:
            continue
        rows = c.execute("SELECT report,fid,dur FROM jp_kill WHERE boss=? AND diff=? AND spec=?",
                         (boss, diff, spec)).fetchall()
        if not rows:
            F.skip(gate, f"foundation[{boss}] dps_best", "aucun jp_kill")
            continue
        got = round(max(_jp_full_dps_from_dmg(c, r["report"], r["fid"], r["dur"]) for r in rows))
        F.cmp_rel(gate, f"foundation[{ctx.boss_fr(boss)}] dps_best (jp_dmg/dur)", claim, got, DPS_TOL)

    # ---- (2) phases_v2.standing : jp_dps (graph plein combat) + cohort_med (médiane cohorte) ----
    if pv and pv.get("standing"):
        for sd in pv["standing"]:
            slug = sd.get("key")
            en = next((b["en"] for b in ctx.raid["bosses"] if b["slug"] == slug), None)
            if en is None:
                F.skip(gate, f"standing[{slug}]", "slug absent du registre raid")
                continue
            fr = ctx.boss_fr(en)
            spec, fdiff = boss_spec_diff(c, found, en)   # spé CANONIQUE (foundation), multi-spec-safe
            if not spec:
                F.skip(gate, f"standing[{fr}]", "aucun jp_kill")
                continue
            diff = sd.get("diff") or fdiff
            k = P.best_kill_dps(c, en, diff, spec)
            if not k:
                F.skip(gate, f"standing[{fr}]", "best_kill_dps=None")
                continue
            report, fid, dur = k["report"], k["fid"], k["dur"]
            sr = P.sanity_ratio(c, report, fid)
            # jp_dps headline = DPS plein. On le re-dérive de jp_dmg (exact) ET on contrôle le graph.
            jp_full = round(_jp_full_dps_from_dmg(c, report, fid, dur))
            F.cmp_rel(gate, f"standing[{fr}] jp_dps (jp_dmg/dur)", sd.get("jp_dps"), jp_full, DPS_TOL,
                      f"sanity={sr:.3f}" if sr else "")
            # cohort_med = médiane des DPS pleins cohorte (même formule des 2 côtés)
            coh = P.cohort_kills(c, en, diff, spec)
            if coh:
                # même formule des 2 côtés (Σ dmg/dur), mais cohorte = tp_dmg par-player.
                cvals = [_cohort_full_dps_from_dmg(c, r["report"], r["fid"], r["player"], r["dur"]) for r in coh]
                cvals = [v for v in cvals if v]  # un parse sans tp_dmg détaillé ne fausse pas la médiane
                cmed = round(st.median(cvals)) if cvals else None
                F.cmp_rel(gate, f"standing[{fr}] cohort_med (median tp_dmg/dur)", sd.get("cohort_med"), cmed, 0.08)
            else:
                F.skip(gate, f"standing[{fr}] cohort_med", "cohorte vide")
    else:
        F.skip(gate, "phases_v2.standing", "phases_v2.json absent (contenu IA pas encore produit)")

    # ---- (3) dossier.standing.jp_full_dps + décomposition opener (0-20s) ----
    for dp in sorted(glob.glob(ctx.dig("dossier_*.json"))):
        d = _loadj(dp)
        if not d:
            continue
        slug = d.get("key") or os.path.basename(dp)[len("dossier_"):-len(".json")]
        en = next((b["en"] for b in ctx.raid["bosses"] if b["slug"] == slug), None)
        if en is None:
            continue
        fr = ctx.boss_fr(en)
        # spé/diff = celles du dossier (canoniques) ; fallback foundation (multi-spec-safe), pas LIMIT 1
        cspec, cdiff = boss_spec_diff(c, found, en)
        spec = d.get("spec") or cspec
        diff = d.get("diff") or cdiff
        if not spec:
            continue
        k = P.best_kill_dps(c, en, diff, spec)
        if not k:
            continue
        report, fid, dur = k["report"], k["fid"], k["dur"]
        dur_ms = int(dur * 1000)
        # standing.jp_full_dps == DPS plein
        stv = d.get("standing") or {}
        if isinstance(stv, dict) and stv.get("jp_full_dps") is not None:
            got = round(_jp_full_dps_from_dmg(c, report, fid, dur))
            F.cmp_rel(gate, f"dossier[{fr}] standing.jp_full_dps", stv["jp_full_dps"], got, DPS_TOL)
        # play_vs_gear.jp_actual (DPS réel cité dans la décomposition) == DPS plein
        pvg = d.get("play_vs_gear") or {}
        if isinstance(pvg, dict) and pvg.get("jp_actual") is not None:
            got = round(_jp_full_dps_from_dmg(c, report, fid, dur))
            F.cmp_rel(gate, f"dossier[{fr}] play_vs_gear.jp_actual", pvg["jp_actual"], got, DPS_TOL)
        # décomposition opener 0-20s : jp_dps re-dérivé du graph
        dec = d.get("decomposition_play_vs_gear") or {}
        op = dec.get("open_0_20s") if isinstance(dec, dict) else None
        if isinstance(op, dict) and op.get("jp_dps") is not None:
            sr = P.sanity_ratio(c, report, fid)
            if sr is not None and 0.95 <= sr <= 1.05:
                fs, series = P.graph_series(c, report, fid, "jp_graph")
                if series:
                    got = round(P.window_dps(fs, series, 0, min(20000, dur_ms)))
                    F.cmp_rel(gate, f"dossier[{fr}] opener 0-20s jp_dps (graph)", op["jp_dps"], got, OPENER_TOL)
                else:
                    F.skip(gate, f"dossier[{fr}] opener 0-20s", "graph absent")
            else:
                F.skip(gate, f"dossier[{fr}] opener 0-20s", f"sanity_ratio={sr} hors plage (graph non fiable)")
        # survie.deaths re-dérivées
        sv = d.get("survie") or {}
        if isinstance(sv, dict) and sv.get("deaths") is not None:
            nd = c.execute("SELECT COUNT(*) n FROM jp_death WHERE report=? AND fid=?",
                           (report, fid)).fetchone()["n"]
            F.cmp_eq(gate, f"dossier[{fr}] survie.deaths", sv["deaths"], nd)

    # ---- (4) EP : cap (hit/exp == 0) + primary == max ----
    epd, ep_src = _ep_for_spec(sim, gear, primary, main_spec or "", main_spec_fr or "")
    if epd:
        # hit cap
        if "hit" in epd:
            F.cmp_eq(gate, f"EP hit==0 (cap atteint) [{ep_src}]", 0, epd["hit"])
        # exp cap (caster expertise→spell hit en MoP ; cap aussi attendu à 0)
        if "exp" in epd:
            F.cmp_eq(gate, f"EP exp==0 (cap atteint) [{ep_src}]", 0, epd["exp"])
        # primary == max (la stat maître domine toujours)
        if "primary" in epd:
            mx = max(epd.values())
            ok = abs(epd["primary"] - mx) < 1e-9
            (F.ok if ok else F.block)(gate, f"EP {primary} == max [{ep_src}]", round(mx, 3), round(epd["primary"], 3))
    else:
        F.skip(gate, "EP weights", "ni gear_sim.ep_weights ni sim_summary EP (sim pas lancé)")

    # ---- (5) plafond ST : monotone par cibles (si dispo) + cohérence ----
    if sim and isinstance(sim.get("dps_by_spec_targets"), dict):
        for sk, sv in sim["dps_by_spec_targets"].items():
            if not isinstance(sv, dict):
                continue
            cols = sorted((int(t) for t in sv if str(t).isdigit()))
            vals = [sv.get(str(t), sv.get(t)) for t in cols]
            mono = all(vals[i] <= vals[i + 1] for i in range(len(vals) - 1)) if len(vals) >= 2 else True
            (F.ok if mono else F.block)(gate, f"sim {sk}: DPS croissant par cibles",
                                        "monotone↑", "monotone↑" if mono else f"NON-monotone {dict(zip(cols, vals))}")
    ceil, ceil_src = _ceil_st(sim, gear, main_spec or "", main_spec_fr or "")
    if ceil:
        F.add(gate, "OK", "plafond ST disponible", f"{ceil_src} = {round(ceil)}", {"recalc": round(ceil)})


# ════════════════════════════════ CANARY ════════════════════════════════
def apply_canaries(ctx, F, canary_path):
    """charge un fichier de canaries (claims FAUX injectés) et VÉRIFIE qu'ils sont TOUS flaggés.
    Format attendu (liste de dicts), chaque canary décrit un claim faux à détecter :
      [{ "id":"c1", "kind":"foundation_dps_best", "boss":"Thok the Bloodthirsty",
         "diff":"NM", "spec":"Affliction", "claim": 999999 },
       { "id":"c2", "kind":"ep_hit_nonzero", "spec":"...", "claim": 5.0 },
       { "id":"c3", "kind":"deaths", "boss":"Malkorok","diff":"NM","spec":"...","claim": 7 },
       { "id":"c4", "kind":"raw", "name":"...", "claim":X, "recalc":Y, "tol":0.05 }]
    Un canary est DÉTECTÉ s'il re-dérive en MISMATCH (|écart|>tol) — i.e. le gate l'aurait tué.
    Si UN SEUL canary n'est PAS détecté → verdict VOID (le vérificateur est lazy/cassé)."""
    c = ctx.be.con
    gate = "CANARY"
    cans = _loadj(canary_path)
    if cans is None:
        F.add(gate, "BLOCKER", "canaries", f"fichier canary introuvable: {canary_path}", {})
        return False, 0, 0
    if isinstance(cans, dict):
        cans = cans.get("canaries", [])
    detected = 0
    missed = []
    primary = ctx.reg.get("ep_primary_stat", "intellect")
    sim = _loadj(ctx.dig("sim_summary.json"))
    gear = _loadj(ctx.dig("gear_sim.json"))
    for can in cans:
        cid = can.get("id", "?")
        kind = can.get("kind")
        claim = can.get("claim")
        tol = can.get("tol", DPS_TOL)
        recalc = None
        is_mismatch = None
        try:
            if kind == "foundation_dps_best":
                rows = c.execute("SELECT report,fid,dur FROM jp_kill WHERE boss=? AND diff=? AND spec=?",
                                 (can["boss"], can["diff"], can["spec"])).fetchall()
                recalc = round(max(_jp_full_dps_from_dmg(c, r["report"], r["fid"], r["dur"]) for r in rows))
                is_mismatch = abs(recalc - claim) / abs(claim) > tol if claim else recalc != 0
            elif kind == "deaths":
                k = P.best_kill_dps(c, can["boss"], can["diff"], can["spec"])
                recalc = c.execute("SELECT COUNT(*) n FROM jp_death WHERE report=? AND fid=?",
                                   (k["report"], k["fid"])).fetchone()["n"]
                is_mismatch = recalc != claim
            elif kind == "ep_hit_nonzero":
                epd, _ = _ep_for_spec(sim, gear, primary, can.get("spec", ""), can.get("spec", ""))
                recalc = (epd or {}).get("hit")
                # canary = prétend hit != 0 ; détecté si le vrai hit EST 0
                is_mismatch = (recalc == 0)
            elif kind == "raw":
                recalc = can.get("recalc")
                is_mismatch = abs(recalc - claim) / abs(claim) > tol if claim else recalc != claim
            else:
                F.add(gate, "BLOCKER", f"canary {cid}", f"kind inconnu '{kind}' — impossible à vérifier", {})
                missed.append(cid)
                continue
        except Exception as e:
            F.add(gate, "BLOCKER", f"canary {cid}", f"exception pendant la vérif: {e}", {})
            missed.append(cid)
            continue
        if is_mismatch:
            detected += 1
            F.add(gate, "OK", f"canary {cid} DÉTECTÉ", f"[{kind}] CR-injecté={claim} recalc={recalc} → flaggé",
                  {"claim": claim, "recalc": recalc, "detected": True})
        else:
            missed.append(cid)
            F.add(gate, "BLOCKER", f"canary {cid} RATÉ", f"[{kind}] CR-injecté={claim} recalc={recalc} → NON flaggé",
                  {"claim": claim, "recalc": recalc, "detected": False})
    all_caught = (len(missed) == 0 and len(cans) > 0)
    return all_caught, detected, len(cans)


# ════════════════════════════════ rapport + verdict ════════════════════════════════
def _loadj(path):
    return json.load(open(path, encoding="utf-8")) if os.path.exists(path) else None


def write_report(ctx, F, phase_recs, canary_summary, verdict):
    out = os.path.join(ctx.workdir, "verification.md")
    L = []
    L.append(f"# Vérification Player-CR — {ctx.player} ({ctx.cls})")
    L.append("")
    L.append(f"- workdir : `{ctx.workdir}`")
    L.append(f"- raid : {ctx.raid.get('raid','?')} ({ctx.raid_slug})")
    L.append(f"- **VERDICT : {verdict}**")
    L.append("")
    nb = F.count("BLOCKER")
    nok = F.count("OK")
    nsk = F.count("SKIP")
    nmis = sum(1 for v, _, _ in phase_recs if v == "MISMATCH")
    npp = sum(1 for v, _, _ in phase_recs if v == "PASS")
    nps = sum(1 for v, _, _ in phase_recs if v == "SKIP")
    L.append(f"Headline+balance : **{nb} BLOCKER** · {nok} OK · {nsk} SKIP")
    L.append(f"Phase-à-phase : **{nmis} MISMATCH** · {npp} PASS · {nps} SKIP")
    if canary_summary is not None:
        caught, det, tot = canary_summary
        L.append(f"Canaries : {det}/{tot} détectés · {'TOUS flaggés ✓' if caught else 'AU MOINS UN RATÉ ✗ → VOID'}")
    L.append("")

    def section(title, recs, is_phase=False):
        L.append(f"## {title}")
        L.append("")
        order = ["BLOCKER", "MISMATCH", "SKIP", "OK", "PASS"]
        for lvl in order:
            if is_phase:
                items = [(m,) for v, m, _ in recs if v == lvl]
            else:
                items = [(m,) for g, v, n, m, p in recs if v == lvl]
            if not items:
                continue
            tag = {"BLOCKER": "BLOCKER ✗", "MISMATCH": "MISMATCH ✗", "SKIP": "skip ·",
                   "OK": "OK ✓", "PASS": "PASS ✓"}[lvl]
            for (m,) in items:
                L.append(f"- **{tag}** {m}")
        L.append("")

    g1 = [r for r in F.recs if r[0] == "GATE1-balance"]
    g3 = [r for r in F.recs if r[0] == "GATE3-headline"]
    gc = [r for r in F.recs if r[0] == "CANARY"]
    section("Gate 1 — invariants de balance", g1)
    section("Gate 3 — re-dérivation headline", g3)
    section("Gate 3 — re-dérivation phase-à-phase", phase_recs, is_phase=True)
    if gc:
        section("Canaries", gc)
    L.append("---")
    L.append("Re-dérivé depuis raid.db (events bruts via phaselib) — DPS lu du graph DamageDone "
             "(jamais le graph DamageTaken empoisonné) ; uptime recalculé ; aucun ID codé en dur (registre).")
    open(out, "w", encoding="utf-8").write("\n".join(L) + "\n")
    return out


def compute_verdict(F, phase_recs, canary_summary):
    nb = F.count("BLOCKER")
    nmis = sum(1 for v, _, _ in phase_recs if v == "MISMATCH")
    if canary_summary is not None:
        caught, _, tot = canary_summary
        if tot > 0 and not caught:
            return "VOID"  # un canary raté → le vérificateur est lazy/cassé, tout le verdict est nul
    if nb > 0 or nmis > 0:
        return "NO-GO"
    return "GO"


def _extra(p):
    p.add_argument("--canaries", default="", help="fichier JSON de canaries (claims faux à détecter)")
    p.add_argument("--tol", type=float, default=0.20, help="tolérance relative re-dérivation phase (défaut 0.20)")
    p.add_argument("--no-phases", action="store_true", help="ne lancer que balance+headline (debug)")


def main():
    ctx, a = prcr.context(extra=_extra)
    F = Findings()

    # Gate 1 — balance
    gate1_balance(ctx, F)
    # Gate 3 — headline
    gate3_headline(ctx, F)
    # Gate 3 — phase-à-phase (module dédié)
    phase_recs = [] if a.no_phases else verify_phases.run(ctx, tol=a.tol)
    # Canaries (optionnels)
    canary_summary = None
    if a.canaries:
        canary_summary = apply_canaries(ctx, F, os.path.expanduser(a.canaries))

    verdict = compute_verdict(F, phase_recs, canary_summary)
    report = write_report(ctx, F, phase_recs, canary_summary, verdict)

    # console
    print("=" * 70)
    for g, v, n, m, p in F.recs:
        if v in ("BLOCKER",):
            print("  ✗ BLOCKER", m)
    for v, m, _ in phase_recs:
        if v == "MISMATCH":
            print("  ✗ MISMATCH", m)
    if canary_summary is not None:
        caught, det, tot = canary_summary
        print(f"  canaries: {det}/{tot} détectés ({'OK' if caught else 'VOID — un raté'})")
    print("=" * 70)
    nb = F.count("BLOCKER")
    nmis = sum(1 for v, _, _ in phase_recs if v == "MISMATCH")
    print(f"Balance+headline: {nb} BLOCKER · {F.count('OK')} OK · {F.count('SKIP')} SKIP")
    print(f"Phases: {nmis} MISMATCH · {sum(1 for v,_,_ in phase_recs if v=='PASS')} PASS · "
          f"{sum(1 for v,_,_ in phase_recs if v=='SKIP')} SKIP")
    print(f"Rapport : {report}")
    print(f"VERDICT : {verdict}")
    if verdict in ("NO-GO", "VOID"):
        sys.exit(1)


if __name__ == "__main__":
    main()
