#!/usr/bin/env python3
"""verify_phases.py — GATE 3 (re-dérivation phase-à-phase), class-agnostic.

PORT générique de ~/raids/jakpit-warlock/verify_gate3_phases.py.
Re-calcule INDÉPENDAMMENT des digests, depuis raid.db (events bruts via phaselib),
les chiffres-clés de CHAQUE carte de phase de digests/phases_v2.json, et les DIFFère
aux valeurs écrites. Toute divergence > tolérance = MISMATCH (BLOCKER).

Ce que ce module re-dérive, par carte de boss × phase de phases_v2.json["bosses"] :
  • jp_dps          — DPS de la phase. Re-calculé du GRAPH DamageDone (jamais empoisonné),
                      band-aligné (target-count) si kind=band, fenêtre WCL si kind=wcl,
                      sinon fenêtre temporelle [a,b] dérivée du label/window.
  • cohort_med_dps  — médiane cohorte top-20 (même méthode, spec-match du boss).
  • jp_uptime[DoT]  — uptime RECALCULÉ apply/refresh→remove (jamais le champ WCL).
  • key_casts       — nb de casts d'un bouton de rotation extrait de la string key_casts,
                      re-compté via casts_in sur la fenêtre de la phase.

GARDE-FOUS (hérités, gravés in-line) :
  • DPS lu UNIQUEMENT du graph DamageDone via phaselib.window_damage (le graph DamageTaken
    est empoisonné ×100 par des aptitudes nominal 1e9 → JAMAIS utilisé ici).
  • sanity_ratio (graph≈jp_dmg ∈ [0.95,1.05]) vérifié par kill avant d'exploiter le graph ;
    hors plage → la re-dérivation DPS du kill est marquée NON-FIABLE (pas un MISMATCH muet).
  • uptime toujours RE-calculé (jamais le champ uptime WCL non fiable).
  • Aucun ID/boss/DoT codé en dur : DoT cœur, noms, spec, boss-list viennent du registre via
    prcr (core_dots / dot_names / spec_of) et de coverage()/foundation.json.

Sortie : liste PASS/MISMATCH/SKIP par claim atomique. Importé par verify.py (fonction run()),
mais lançable seul pour debug : `python3 verify_phases.py --player X --class Y [--tol 0.20]`.

Tolérance par défaut ±20 % RELATIF (héritée de l'original : les bandes/fenêtres dérivées ont
un bruit d'échantillonnage ; un écart < 20 % n'est PAS un mensonge, > 20 % en est un).
"""
import os
import re
import sys
import json

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import prcr        # noqa: E402
import phaselib as P  # noqa: E402


# ════════════════════════════════ helpers de résolution registre/boss ════════════════════════════════
def _slug_to_en(ctx, slug):
    """slug de carte (phases_v2 key) → nom EN canonique via le registre raid.
    JAMAIS un transform de string (korkron→Kor'kron, garrosh→Garrosh Hellscream)."""
    for b in ctx.raid["bosses"]:
        if b["slug"] == slug:
            return b["en"]
    return None


def _spec_dots_meta(ctx, spec):
    """(core_ids, {id:name}, {alias_lower:id}, {id:dur_ms}, dot_id_set) pour la spé — registre seul.
    L'index d'alias agrège DEUX sources du registre (zéro hardcode) :
      • dots[*].name        → noms d'affichage FR ('Agonie', 'Affliction instable', …)
      • spec.sig[id]        → noms/ABRÉVIATIONS EN de signature ('Agony','Unstable Affliction','Haunt')
    chacun + son 1er token. Couvre les clés d'uptime EN/FR/abrégées de phases_v2 sans table en dur."""
    core = list(prcr.core_dots(ctx.reg, spec))           # ids DoT « cœur » (gate pleine-capture)
    names = prcr.dot_names(ctx.reg, spec)                 # {id:name FR} (tous les DoT entretenus)
    dur = prcr.dot_dur(ctx.reg, spec)                     # {id:dur_ms}
    dot_ids = set(int(i) for i in names)
    sd = prcr.spec_of(ctx.reg, spec)
    by_name = {}

    def _reg(alias, i):
        if not alias:
            return
        by_name.setdefault(alias.lower(), int(i))
        by_name.setdefault(alias.split()[0].lower(), int(i))

    for i, n in names.items():                            # noms FR des DoT
        _reg(n, i)
    for i, n in (sd.get("sig", {}) or {}).items():        # noms/abréviations EN — UNIQUEMENT si c'est un DoT
        if int(i) in dot_ids:
            _reg(n, i)
    return core, names, by_name, dur, dot_ids


_EMB_ID_RE = re.compile(r"(\d{2,7})")


def _uptime_label_to_id(by_name, label, dot_ids=None):
    """résout une clé d'uptime de phases_v2 → id DoT, class-agnostic et tolérant aux clés
    composites réelles ('UA', 'Agony', 'agony_980', 'UA_30108_room1_best', 'corruption_146739').
    Ordre : (1) id numérique EMBARQUÉ dans le label (validé ∈ dot_ids) — couvre les clés _<id>_… ;
            (2) alias exact insensible casse ; (3) fold-prefix sur le 1er token alpha du label.
    Retourne None pour les clés non-DoT ('note', 'core_dps', 'ST_dps_*', 'DarkSoul_s')."""
    if not label or label.lower().startswith("note"):
        return None
    # (1) id embarqué (le plus fiable : présent dans les clés _<id>_room1_best / agony_980)
    if dot_ids:
        for m in _EMB_ID_RE.findall(label):
            if int(m) in dot_ids:
                return int(m)
    ll = label.lower()
    # (2) alias exact (couvre 'agony'/'corruption'/'haunt'/'agonie'/'affliction instable'…)
    if ll in by_name:
        return by_name[ll]
    # (3) 1er token alpha == alias exact (couvre 'Agony_main', 'corruption_146739' sans id valide).
    #     PAS de fold-prefix flou (3 lettres) : 'core_dps'→'cor'~'corruption' serait un faux positif.
    #     Les abréviations non portées par le registre (ex 'UA' nu) restent None → SKIP loggé, jamais
    #     deviné. Pour les rendre résolubles : ajouter l'alias dans le 'sig' du registre.
    tok = re.split(r"[_\s\-]", ll, 1)[0]
    if tok != ll and tok in by_name:
        return by_name[tok]
    return None


# parser de la string key_casts STRUCTURÉE : "MaleficGrasp=6 (1.4/min) | DrainSoul=10 ... | SoulSwap=63"
# (format produit par segment/consolidate). On exige le séparateur '=' SANS espace (Name=N), ce qui
# distingue la forme structurée de la PROSE libre ('... = 507431 vs ...', 'JP: SoulSwap 6, ...').
_KC_RE = re.compile(r"([A-Za-zÀ-ÿ][A-Za-zÀ-ÿ:’'()_\-]{1,})=(\d+)")


def _parse_key_casts(s):
    """{nom_court: n} depuis une string key_casts STRUCTURÉE uniquement. Retourne {} si la string
    est de la PROSE (pas de paires Name=N collées) — on NE devine PAS de comptes dans une phrase
    (piège vérifié : 'opener = 507431 vs' produisait un faux casts[s])."""
    if not s or not isinstance(s, str):
        return {}
    # garde-fou : la forme structurée contient au moins une paire 'Name=N' (sans espace avant =).
    out = {}
    for m in _KC_RE.finditer(s):
        name = m.group(1).strip()
        if len(name) < 2:   # rejette les tokens d'une lettre (bruit de prose)
            continue
        try:
            out[name] = int(m.group(2))
        except ValueError:
            pass
    return out


def _keycast_name_to_id(ctx, spec, name):
    """nom court de bouton (key_casts) → ability_id via le registre keycast (insensible casse).
    Match EXACT d'abord ; fold-prefix UNIQUEMENT pour des noms longs (≥4) pour éviter qu'un token
    court ('s') ne préfixe-matche 'SoulSwap' (faux positif vérifié)."""
    kc = prcr.keycast(ctx.reg, spec)  # {id:nom court}
    nl = name.lower()
    for i, n in kc.items():
        if n.lower() == nl:
            return i
    if len(nl) >= 4:
        for i, n in kc.items():
            if n.lower().startswith(nl) or nl.startswith(n.lower()):
                return i
    return None


# ════════════════════════════════ fenêtres temporelles (fallback label/window) ════════════════════════════════
_WIN_RE = re.compile(r"(\d+)\s*[-–]\s*(\d+)\s*s")


def _window_from_text(*texts):
    """(a_ms, b_ms) d'une fenêtre temporelle CONTIGUË extraite de 'window'/'label' ('0-20s',
    '96-157 s'). Retourne None si AUCUNE ou si PLUSIEURS fenêtres (ex '0-122s + 182-224s', phase
    fragmentée) : une fenêtre fragmentée n'est PAS re-comptable sur un seul intervalle → SKIP plutôt
    que comparer sur une fenêtre PARTIELLE (faux MISMATCH vérifié sur Iron Juggernaut)."""
    for t in texts:
        if not t:
            continue
        ms = _WIN_RE.findall(str(t))
        if len(ms) == 1:
            a, b = int(ms[0][0]), int(ms[0][1])
            if b > a:
                return a * 1000, b * 1000
        elif len(ms) > 1:
            return None  # fenêtre fragmentée → non re-dérivable déterministiquement
    return None


# ════════════════════════════════ re-dérivation d'une carte de boss ════════════════════════════════
def _boss_spec_diff(c, found, en):
    """(spec, diff) CANONIQUE du boss = celui analysé par les digests (foundation '<boss>|<diff>'.spec).
    Fallback : spé la + jouée. Multi-spec-safe (cf bug Siegecrafter Démo+Aff)."""
    for fk, fv in (found or {}).items():
        if fk == "_meta":
            continue
        if fv.get("boss") == en and fv.get("spec"):
            return fv["spec"], fv.get("diff")
    r = c.execute("SELECT spec, diff, COUNT(*) n FROM jp_kill WHERE boss=? GROUP BY spec ORDER BY n DESC LIMIT 1",
                  (en,)).fetchone()
    return (r["spec"], r["diff"]) if r else (None, None)


def _rederive_card(c, ctx, slug, card, tol, log, found):
    """re-dérive toutes les phases d'une carte (1 boss). Appends des records dans `log`.
    `found` = foundation.json (résout la spé canonique du boss, multi-spec-safe)."""
    en = _slug_to_en(ctx, slug)
    if en is None:
        log.append(("SKIP", f"{slug}: slug absent du registre raid", None))
        return
    fr = ctx.boss_fr(en)
    # spé/diff CANONIQUES = celles que les digests ANALYSENT (foundation.json), pas une spé arbitraire.
    # Critique pour les JOUEURS MULTI-SPEC : un boss peut avoir plusieurs kills de specs distinctes
    # (ex Siegecrafter Démo+Aff) → SELECT … LIMIT 1 renverrait le mauvais kill.
    cspec, cdiff = _boss_spec_diff(c, found, en)
    if not cspec:
        log.append(("SKIP", f"{fr}: aucun jp_kill", None))
        return
    spec = cspec
    diff = card.get("diff") or cdiff
    k = P.best_kill_dps(c, en, diff, spec)
    if not k:
        log.append(("SKIP", f"{fr} {diff} {spec}: best_kill_dps=None", None))
        return
    report, fid, dur = k["report"], k["fid"], k["dur"]
    dur_ms = int(dur * 1000)
    sid = P.main_sid(c, report, fid)
    core, names, by_name, dur_map, dot_ids = _spec_dots_meta(ctx, spec)

    # sanity du kill : graph DamageDone ≈ jp_dmg → garde-fou anti-poison/anti-dérivation cassée
    sr = P.sanity_ratio(c, report, fid)
    reliable = sr is not None and 0.95 <= sr <= 1.05
    if not reliable:
        log.append(("SKIP", f"{fr}: sanity_ratio={sr} hors [0.95,1.05] → DPS graph NON FIABLE "
                            f"(re-dérivation DPS de ce boss désactivée, PAS un MISMATCH muet)", None))

    fs, series = P.graph_series(c, report, fid, "jp_graph")

    # pré-calc band cohorte (une fois par boss) + band joueur, si au moins une phase kind=band
    has_band = any(ph.get("kind") == "band" for ph in card.get("phases", []))
    jp_band = P.log_band_dps(c, report, fid, sid, "jp", core) if has_band else {}
    coh_band = P.cohort_band_dps(c, en, diff, spec, core) if has_band else {}

    # cohorte WCL-phase (une fois) si au moins une phase kind=wcl
    has_wcl = any(ph.get("kind") == "wcl" for ph in card.get("phases", []))
    coh_wcl = P.cohort_wcl_phase_dps(c, en, diff, spec) if has_wcl else {}
    wcl_jp = P.wcl_phases(c, report, fid, "jp", dur_ms) if has_wcl else []

    # Segments WCL groupés par phase_id (ordre de 1re apparition), pour re-dériver une phase
    # POOLÉE comme le builder (build_phases_v2.aggregate_phases : Σ dégâts segments / Σ durées).
    # CRITIQUE pour les phases ENTRELACÉES (Immerseus P1=6 segments épars, Iron Jugg/Malkorok/Thok
    # P1=2 segments) : build_phases_v2 écrit la fenêtre carte comme min(start)-max(end), un intervalle
    # CONTIGU qui chevauche les AUTRES phases ; re-dériver sur cette fenêtre balaierait le dégât des
    # phases voisines (faux MISMATCH vérifié sur Immerseus : span 0-298s = 95% du combat). On re-dérive
    # donc sur les VRAIS segments disjoints du phase_id (même formule A9 des deux côtés), pas la fenêtre.
    wcl_seg_by_pid = {}          # {phase_id: [(a_ms,b_ms), ...]} segments disjoints
    wcl_pid_order = []           # phase_id dans l'ordre de 1re apparition (= ordre des cartes)
    for _idx, _pid, _a, _b in wcl_jp:
        if _pid not in wcl_seg_by_pid:
            wcl_seg_by_pid[_pid] = []
            wcl_pid_order.append(_pid)
        wcl_seg_by_pid[_pid].append((_a, min(_b, dur_ms)))

    def _card_pid(ph_label, card_index):
        """phase_id WCL d'une carte. build_phases_v2 émet 1 carte par phase_id (ordre 1re
        apparition) et la libelle 'Phase {pid}'. On lit le pid du label (le plus fiable) ; à
        défaut on retombe sur l'ordre positionnel. None si non résoluble (→ pas de re-dérivation
        poolée, l'appelant retombe sur la fenêtre/bande — jamais un MISMATCH muet)."""
        m = re.search(r"(\d+)", ph_label or "")
        if m and int(m.group(1)) in wcl_seg_by_pid:
            return int(m.group(1))
        if card_index < len(wcl_pid_order):
            return wcl_pid_order[card_index]
        return None

    def _pooled_window_dps(segs):
        """DPS poolé sur des segments disjoints = Σ window_damage(seg) / Σ durées (formule A9,
        identique à segment.py/build_phases_v2). Lit le graph DamageDone (jamais empoisonné)."""
        tot_dmg = 0.0
        tot_dur_ms = 0
        for a, b in segs:
            d, _ = P.window_damage(fs, series, a, b)
            tot_dmg += d
            tot_dur_ms += (b - a)
        return round(tot_dmg / (tot_dur_ms / 1000.0)) if tot_dur_ms else None

    def _pooled_casts(segs, aid):
        """nb de casts d'un bouton poolé sur des segments disjoints (Σ casts_in par segment) —
        même découpage que le DPS poolé. Évite de compter les casts des phases voisines qui
        tomberaient dans la fenêtre contiguë min(start)-max(end)."""
        return sum(P.casts_in(c, report, fid, a, b).get(aid, 0) for a, b in segs)

    def band_label_of(ph_label, ph_kind):
        """mappe un label de phase band vers la clé band phaselib ('ST'/'core'/'wave'),
        ou None si le label ne dénote pas DÉTERMINISTIQUEMENT une bande (→ SKIP, jamais deviné).
        default_band : ST(≤1)/core(2-3)/wave(4+). Matching par MOT (word-boundary) pour ne pas
        confondre 'burst'/'sustained' avec 'st' (piège substring vérifié sur korkron)."""
        l = (ph_label or "").lower()
        toks = set(re.split(r"[^a-zà-ÿ0-9+]+", l))  # tokens alpha-num du label

        def has(*needles):
            return any(n in toks for n in needles)
        if has("wave", "vague", "4+") or "4+" in l:
            return "wave"
        if has("core") or "2-3" in l or "2-cibles" in l or "2 cibles" in l or "3 cibles" in l:
            return "core"
        if has("st", "mono", "single") or "1 cible" in l or "single-target" in l:
            return "ST"
        return None

    for pi, ph in enumerate(card.get("phases", [])):
        tag = f"{slug}/P{pi}:{ph.get('label','?')}"
        kind = ph.get("kind")

        # ---- jp_dps -------------------------------------------------------------------
        # On ne RÉFUTE que ce qu'on sait re-dériver DÉTERMINISTIQUEMENT :
        #   • bande mappable (kind=band) → bandes target-count ;
        #   • phase WCL (kind=wcl)       → POOL des segments disjoints du phase_id (cf builder) ;
        #   • sinon fenêtre TEMPORELLE explicite ('a-bs' dans window/label).
        # NE PAS re-dériver une phase WCL via sa string window : build_phases_v2 la collapse en
        # min(start)-max(end) (contigu), ce qui chevauche les phases voisines pour une phase
        # entrelacée → faux MISMATCH (vérifié Immerseus). On poole les VRAIS segments du phase_id.
        claim_dps = ph.get("jp_dps")
        if claim_dps is not None and reliable and series:
            got = None
            why = "fenêtre/bande non re-dérivable déterministiquement"
            if kind == "band":
                bl = band_label_of(ph.get("label"), kind)
                if bl and bl in jp_band:
                    got = jp_band[bl]["dps"]
                else:
                    why = "label de bande non mappable (ST/core/wave) — pas de réfutation déterministe"
            elif kind == "wcl":
                pid = _card_pid(ph.get("label"), pi)
                if pid is not None and wcl_seg_by_pid.get(pid):
                    got = _pooled_window_dps(wcl_seg_by_pid[pid])  # Σ dégâts segments / Σ durées (A9)
                else:
                    why = "phase WCL non résolue à un phase_id segmenté (jp_phase ≤1 ligne en MoP)"
            else:
                w = _window_from_text(ph.get("window"), ph.get("label"))
                if w:
                    got = round(P.window_dps(fs, series, w[0], min(w[1], dur_ms)))
                else:
                    why = "pas de fenêtre temporelle explicite (window/label) — phase non reconstructible"
            if got is not None:
                _diff(log, f"{tag} jp_dps", claim_dps, got, tol)
            else:
                log.append(("SKIP", f"{tag} jp_dps : {why}", None))
        elif claim_dps is not None and not reliable:
            log.append(("SKIP", f"{tag} jp_dps : kill non fiable (sanity)", None))

        # ---- cohort_med_dps -----------------------------------------------------------
        claim_coh = ph.get("cohort_med_dps")
        if claim_coh is not None:
            got = None
            if kind == "band":
                bl = band_label_of(ph.get("label"), kind)
                if bl and bl in coh_band:
                    got = coh_band[bl]["dps_med"]
            elif kind == "wcl":
                # cohorte par phase_id WCL : valide UNIQUEMENT si la cohorte expose AUSSI des phases
                # WCL (coh_wcl rempli). Sinon (MoP : 1 ligne) → non re-dérivable, SKIP.
                # PORTABILITÉ (2026-06-26, boss à phases CYCLIQUES type Garrosh : séquence phase_id
                # 1,2,3,2,3,4 → 6 segments mais 4 cartes poolées par phase_id) : résoudre le phase_id
                # de la CARTE via _card_pid (comme jp_dps L317), PAS via wcl_jp[pi] (indexé segment :
                # wcl_jp[3] = 4e segment = phase_id 2, ≠ carte « Phase 4 »=phase_id 4) → sinon la
                # médiane cohorte d'une AUTRE phase est comparée (faux MISMATCH P4=valeur de P2).
                _pid = _card_pid(ph.get("label"), pi)
                if _pid is not None:
                    got = coh_wcl.get(_pid)
            if got is not None:
                # cohorte = MÉDIANE d'agrégats (bandes/phases regroupées) → bruit d'alignement
                # supérieur au DPS plein du joueur ; tolérance assouplie à max(tol, 0.25).
                _diff(log, f"{tag} cohort_med_dps", claim_coh, got, max(tol, 0.25))
            else:
                log.append(("SKIP", f"{tag} cohort_med_dps : cohorte non re-dérivable "
                                    f"(bande non mappable ou phases WCL absentes côté cohorte)", None))

        # ---- jp_uptime[DoT] -----------------------------------------------------------
        jup = ph.get("jp_uptime")
        if isinstance(jup, dict):
            # certaines cartes réutilisent jp_uptime pour de la DOT-LOAD (nb cibles simultanées,
            # ex 1.71) et non un uptime — signalé par une clé note 'dotload'. On ne compare PAS
            # ces valeurs comme des uptimes (≠ quantité). SKIP explicite.
            is_dotload = any("dotload" in str(kk).lower() or "dot_load" in str(kk).lower()
                             for kk in jup)
            # fenêtre d'évaluation : fenêtre temporelle explicite, sinon plein combat UNIQUEMENT
            # pour une carte mono-phase (sinon le best-target plein-combat ≠ l'uptime de sous-phase
            # → faux MISMATCH). single_phase = la carte n'a qu'1 phase OU mono=true.
            w = _window_from_text(ph.get("window"), ph.get("label"))
            single_phase = (len(card.get("phases", [])) == 1) or bool(card.get("mono"))
            for lab, val in jup.items():
                if str(lab).lower().startswith("note") or not isinstance(val, (int, float)):
                    continue
                aid = _uptime_label_to_id(by_name, lab, dot_ids)
                if aid is None:
                    log.append(("SKIP", f"{tag} uptime[{lab}] : DoT non résolu au registre", None))
                    continue
                if is_dotload:
                    log.append(("SKIP", f"{tag} uptime[{lab}] : dict marqué dot-load (≠ uptime) — non comparé", None))
                    continue
                # normalisation : phases_v2 mélange FRACTION (0.809) et POURCENTAGE (95.4).
                claim_frac = round(val / 100.0, 3) if val > 1.5 else round(val, 3)
                if not (0.0 <= claim_frac <= 1.0):
                    log.append(("SKIP", f"{tag} uptime[{lab}] : valeur {val} hors [0,1] normalisée → pas un uptime", None))
                    continue
                if w:
                    a, b = w[0], min(w[1], dur_ms)
                elif single_phase:
                    a, b = 0, dur_ms
                else:
                    log.append(("SKIP", f"{tag} uptime[{lab}] : sous-phase sans fenêtre explicite "
                                        f"(plein-combat fausserait le best-target)", None))
                    continue
                got = round(P.uptime_in(c, report, fid, sid, aid, a, b), 3)
                # tolérance uptime ABSOLUE ±0.07 (7 pp) — best-target clampé bruité sur sous-fenêtres
                _diff_abs(log, f"{tag} uptime[{lab}]", claim_frac, got, 0.07)

        # ---- key_casts (boutons re-comptés) -------------------------------------------
        # On ne compte que sur un découpage DÉTERMINABLE : segments disjoints du phase_id WCL
        # (kind=wcl, même pool que le DPS — sinon les casts des phases voisines tombant dans la
        # fenêtre contiguë min(start)-max(end) gonfleraient le compte : faux MISMATCH Multi-Shot
        # 7→9 vérifié Immerseus), fenêtre texte 'a-bs', ou carte mono-phase. Sinon SKIP.
        kc = _parse_key_casts(ph.get("key_casts"))
        if kc:
            pooled_segs = None
            if kind == "wcl":
                pid = _card_pid(ph.get("label"), pi)
                if pid is not None and wcl_seg_by_pid.get(pid):
                    pooled_segs = wcl_seg_by_pid[pid]
            w = _window_from_text(ph.get("window"), ph.get("label"))
            single_phase = (len(card.get("phases", [])) == 1) or bool(card.get("mono"))
            if pooled_segs is None and not w and not single_phase:
                log.append(("SKIP", f"{tag} key_casts : sous-phase sans fenêtre explicite — non re-compté", None))
            else:
                def _count(aid):
                    if pooled_segs is not None:
                        return _pooled_casts(pooled_segs, aid)
                    a, b = (w[0], min(w[1], dur_ms)) if w else (0, dur_ms)
                    return P.casts_in(c, report, fid, a, b).get(aid, 0)
                checked = 0
                for name, n_claim in kc.items():
                    aid = _keycast_name_to_id(ctx, spec, name)
                    if aid is None:
                        continue
                    _diff_casts(log, f"{tag} casts[{name}]", n_claim, _count(aid), tol)
                    checked += 1
                    if checked >= 2:   # 2 boutons/phase suffisent à détecter une fabrication
                        break
                if checked == 0:
                    log.append(("SKIP", f"{tag} key_casts : aucun bouton résolu au registre keycast", None))


# ════════════════════════════════ comparateurs (schéma de preuve forcé) ════════════════════════════════
def _record(log, verdict, name, claim, got, detail=""):
    """record atomique = (verdict, message, preuve dict {valeur_recalculée, valeur_CR, ...})."""
    proof = {"claim": claim, "recalc": got}
    msg = f"{name}: CR={claim} recalc={got}{(' ' + detail) if detail else ''}"
    log.append((verdict, msg, proof))


def _diff(log, name, claim, got, tol):
    """diff RELATIF (DPS). got=None → SKIP (non re-dérivable, pas un échec)."""
    if got is None:
        log.append(("SKIP", f"{name}: non re-dérivable (CR={claim})", None))
        return
    if claim in (0, None):
        _record(log, "PASS" if got in (0, None) else "MISMATCH", name, claim, got)
        return
    d = abs(got - claim) / abs(claim)
    _record(log, "PASS" if d <= tol else "MISMATCH", name, claim, got, f"(écart {d*100:.0f}%)")


def _diff_abs(log, name, claim, got, tol_abs):
    """diff ABSOLU (uptime/fraction)."""
    if got is None:
        log.append(("SKIP", f"{name}: non re-dérivable (CR={claim})", None))
        return
    d = abs(got - claim)
    _record(log, "PASS" if d <= tol_abs else "MISMATCH", name, claim, got, f"(écart {d:.3f})")


def _diff_casts(log, name, claim, got, tol):
    """diff de comptes de casts : OK si |Δ|≤1 OU écart relatif ≤ tol (bornes de fenêtre floues)."""
    if got is None:
        log.append(("SKIP", f"{name}: non re-dérivable", None))
        return
    if abs(got - claim) <= 1:
        _record(log, "PASS", name, claim, got, "(|Δ|≤1)")
        return
    d = abs(got - claim) / abs(claim) if claim else 1.0
    _record(log, "PASS" if d <= tol else "MISMATCH", name, claim, got, f"(écart {d*100:.0f}%)")


# ════════════════════════════════ entrée module ════════════════════════════════
def run(ctx, tol=0.20):
    """re-dérive toutes les cartes de phases_v2.json. Retourne la liste de records
    [(verdict, message, proof), ...]. verdict ∈ {PASS, MISMATCH, SKIP}."""
    log = []
    pv_path = ctx.dig("phases_v2.json")
    if not os.path.exists(pv_path):
        log.append(("SKIP", "phases_v2.json absent → re-dérivation phase-à-phase ignorée "
                            "(contenu IA pas encore produit)", None))
        return log
    pv = json.load(open(pv_path, encoding="utf-8"))
    bosses = pv.get("bosses", {})
    if not bosses:
        log.append(("SKIP", "phases_v2.json sans 'bosses'", None))
        return log
    fp = ctx.dig("foundation.json")
    found = json.load(open(fp, encoding="utf-8")) if os.path.exists(fp) else {}
    c = ctx.be.con
    for slug, card in bosses.items():
        try:
            _rederive_card(c, ctx, slug, card, tol, log, found)
        except Exception as e:  # une carte qui crash ne doit pas masquer les autres
            log.append(("MISMATCH", f"{slug}: exception pendant re-dérivation: {e}", {"error": str(e)}))
    return log


def _extra(p):
    p.add_argument("--tol", type=float, default=0.20, help="tolérance relative DPS/casts (défaut 0.20)")


if __name__ == "__main__":
    ctx, a = prcr.context(extra=_extra)
    records = run(ctx, tol=a.tol)
    npass = sum(1 for v, _, _ in records if v == "PASS")
    nmis = sum(1 for v, _, _ in records if v == "MISMATCH")
    nskip = sum(1 for v, _, _ in records if v == "SKIP")
    for v, msg, _ in records:
        mark = {"PASS": "  ✓", "MISMATCH": "  ✗ MISMATCH", "SKIP": "  · skip"}[v]
        print(mark, msg)
    print("\n" + "=" * 64)
    print(f"GATE 3 PHASES : {npass} PASS · {nmis} MISMATCH · {nskip} SKIP")
    if nmis:
        print("→ des chiffres de phase ne se re-dérivent PAS (±tol) — BLOCKER")
        sys.exit(1)
    print("→ toutes les phases re-dérivées concordent (±tol) · OK")
