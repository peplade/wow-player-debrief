#!/usr/bin/env python3
"""opener.py — OUVERTURE + alignement burst (snapshot-CD / pré-pot / trinkets), class-agnostic.

Porté de jakpit-warlock/opener.py. Toute donnée class-spécifique vient du REGISTRE
(prcr) ; la topologie de BURST PAR BOSS vient du REGISTRE RAID (raid/<slug>_burst.json,
chargé via ctx.burst) — c'est couplé au RAID, pas à la classe. La spé jouée vient de
jp_kill.spec (rempli class-agnostiquement par extract).

Levier générique : pour les spés à snapshot DoT, l'alignement du CD pivot (Dark Soul /
équiv., reg.snapshot_cd) est le levier n°1 ; le levier raid = aligner le burst sur la
fenêtre lust/amp méta du boss. Pour les spés SANS snapshot, on rapporte quand même le
pré-pot + l'open30 + le lust (universels) ; le bloc snapshot-CD est simplement vide.

Par boss best-kill du joueur :
  - séquence d'ouverture (premiers 30 s, casts ordonnés via prcr.keycast)
  - DPS d'ouverture [0,30s] joueur vs cohorte médiane (fenêtre FIXE, pas clampée-phase →
    teste si le creux P1 est réel et non un artefact de durée de phase)
  - pré-pot (potion via BUFF, pas cast), nb total de potions vs attendu, régime
  - lust RÉEL de son raid (buff sur le joueur) — sépare raid-driven vs player-driven
  - fenêtres du CD snapshot (ts) + position vs fenêtre burst méta (pull / execute)

Écrit digests/opener.json. Lecture seule sur raid.db. DONNÉES (verdicts au ledger).

GARDE-FOUS (commentés en place) :
  - 1 SEULE potion in-combat autorisée (invariant A13) : on COMPTE prepot + re-pots et on
    n'invente jamais de gain ; le détail va au ledger pour le sim apparié.
  - PRÉ-POT = buff carryover, PAS un cast in-fight : on détecte le removebuff ORPHELIN
    ~22-25s (buff porté depuis avant le pull). NE PAS refaire un détecteur prepull→wipe
    (abandonné) : ici on ne fait QUE lire un buff déjà présent, pas inférer un pull raté.
  - snapshot = play PAR-COUP (gain déterministe par fenêtre), jamais une moyenne lissée :
    on rapporte la position de CHAQUE fenêtre, pas un agrégat.

Usage : python3 opener.py --player <Nom> --class <slug> [--raid soo] [--workdir ...]
"""
import os
import sys
import json
import statistics as st

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import prcr  # noqa: E402

ctx, a = prcr.context()
be = ctx.be
c = be.con  # raid.db du Backend (row_factory=sqlite3.Row)

LUST = tuple(prcr.lust_ids(ctx.reg))          # effets Lust/Héro à pister (registre)
POTS = tuple(prcr.potion_ids(ctx.reg))        # potions DPS in-combat (registre)
PRE_POT = POTS[0] if POTS else None           # potion principale (détection pré-pot/re-pot)
OPEN_S = 30                                    # fenêtre d'ouverture FIXE (pas clampée-phase)


def graph_series(report, fid, gtable, player=None):
    pc = " AND player=?" if player else ""
    args = (report, fid) + ((player,) if player else ())
    g = c.execute(f"SELECT payload FROM {gtable} WHERE report=? AND fid=?{pc}", args).fetchone()
    if not g:
        return None, []
    p = json.loads(g["payload"])
    fs = p.get("startTime", 0)
    out = []
    for s in p.get("series", []):
        if not s.get("data") or s.get("name") == "Total" or s.get("type") == "Total":
            continue
        out.append({"ps": s.get("pointStart", fs), "iv": s.get("pointInterval") or 1, "data": s["data"]})
    return fs, out


def window_dps(fs, series, a_ms, b_ms):
    """DPS moyen sur [a,b] = dégât-recouvrant / durée (buckets DPS, recouvrement pondéré)."""
    acc = 0.0
    for s in series:
        ps, iv, data = s["ps"], s["iv"], s["data"]
        for i, v in enumerate(data):
            if not v:
                continue
            b0 = (ps + i * iv) - fs
            b1 = b0 + iv
            ov = max(0.0, min(b1, b_ms) - max(b0, a_ms))
            if ov > 0:
                acc += v * (ov / 1000.0)
    return acc / ((b_ms - a_ms) / 1000) if b_ms > a_ms else 0


def snapcd_starts(report, fid, snap_id, table="jp_aura", player=None):
    """ts des applications (apply) du buff CD-snapshot (Dark Soul / équiv.) sur le joueur."""
    if not snap_id:
        return []
    pc = " AND player=?" if player else ""
    args = (report, fid, snap_id) + ((player,) if player else ())
    ev = c.execute(
        f"SELECT ts_rel FROM {table} WHERE report=? AND fid=? AND ability_id=?{pc} "
        f"AND kind LIKE 'buff:apply%' ORDER BY ts_rel", args).fetchall()
    return [r["ts_rel"] for r in ev]


def best_kill(boss, diff, spec):
    """meilleur kill (max DPS) du joueur sur (boss, diff, spec) — cohérent foundation/header."""
    jr = c.execute("SELECT report,fid,dur FROM jp_kill WHERE boss=? AND diff=? AND spec=?",
                   (boss, diff, spec)).fetchall()
    if not jr:
        return None
    return max(jr, key=lambda r: c.execute(
        "SELECT COALESCE(SUM(total),0) t FROM jp_dmg WHERE report=? AND fid=?",
        (r["report"], r["fid"])).fetchone()["t"] / (r["dur"] or 1))


found = json.load(open(ctx.dig("foundation.json"), encoding="utf-8"))
out = {}
print(f"{'boss':24s} {'d':3s} {'burst':8s} | open30 J|coh   | pot SCpull SCn(att) | snapCD times (s, frac)")
for kk, v in found.items():
    if kk == "_meta":
        continue
    boss, diff = v["boss"], v["diff"]
    # spé jouée sur CE boss — depuis jp_kill.spec (== foundation v["spec"]) ; clés registre.
    spec = v.get("spec")
    if not spec or spec == "?":
        print(f"{ctx.boss_fr(boss):24s} {diff:3s} spé inconnue — skip", flush=True)
        continue
    jb = best_kill(boss, diff, spec)
    if jb is None:
        print(f"{ctx.boss_fr(boss):24s} {diff:3s} pas de kill {spec} — skip", flush=True)
        continue
    report, fid, dur = jb["report"], jb["fid"], jb["dur"]
    dur_ms = dur * 1000
    KEYCAST = prcr.keycast(ctx.reg, spec)         # boutons suivis (registre, par spé)
    SNAP_CD = prcr.snapshot_cd(ctx.reg, spec)     # id pivot snapshot (None si pas de snapshot)

    fs, series = graph_series(report, fid, "jp_graph")
    jopen = window_dps(fs, series, 0, OPEN_S * 1000) if series else 0
    # cohorte open30 médian (même spé)
    coh = c.execute("SELECT report,fid,dur FROM tp_kill WHERE boss=? AND diff=? AND spec=?",
                    (boss, diff, spec)).fetchall()
    co = []
    for r in coh:
        cfs, cs = graph_series(r["report"], r["fid"], "tp_graph", player=None)
        if not cs:
            # tp_graph est keyé par player → retenter avec le player du parse
            pl = c.execute("SELECT player FROM tp_kill WHERE report=? AND fid=?",
                           (r["report"], r["fid"])).fetchone()
            cfs, cs = graph_series(r["report"], r["fid"], "tp_graph", player=pl["player"] if pl else None)
        if cs:
            co.append(window_dps(cfs, cs, 0, OPEN_S * 1000))
    cohopen = round(st.median(co)) if co else None

    # opener cast sequence (premiers 30s) — libellés via le registre keycast
    seq = c.execute("SELECT ts_rel,ability_id FROM jp_cast WHERE report=? AND fid=? AND ts_rel<? ORDER BY ts_rel",
                    (report, fid, OPEN_S * 1000)).fetchall()
    open_seq = [(round(r["ts_rel"] / 1000, 1), KEYCAST.get(r["ability_id"], str(r["ability_id"]))) for r in seq]

    # POTIONS via le BUFF (PAS le cast) : une pré-pot est consommée à -1s → AUCUN cast in-fight,
    # juste un removebuff ORPHELIN ~22-25s (buff porté depuis avant le pull). Le re-pot combat
    # = applybuff à t>0. [La détection par cast est AVEUGLE à la pré-pot → faux "jamais de pré-pot".]
    # Garde-fou : pré-pull = buff carryover, on LIT un buff, on ne déduit PAS un pull raté.
    prepot = False
    combat_pots = 0
    combat_times = []
    if PRE_POT:
        pev = c.execute("SELECT ts_rel,kind FROM jp_aura WHERE report=? AND fid=? AND ability_id=? "
                        "AND kind LIKE 'buff:%' ORDER BY ts_rel", (report, fid, PRE_POT)).fetchall()
        opened = False
        for e in pev:
            if "apply" in e["kind"]:
                if not opened:
                    combat_pots += 1
                    combat_times.append(e["ts_rel"])
                opened = True
            elif "remove" in e["kind"]:
                if not opened and e["ts_rel"] < 27000:  # removebuff orphelin = pré-pot
                    prepot = True
                opened = False
    n_pots = (1 if prepot else 0) + combat_pots  # 1 seule potion/combat attendue (A13) ; 2pot = prepot+re-pot
    regime = ("2pot" if (prepot and combat_pots) else
              ("prepot-only" if prepot else
               ("combat-only" if combat_pots else "none")))

    # lust RÉEL de son raid (buff sur le joueur) — sépare raid-driven vs player-driven
    lust = None
    if LUST:
        q = ",".join("?" * len(LUST))
        lust = c.execute(f"SELECT MIN(ts_rel) t FROM jp_aura WHERE report=? AND fid=? "
                         f"AND ability_id IN ({q}) AND kind LIKE 'buff:apply%'",
                         (report, fid, *LUST)).fetchone()["t"]

    # CD snapshot (Dark Soul / équiv.) — vide si la spé ne snapshot pas
    scs = snapcd_starts(report, fid, SNAP_CD)
    sc_pull = bool(scs) and scs[0] < 8000
    sc_expected = max(1, int(dur / 120) + 1) if SNAP_CD else 0  # CD ~2 min, +1 pour le pull
    # cohorte CD-snapshot count médian (par player du parse — tp_aura keyé par player)
    coh_scn = []
    if SNAP_CD:
        for r in coh:
            pl = c.execute("SELECT player FROM tp_kill WHERE report=? AND fid=?",
                           (r["report"], r["fid"])).fetchone()
            coh_scn.append(len(snapcd_starts(r["report"], r["fid"], SNAP_CD, "tp_aura",
                                             pl["player"] if pl else None)))

    burst_kind, burst_note = ctx.burst_of(boss)   # topologie burst depuis le registre RAID
    out[kk] = {
        "boss": boss, "diff": diff, "spec": spec, "dur": round(dur, 1),
        "burst_kind": burst_kind, "burst_note": burst_note,
        "open30_jp": round(jopen), "open30_cohort_med": cohopen,
        "open_ratio": round(jopen / cohopen, 2) if cohopen else None,
        "prepot": prepot, "regime": regime,
        "n_pots": n_pots, "n_combat_pots": combat_pots,
        "combat_pot_times_s": [round(t / 1000, 1) for t in combat_times],
        "raid_lust_s": round(lust / 1000, 1) if lust is not None else None,
        "raid_lust_frac": round(lust / dur_ms, 2) if lust is not None else None,
        "has_snapshot_cd": SNAP_CD is not None,
        "snapcd_id": SNAP_CD,
        "sc_pull": sc_pull, "sc_n": len(scs), "sc_expected": sc_expected,
        "sc_cohort_med_n": round(st.median(coh_scn)) if coh_scn else None,
        "sc_times_s": [round(t / 1000, 1) for t in scs],
        "sc_frac_fight": [round(t / dur_ms, 2) for t in scs],
        "open_seq": open_seq,
    }
    rs = f"{round(jopen/1000)}k|{round(cohopen/1000) if cohopen else '?'}k"
    sc_disp = out[kk]["sc_frac_fight"] if SNAP_CD else "—(spé sans snapshot CD)"
    print(f"{ctx.boss_fr(boss):24s} {diff:3s} {burst_kind:8s} | {rs:13s} | "
          f"{'Y' if prepot else 'N':3s} {'Y' if sc_pull else 'N':6s} "
          f"{len(scs)}({sc_expected})  coh{out[kk]['sc_cohort_med_n']} | {sc_disp}", flush=True)

json.dump(out, open(ctx.dig("opener.json"), "w", encoding="utf-8"), ensure_ascii=False, indent=2)
print(f"\nopener.json écrit · {len(out)} boss", flush=True)
print("\nNOTE: open_ratio<1 = creux d'ouverture réel (fenêtre FIXE 30s, pas clampée-phase).")
print("sc_frac_fight = position du CD snapshot en fraction du combat (execute-boss : viser >0.6 ; "
      "pull-boss : viser ~0). Spé sans snapshot CD → bloc vide (has_snapshot_cd=false).")
