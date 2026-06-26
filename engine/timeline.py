#!/usr/bin/env python3
"""timeline.py — TIMELINE par boss (data-tl JSON pour les cartes par-boss), class-agnostic.
Porté de jakpit-warlock/timeline.py.

Par boss best-kill du joueur principal : courbe DPS (échantillonnée) + overlay médiane cohorte
(par FRACTION de combat, robuste aux durées différentes) + boîtes de phases (jp_phase, DPS/phase
depuis phases.json) + marqueurs d'événements (⚡ CD snapshot, 🔥 Lust, 💊 potion). Le burst_kind
méta vient du REGISTRE RAID (ctx.burst) — PLUS de table BURST hardcodée. Lust/potion/snapshot-CD
viennent du REGISTRE (prcr). La spé jouée vient de jp_kill.spec (== foundation v["spec"]).

Réutilise le moteur jp_graph vérifié (data=taux DPS, Total exclu).
Écrit digests/timeline.json. Lecture seule.
Usage : python3 timeline.py --player <Nom> --class <slug> [--raid soo] [--workdir ...]
"""
import os
import sys
import json
import statistics as st

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import prcr  # noqa: E402

ctx, a = prcr.context()
c = ctx.be.con  # raid.db du Backend (row_factory=sqlite3.Row)

LUST = tuple(prcr.lust_ids(ctx.reg))          # effets Lust/Héro (registre)
POTS = tuple(prcr.potion_ids(ctx.reg))        # potions in-combat (registre)
NPTS = 56                                      # points d'échantillonnage de la courbe


def series_of(report, fid, gtable, player=None):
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


def dps_at(fs, series, t_ms, half_ms):
    """DPS instantané autour de t (fenêtre ±half) = dégât/durée."""
    a_ms, b_ms = t_ms - half_ms, t_ms + half_ms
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


def curve(fs, series, dur_ms, npts):
    """[(t_s, dps)] échantillonné npts sur [0,dur]."""
    half = dur_ms / npts
    return [(round(i * dur_ms / (npts - 1) / 1000, 1),
             round(dps_at(fs, series, i * dur_ms / (npts - 1), half)))
            for i in range(npts)]


def cohort_overlay(boss, diff, spec, npts):
    """médiane cohorte par FRACTION de combat (0..1), robuste aux durées. spec du joueur."""
    coh = c.execute("SELECT report,fid,dur FROM tp_kill WHERE boss=? AND diff=? AND spec=?",
                    (boss, diff, spec)).fetchall()
    frac_curves = []
    for r in coh:
        pl = c.execute("SELECT player FROM tp_kill WHERE report=? AND fid=?",
                       (r["report"], r["fid"])).fetchone()
        fs, series = series_of(r["report"], r["fid"], "tp_graph", player=pl["player"] if pl else None)
        if not series:
            continue
        dm = r["dur"] * 1000
        half = dm / npts
        frac_curves.append([dps_at(fs, series, f / (npts - 1) * dm, half) for f in range(npts)])
    if not frac_curves:
        return None
    return [round(st.median(col)) for col in zip(*frac_curves)]


def best_kill(boss, diff, spec):
    jr = c.execute("SELECT report,fid,dur FROM jp_kill WHERE boss=? AND diff=? AND spec=?",
                   (boss, diff, spec)).fetchall()
    if not jr:
        return None
    return max(jr, key=lambda r: c.execute(
        "SELECT COALESCE(SUM(total),0) t FROM jp_dmg WHERE report=? AND fid=?",
        (r["report"], r["fid"])).fetchone()["t"] / (r["dur"] or 1))


found = json.load(open(ctx.dig("foundation.json"), encoding="utf-8"))
phases = json.load(open(ctx.dig("phases.json"), encoding="utf-8"))
opener = json.load(open(ctx.dig("opener.json"), encoding="utf-8"))
out = {}
for kk, v in found.items():
    if kk == "_meta":
        continue
    spec = v.get("spec")
    if not spec or spec == "?":
        continue
    boss, diff = v["boss"], v["diff"]
    SNAP_CD = prcr.snapshot_cd(ctx.reg, spec)       # id pivot snapshot (None → pas de marqueur)
    snap_lbl = prcr.spec_of(ctx.reg, spec).get("snap_hint", {}).get(str(SNAP_CD), "CD snapshot") if SNAP_CD else None
    jb = best_kill(boss, diff, spec)
    if jb is None:
        continue
    report, fid, dur = jb["report"], jb["fid"], jb["dur"]
    dur_ms = dur * 1000
    fs, series = series_of(report, fid, "jp_graph")
    tl = curve(fs, series, dur_ms, NPTS) if series else []
    ov = cohort_overlay(boss, diff, spec, NPTS)
    overlay = [(tl[i][0], ov[i]) for i in range(len(tl))] if ov and tl else []
    # phases (boîtes) depuis phases.json
    pj = phases.get(kk, {})
    pboxes = [{"a": s["start_s"], "b": s["end_s"], "name": f"P{s['phase_id']}",
               "dps": s["dps"], "dps_coh": s.get("dps_cohort_med")}
              for s in pj.get("segments", [])] if pj.get("has_phases") else []
    # événements (vlines)
    events = []
    if SNAP_CD:
        for r in c.execute("SELECT ts_rel FROM jp_aura WHERE report=? AND fid=? AND ability_id=? "
                           "AND kind LIKE 'buff:apply%' ORDER BY ts_rel", (report, fid, SNAP_CD)):
            events.append({"t": round(r["ts_rel"] / 1000, 1), "k": "burst", "lbl": snap_lbl})
    # CD de BURST de la spé (registre snap_hint) → vlines « CD » sur la courbe. On exclut les
    # boutons SUB-rotationnels trop fréquents (Focus Fire dump-Frénésie) pour ne pas saturer le
    # graphe ; on garde les vrais cooldowns (Bestial Wrath, Stampede, Rapid Fire, AMoC…). Marqués
    # depuis jp_cast (ts_rel réel). Class-agnostic : ids + libellés viennent du registre.
    spd = prcr.spec_of(ctx.reg, spec)
    snap_hint = spd.get("snap_hint", {}) or {}
    keycast = spd.get("keycast", {}) or {}
    FREQUENT = {"82692"}  # Focus Fire : aligné sur Bestial Wrath, redondant en vline
    for sid, slbl in snap_hint.items():
        if sid in FREQUENT or (SNAP_CD and str(sid) == str(SNAP_CD)):
            continue
        lbl = keycast.get(sid) or slbl
        for r in c.execute("SELECT ts_rel FROM jp_cast WHERE report=? AND fid=? AND ability_id=? ORDER BY ts_rel",
                           (report, fid, int(sid))):
            events.append({"t": round(r["ts_rel"] / 1000, 1), "k": "burst", "lbl": lbl})
    if LUST:
        q = ",".join("?" * len(LUST))
        lr = c.execute(f"SELECT MIN(ts_rel) t FROM jp_aura WHERE report=? AND fid=? "
                       f"AND ability_id IN ({q}) AND kind LIKE 'buff:apply%'",
                       (report, fid, *LUST)).fetchone()["t"]
        if lr is not None:
            events.append({"t": round(lr / 1000, 1), "k": "lust", "lbl": "Bloodlust"})
    for pot in POTS:
        for r in c.execute("SELECT ts_rel FROM jp_cast WHERE report=? AND fid=? AND ability_id=? ORDER BY ts_rel",
                           (report, fid, pot)):
            events.append({"t": round(r["ts_rel"] / 1000, 1), "k": "pot", "lbl": "Potion"})
    op = opener.get(kk, {})
    out[kk] = {"boss": boss, "diff": diff, "spec": spec, "dur": round(dur, 1),
               "tl": tl, "overlay": overlay, "phases": pboxes, "events": events,
               "burst_kind": op.get("burst_kind"), "raid_lust_frac": op.get("raid_lust_frac")}
    print(f"{ctx.boss_fr(boss):24s} {diff:3s} | {len(tl)}pts curve, overlay={'Y' if overlay else 'n'}, "
          f"{len(pboxes)} phase-box, {len(events)} events", flush=True)

json.dump(out, open(ctx.dig("timeline.json"), "w", encoding="utf-8"), ensure_ascii=False, indent=2)
print(f"\ntimeline.json écrit · {len(out)} boss", flush=True)
