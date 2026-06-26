#!/usr/bin/env python3
"""build_phases_v2.py — assembleur DÉTERMINISTE class-agnostic du DRIVER MAÎTRE de page.

Produit `digests/phases_v2.json` MÉCANIQUEMENT depuis les digests déjà calculés
(foundation / phases / ledger / percentiles / sim_summary) + le registre raid.
Aucune méthodo, aucun vocabulaire de processus (« re-vérifié / gate / slop / canary /
leak central ») ne fuit dans les titres/narratifs publiés : ce script ne fait QUE
recoller des faits chiffrés en prose neutre et factuelle.

Schéma de sortie (consommé tel quel par build_cr.py) :
  meta            : {n_boss, cohort, spec, note}
  standing[]      : {key, boss, diff, jp_dps, cohort_med, gap_pct, jp_dur, cohort_dur,
                     pct, rank, total}                       (1 ligne / boss, ordre soo)
  bosses{slug}    : {boss, diff, spec, mono, method,
                     phases[]{label, kind, window, jp_dps, cohort_med_dps, gap_pct,
                              jp_uptime, cohort_uptime, key_casts, ds_overlap_s,
                              jp_timeshare_pct, cohort_timeshare_pct, driver, confidence},
                     headline{phase, gap_pct, driver}, narrative}
  leaks[]         : 3 plus grosses fuites chiffrées du ledger ; [] si ledger sans fuite
  leaks_note      : présent SEULEMENT si leaks==[] (cas chasseur)
  strengths[]     : boss/phases où le joueur est >= cohorte (chiffré)
  cross_boss_summary : synthèse factuelle neutre

Tout ce qui est class-spécifique (liste de boss, nom de spé, libellés FR) vient du
registre raid + des digests ; zéro hardcode d'une classe particulière.
"""
import os
import sys
import json

ROOT = os.path.expanduser("~/raids/_player-cr/engine")
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)
import prcr  # noqa: E402  (lib commune class-agnostic)


# ----------------------------------------------------------------------------------
#  Helpers numériques / mise en forme FR neutre
# ----------------------------------------------------------------------------------
def _round(x, n=0):
    if x is None:
        return None
    return round(x, n) if n else round(x)


def gap_pct(jp, coh):
    """Écart RELATIF (distance à la cohorte, localise — pas un coût soustractif).
    None si la cohorte est absente/nulle."""
    if not coh or jp is None:
        return None
    return round((jp - coh) / coh * 100, 1)


def fr_pct(v):
    """'-12,3 %' (virgule décimale FR, signe explicite)."""
    if v is None:
        return "n/d"
    s = f"{v:+.1f}".replace(".", ",")
    return f"{s} %"


def fr_int(v):
    """Entier groupé à la française (espace fine insécable -> espace simple ici)."""
    if v is None:
        return "n/d"
    return f"{int(round(v)):,}".replace(",", " ")


def fr_num(v, n=1):
    if v is None:
        return "n/d"
    return f"{v:.{n}f}".replace(".", ",")


def cpm_of(key_casts, dur_s):
    """Casts-par-minute d'un segment : somme des boutons clés / durée."""
    if not key_casts or not dur_s:
        return None
    return sum(v for v in key_casts.values() if isinstance(v, (int, float))) / (dur_s / 60.0)


def fmt_key_casts(key_casts, dur_s, top=6):
    """Chaîne 'Kill Command=24 (8.7/min) | Cobra Shot=113 | ...' — top boutons par volume.
    Format aligné sur ce que build_cr.py affiche (md_inline d'une string)."""
    if not key_casts:
        return ""
    items = [(k, v) for k, v in key_casts.items() if isinstance(v, (int, float)) and v > 0]
    items.sort(key=lambda kv: -kv[1])
    items = items[:top]
    out = []
    for i, (k, v) in enumerate(items):
        if i == 0 and dur_s:
            out.append(f"{k}={int(v)} ({fr_num(v / (dur_s / 60.0))}/min)")
        else:
            out.append(f"{k}={int(v)}")
    return " | ".join(out)


def confidence_for(dur_s, has_cohort):
    """Niveau de confiance factuel : pas de cohorte ou fenêtre très courte = plus faible."""
    if not has_cohort:
        return "faible"
    if dur_s and dur_s < 15:
        return "moyenne"
    return "haute"


# ----------------------------------------------------------------------------------
#  Agrégation des segments WCL en phases lisibles (pool dmg-weighted par phase_id)
# ----------------------------------------------------------------------------------
def aggregate_phases(boss_entry, foundation_cohort_p50):
    """Transforme les `segments[]` d'un boss en cartes de phase.

    - boss mono-phase (1 segment, has_phases False) -> 1 carte « combat plein ».
    - boss multi-phase -> 1 carte par phase_id, en POOLANT les cycles répétés
      (DPS = dégâts-pondéré-par-durée, casts = somme, uptime = moyenne pondérée),
      pour que p.ex. Immerseus (12 segments, 2 phases) donne 2 cartes propres.

    cohort_med_dps de la phase = mediane cohorte du segment si présente, sinon
    fallback sur la p50 plein-combat (foundation) pour ne jamais laisser un trou.
    """
    segs = boss_entry.get("segments", []) or []
    has_phases = boss_entry.get("has_phases", False)

    # --- mono-phase : une seule carte « combat plein » ---
    if not has_phases or len(segs) <= 1:
        s = segs[0] if segs else {}
        dur = s.get("dur_s") or boss_entry.get("dur_s")
        coh = s.get("dps_cohort_med") or foundation_cohort_p50
        kc = s.get("key_casts", {}) or {}
        up = {k: v for k, v in (s.get("uptime", {}) or {}).items() if v}
        return [{
            "label": "Combat plein",
            "kind": "full",
            "window": f"0-{int(dur)}s" if dur else "",
            "phase_id": s.get("phase_id", 1),
            "jp_dps": _round(s.get("dps")),
            "cohort_med_dps": _round(coh),
            "dur_s": dur,
            "key_casts_raw": kc,
            "cpm": cpm_of(kc, dur),
            "uptime_raw": up,
            "has_cohort": s.get("dps_cohort_med") is not None,
        }], True  # mono=True

    # --- multi-phase : pool par phase_id (ordre de 1re apparition) ---
    order = []
    pooled = {}
    for s in segs:
        pid = s.get("phase_id")
        if pid not in pooled:
            pooled[pid] = {"dur": 0.0, "dmg": 0.0, "casts": {}, "up_acc": {}, "up_w": 0.0,
                           "coh_dur": 0.0, "coh_dmg": 0.0, "w0": s.get("start_s"), "w1": s.get("end_s"),
                           "n_seg": 0}
            order.append(pid)
        p = pooled[pid]
        p["n_seg"] += 1
        d = s.get("dur_s") or 0.0
        p["dur"] += d
        if s.get("dps") is not None:
            p["dmg"] += s["dps"] * d
        cm = s.get("dps_cohort_med")
        if cm is not None:
            p["coh_dur"] += d
            p["coh_dmg"] += cm * d
        for k, v in (s.get("key_casts", {}) or {}).items():
            if isinstance(v, (int, float)):
                p["casts"][k] = p["casts"].get(k, 0) + v
        for k, v in (s.get("uptime", {}) or {}).items():
            if v:
                p["up_acc"][k] = p["up_acc"].get(k, 0.0) + v * d
        if any(v for v in (s.get("uptime", {}) or {}).values()):
            p["up_w"] += d
        # fenêtre globale de la phase (min start / max end)
        if s.get("start_s") is not None:
            p["w0"] = min(p["w0"], s["start_s"]) if p["w0"] is not None else s["start_s"]
        if s.get("end_s") is not None:
            p["w1"] = max(p["w1"], s["end_s"]) if p["w1"] is not None else s["end_s"]

    cards = []
    for i, pid in enumerate(order):
        p = pooled[pid]
        dur = p["dur"] or None
        jp = (p["dmg"] / p["dur"]) if p["dur"] else None
        coh = (p["coh_dmg"] / p["coh_dur"]) if p["coh_dur"] else foundation_cohort_p50
        up = {k: (v / p["up_w"]) for k, v in p["up_acc"].items()} if p["up_w"] else {}
        # Fenêtre affichée : une phase RÉPÉTÉE/ENTRELACÉE (>1 segment, ex Immerseus P1=6 cycles)
        # n'occupe PAS le span contigu min(start)-max(end) — afficher ce span ('0-298s') ferait
        # croire à 405k DPS soutenus sur 298s alors que c'est sur ~131s de cycles épars. On affiche
        # donc la DURÉE CUMULÉE des segments ('~131s cumulés sur 6 fenêtres'). Pour une phase d'un
        # seul bloc, on garde la fenêtre temporelle classique 'a-bs' (re-dérivable telle quelle).
        if p["w0"] is None or p["w1"] is None:
            win = ""
        elif p["n_seg"] > 1:
            win = f"~{int(round(p['dur']))}s cumulés sur {p['n_seg']} fenêtres ({int(p['w0'])}-{int(p['w1'])}s)"
        else:
            win = f"{int(p['w0'])}-{int(p['w1'])}s"
        cards.append({
            "label": f"Phase {pid}",
            "kind": "wcl",
            "window": win,
            "phase_id": pid,
            "jp_dps": _round(jp),
            "cohort_med_dps": _round(coh),
            "dur_s": dur,
            "key_casts_raw": p["casts"],
            "cpm": cpm_of(p["casts"], dur),
            "uptime_raw": up,
            "has_cohort": p["coh_dur"] > 0,
        })
    return cards, False


# ----------------------------------------------------------------------------------
#  Construction d'une carte de phase finale (schéma de sortie) + driver neutre
# ----------------------------------------------------------------------------------
def finalize_phase(card):
    """Convertit une carte agrégée en entrée `phases[]` du schéma, avec un driver
    FACTUEL NEUTRE (jamais de vocabulaire de processus)."""
    jp = card["jp_dps"]
    coh = card["cohort_med_dps"]
    g = gap_pct(jp, coh)
    dur = card["dur_s"]
    cpm = card["cpm"]
    kc_str = fmt_key_casts(card["key_casts_raw"], dur)

    # uptime : sortir en % entiers (clé EN telle que dans les digests) pour le radar/renderer
    jp_up = {}
    for k, v in card["uptime_raw"].items():
        jp_up[k] = round(v * 100) if v <= 1.5 else round(v)

    driver = _phase_driver(card, g, cpm, kc_str)

    return {
        "label": card["label"],
        "kind": card["kind"],
        "window": card["window"],
        "jp_dps": jp,
        "cohort_med_dps": coh,
        "gap_pct": g,
        "jp_uptime": jp_up or {"note": "uptime DoT non disponible pour cette phase"},
        "cohort_uptime": {"note": "médiane cohorte non détaillée par DoT"},
        "ds_overlap_s": card.get("ds_overlap_s", 0.0),
        "key_casts": kc_str,
        # cpm = cadence des BOUTONS CLÉS suivis sur la phase (sous-ensemble du registre) :
        # descriptif seul, PAS comparé à la cohorte (cohort_cpm_med de foundation compte
        # TOUS les casts → non comparable à ce sous-ensemble ; comparaison faite au niveau
        # boss sur le cpm plein-combat, lui, comparable).
        "cpm": round(cpm) if cpm else None,
        "driver": driver,
        "confidence": confidence_for(dur, card["has_cohort"]),
    }


def _phase_driver(card, g, cpm, kc_str):
    """Phrase de driver NEUTRE et FACTUELLE pour une phase. Cite DPS vs médiane cohorte,
    la cadence des boutons clés (descriptive) et les boutons pilotes. Aucun jugement,
    aucune méthodo, aucune comparaison cpm trompeuse."""
    jp = card["jp_dps"]
    coh = card["cohort_med_dps"]
    win = card["window"]
    # Driver STRUCTURÉ (markdown multi-ligne, rendu en bloc par le renderer) — fini le « SMS ».
    # Reste factuel/neutre (l'analyse profonde « pourquoi + solution » vit dans le dossier du boss),
    # mais DÉVELOPPÉ et lisible : standing localisé + lecture de l'écart + cadence + boutons pilotes.
    lines = []
    if g is None:
        lines.append(f"**Standing** — {fr_int(jp)} DPS sur la fenêtre {win}. Pas de médiane cohorte "
                     f"comparable sur cette phase (lecture en absolu).")
    else:
        if g >= 3:
            lect = "**au-dessus** de la cohorte — phase jouée en force, à conserver."
        elif g >= -8:
            lect = "**au niveau** de la cohorte — phase saine."
        elif g >= -20:
            lect = "léger retrait — marge présente mais secondaire."
        else:
            lect = "**écart marqué — c'est ici que se concentre la perte de standing**, à examiner en priorité."
        lines.append(f"**Standing** — {fr_int(jp)} DPS vs {fr_int(coh)} médiane top-20 ({fr_pct(g)}) : {lect}")
    if cpm is not None:
        lines.append(f"**Cadence** — {fr_num(cpm)} boutons clés/min sur la fenêtre.")
    if kc_str:
        lines.append(f"**Boutons pilotes** — {kc_str}.")
    return "\n\n".join(lines)


# ----------------------------------------------------------------------------------
#  Narratif + headline par boss (NEUTRES, factuels, ton positif)
# ----------------------------------------------------------------------------------
def make_headline(slug, phases, std):
    """headline = la phase au plus gros gap NÉGATIF (s'il y en a une) ; sinon la
    meilleure phase. driver = fait chiffré neutre (gap + cpm)."""
    cand = [p for p in phases if p.get("gap_pct") is not None]
    if not cand:
        return {}
    negs = [p for p in cand if p["gap_pct"] < 0]
    pick = min(negs, key=lambda p: p["gap_pct"]) if negs else max(cand, key=lambda p: p["gap_pct"])
    g = pick["gap_pct"]
    win = f" sur la fenêtre {pick['window']}" if pick.get("window") else ""
    if g < 0:
        driver = (f"Écart le plus marqué en « {pick['label']} » ({fr_pct(g)}){win} : "
                  f"{fr_int(pick['jp_dps'])} DPS vs {fr_int(pick['cohort_med_dps'])} médiane cohorte.")
    else:
        driver = (f"Meilleur appui en « {pick['label']} » ({fr_pct(g)}){win} : "
                  f"{fr_int(pick['jp_dps'])} DPS vs {fr_int(pick['cohort_med_dps'])} médiane cohorte.")
    return {"phase": pick["label"], "gap_pct": g, "driver": driver}


def make_narrative(slug, boss_fr, std, phases, mono, jp_cpm=None, cohort_cpm=None):
    """1-2 phrases NEUTRES, FACTUELLES, ton positif. Standing chiffré + repère phase.
    Aucun vocabulaire interne. Le cpm cité ici est le cpm PLEIN-COMBAT (foundation),
    seul cpm réellement comparable joueur vs cohorte."""
    g = std.get("gap_pct")
    jp = std.get("jp_dps")
    coh = std.get("cohort_med")
    # percentile WCL RÉEL (global), pas le placement dans la cohorte top-20 (std["pct"])
    pct = std.get("percentile_wcl")
    s = []
    # phrase 1 : standing
    if g is not None and g >= 0:
        s.append(f"{boss_fr} : {fr_int(jp)} DPS, au niveau du top-20 ({fr_pct(g)} vs médiane {fr_int(coh)}).")
    elif g is not None:
        s.append(f"{boss_fr} : {fr_int(jp)} DPS, {fr_pct(g)} sous la médiane top-20 ({fr_int(coh)}).")
    else:
        s.append(f"{boss_fr} : {fr_int(jp)} DPS.")
    if pct is not None:
        s[-1] = s[-1][:-1] + f" — percentile WCL p{round(pct)}."
    if jp_cpm is not None and cohort_cpm:
        s.append(f"Cadence plein-combat {fr_num(jp_cpm)} casts/min (cohorte ~{fr_num(cohort_cpm)}/min).")
    # phrase repère phase : meilleur appui ; phase basse seulement si négative
    if not mono and phases:
        cand = [p for p in phases if p.get("gap_pct") is not None]
        if cand:
            best = max(cand, key=lambda p: p["gap_pct"])
            worst = min(cand, key=lambda p: p["gap_pct"])
            if best is worst:
                s.append(f"Lecture par phase : « {best['label']} » à {fr_pct(best['gap_pct'])}.")
            elif worst["gap_pct"] < 0:
                s.append(f"Appui le plus net en « {best['label']} » ({fr_pct(best['gap_pct'])}) ; "
                         f"écart en « {worst['label']} » ({fr_pct(worst['gap_pct'])}).")
            else:
                s.append(f"Toutes les phases au niveau ou au-dessus de la cohorte, "
                         f"appui le plus net en « {best['label']} » ({fr_pct(best['gap_pct'])}).")
    return " ".join(s)


# ----------------------------------------------------------------------------------
#  strengths : boss/phases où le joueur est >= cohorte (chiffré, ton positif)
# ----------------------------------------------------------------------------------
def build_strengths(standing, bosses, n=5):
    items = []
    # 1) boss complets au-dessus/à niveau de la médiane top-20
    for st in standing:
        g = st.get("gap_pct")
        if g is not None and g >= 0:
            pct = st.get("pct")
            tail = f" (percentile WCL p{round(pct)})" if pct is not None else ""
            items.append((g, f"{st['boss']} : {fr_int(st['jp_dps'])} DPS, "
                             f"{fr_pct(g)} vs médiane top-20{tail}."))
    # 2) phases au-dessus de la cohorte (sur les boss multi-phase)
    for slug, bo in bosses.items():
        for p in bo.get("phases", []):
            g = p.get("gap_pct")
            if g is not None and g >= 5 and p.get("kind") != "full":
                items.append((g, f"{bo['boss']} — « {p['label']} » : {fr_int(p['jp_dps'])} DPS "
                                 f"({fr_pct(g)} vs cohorte)."))
    # plus gros écarts positifs d'abord, dédupe sur le texte
    items.sort(key=lambda t: -t[0])
    seen, out = set(), []
    for _, txt in items:
        if txt not in seen:
            seen.add(txt)
            out.append(txt)
        if len(out) >= n:
            break
    return out


# ----------------------------------------------------------------------------------
#  leaks : depuis ledger.json (3 plus grosses). Vide -> [] + leaks_note.
# ----------------------------------------------------------------------------------
def build_leaks(ledger):
    rows = ledger.get("ledger_rows") or []
    if not rows:
        return [], ("ledger sans fuite chiffrée — voir dossiers/sections")
    # tri par coût décroissant (clé tolérante : cost_pct | pct | dps_pct)
    def cost(r):
        for k in ("cost_pct", "pct", "dps_pct", "loss_pct"):
            if isinstance(r.get(k), (int, float)):
                return r[k]
        return 0.0
    rows = sorted(rows, key=cost, reverse=True)[:3]
    leaks = []
    for i, r in enumerate(rows, 1):
        leaks.append({
            "n": i,
            "titre": r.get("titre") or r.get("title") or r.get("label") or f"Fuite {i}",
            "corps": r.get("corps") or r.get("body") or r.get("desc") or "",
            "preuves": r.get("preuves") or r.get("evidence") or r.get("proof") or "",
            "levier": r.get("levier") or r.get("fix") or r.get("lever") or "",
            "wa": r.get("wa") or r.get("weakaura") or "",
        })
    return leaks, None


# ----------------------------------------------------------------------------------
#  cross_boss_summary : synthèse factuelle neutre
# ----------------------------------------------------------------------------------
def build_cross_boss(standing, strengths, n_boss):
    gaps = [s["gap_pct"] for s in standing if s.get("gap_pct") is not None]
    if not gaps:
        return f"{n_boss} boss couverts."
    above = [s for s in standing if (s.get("gap_pct") or -1) >= 0]
    below = [s for s in standing if (s.get("gap_pct") or 0) < 0]
    best = max(standing, key=lambda s: s.get("gap_pct") if s.get("gap_pct") is not None else -1e9)
    worst = min(standing, key=lambda s: s.get("gap_pct") if s.get("gap_pct") is not None else 1e9)
    parts = [f"Sur les {n_boss} boss couverts, le standing vs le top-20 va de "
             f"{fr_pct(worst['gap_pct'])} ({worst['boss']}) à {fr_pct(best['gap_pct'])} ({best['boss']})."]
    if above:
        names = ", ".join(s["boss"] for s in sorted(above, key=lambda s: -s["gap_pct"])[:6])
        parts.append(f"{len(above)} boss au niveau ou au-dessus de la médiane top-20 ({names}).")
    if below:
        names = ", ".join(s["boss"] for s in sorted(below, key=lambda s: s["gap_pct"])[:4])
        parts.append(f"Les écarts négatifs se concentrent sur {names}.")
    parts.append("Les écarts relatifs localisent où regarder ; ce n'est pas un coût soustractif.")
    return " ".join(parts)


# ----------------------------------------------------------------------------------
#  Main
# ----------------------------------------------------------------------------------
def main():
    ctx, a = prcr.context()
    main_spec = ctx.reg["specs"]
    # spec dominante = celle du foundation (toutes les lignes la portent ici)
    foundation = json.load(open(ctx.dig("foundation.json"), encoding="utf-8"))
    phases = json.load(open(ctx.dig("phases.json"), encoding="utf-8"))
    ledger = json.load(open(ctx.dig("ledger.json"), encoding="utf-8"))
    try:
        perc = json.load(open(ctx.dig("percentiles.json"), encoding="utf-8"))
    except FileNotFoundError:
        perc = {}

    # spec affichée (depuis foundation, sinon main_spec du ledger)
    spec_seen = next((v.get("spec") for v in foundation.values() if v.get("spec")),
                     ledger.get("main_spec", ""))

    # index foundation/phases/perc par nom EN de boss (la clé est "Boss|DIFF")
    def by_boss_en(d):
        out = {}
        for k, v in d.items():
            en = v.get("boss") or k.split("|")[0]
            out.setdefault(en, v)
        return out

    F = by_boss_en(foundation)
    P = by_boss_en(phases)
    # percentiles.json est indexé par nom EN simple
    PC = perc

    standing = []
    bosses = {}

    for b in ctx.raid["bosses"]:
        en = b["en"]
        slug = b["slug"]
        fr_name = b["fr"]
        fe = F.get(en)
        if not fe:
            continue  # boss non couvert pour ce joueur

        jak = fe.get("jakpit", {})
        coh = fe.get("cohort", {})
        jp_dps = jak.get("dps_best")
        cohort_p50 = coh.get("p50")
        jp_dur = jak.get("dur")
        cohort_dur = coh.get("med_dur")
        g = gap_pct(jp_dps, cohort_p50)
        pc = PC.get(en, {})

        std = {
            "key": slug,
            "boss": en,
            "diff": fe.get("diff", ""),
            "jp_dps": _round(jp_dps),
            "cohort_med": _round(cohort_p50),
            "gap_pct": g,
            "jp_dur": jp_dur,
            "cohort_dur": cohort_dur,
            "pct": fe.get("pct_in_cohort"),
            "rank": pc.get("rank"),
            "total": pc.get("total"),
            "percentile_wcl": pc.get("percentile"),
        }
        standing.append(std)

        # --- cartes de phase ---
        pe = P.get(en)
        cohort_cpm_med = fe.get("cohort_cpm_med")
        jp_cpm = jak.get("cpm")  # cpm plein-combat (comparable à cohort_cpm_med)
        if pe:
            agg, mono = aggregate_phases(pe, cohort_p50)
            phase_cards = [finalize_phase(c) for c in agg]
        else:
            phase_cards, mono = [], True

        headline = make_headline(slug, phase_cards, std)
        narrative = make_narrative(slug, fr_name, std, phase_cards, mono, jp_cpm, cohort_cpm_med)
        n_seg = len(pe.get("segments", [])) if pe else 0
        method = (f"Standing depuis foundation (DPS best vs médiane top-20 p50, n={coh.get('n','?')}). "
                  + ("Combat mono-phase (lecture plein-combat). "
                     if mono else
                     f"Phases WCL agrégées par phase_id (cycles poolés, {n_seg} segments). ")
                  + "Écart relatif = distance à la cohorte, par phase quand la médiane par-phase est disponible.")

        bosses[slug] = {
            "boss": en,
            "diff": fe.get("diff", ""),
            "spec": pe.get("spec", spec_seen) if pe else spec_seen,
            "mono": mono,
            "method": method,
            "phases": phase_cards,
            "headline": headline,
            "narrative": narrative,
        }

    strengths = build_strengths(standing, bosses, n=5)
    leaks, leaks_note = build_leaks(ledger)
    cross = build_cross_boss(standing, strengths, len(standing))

    out = {
        "meta": {
            "n_boss": len(standing),
            "cohort": f"top-20 {spec_seen} {ctx.raid.get('raid_slug', 'raid')}",
            "spec": spec_seen,
            "note": ("Écarts = standing relatif vs top-20 (distance à la médiane, localise où "
                     "l'écart se concentre — pas un coût soustractif). Chaque driver cite les "
                     "boutons pilotes de la phase et le chiffre log correspondant."),
        },
        "standing": standing,
        "leaks": leaks,
        "strengths": strengths,
        "cross_boss_summary": cross,
        "bosses": bosses,
    }
    if leaks_note is not None:
        out["leaks_note"] = leaks_note

    dest = ctx.dig("phases_v2.json")
    with open(dest, "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, indent=2)

    n_cards = sum(1 for s in bosses.values())
    print(f"OK -> {dest}")
    print(f"   standing={len(standing)} boss | cartes={n_cards} | "
          f"leaks={len(leaks)}{' (vide — cas sans fuite chiffrée)' if not leaks else ''} | "
          f"strengths={len(strengths)} | spec={spec_seen}")


if __name__ == "__main__":
    main()
