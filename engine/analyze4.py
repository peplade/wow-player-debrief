#!/usr/bin/env python3
"""analyze4.py — MODULE comportemental 3/3 : downtime + SYNTHÈSE. Downtime = fraction du fight
en gaps >2s entre casts (temps mort : mouvement/méca/swap), + bord pull→1er cast si >2s. Joueur
vs cohorte, MÊME formule. Puis imprime la synthèse comportementale (uptime + snapshot + downtime
+ casts) par boss = DONNÉES (pas verdicts). Lecture seule. Met à jour behavior.json.

Généralisation vs jakpit-warlock/analyze4.py :
  - downtime ne contenait DÉJÀ aucun spell-ID (basé sur les timestamps de jp_cast/tp_cast). Seuls
    changements : DB via ctx.be.con, digests via ctx.dig, noms FR via ctx.boss_fr, itération sur
    (boss,diff,spec) joué (foundation.json) plutôt qu'une spé fixe.
  - la synthèse utilise le DoT principal du registre (1er de prcr.dots) pour la colonne uptime, et
    affiche « (no-snap) » pour les spés qui ne snapshot pas (au lieu d'un champ Dark Soul codé).

Usage :
  python3 analyze4.py --player <Nom> --class <slug> [...]
"""
import os
import sys
import json
import statistics as st

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import prcr  # noqa: E402

ctx, a = prcr.context()
c = ctx.be.con


def downtime(table, where, args, dur_ms):
    """fraction du fight en gaps >2s entre casts + bord pull→1er cast si >2s. Aucun ID."""
    ts = [r["ts_rel"] for r in c.execute(f"SELECT ts_rel FROM {table} WHERE {where} ORDER BY ts_rel", args)]
    if len(ts) < 2:
        return None
    dead = sum((ts[i] - ts[i - 1]) for i in range(1, len(ts)) if ts[i] - ts[i - 1] > 2000)
    if ts[0] > 2000:
        dead += ts[0]
    return min(1.0, dead / dur_ms) if dur_ms else None


def best_jp_kill(boss, diff, spec):
    jr = c.execute("SELECT report,fid,dur FROM jp_kill WHERE boss=? AND diff=? AND spec=?",
                   (boss, diff, spec)).fetchall()
    if not jr:
        return None
    return max(jr, key=lambda r: c.execute(
        "SELECT COALESCE(SUM(total),0) t FROM jp_dmg WHERE report=? AND fid=?",
        (r["report"], r["fid"])).fetchone()["t"])


found = json.load(open(ctx.dig("foundation.json"), encoding="utf-8"))
beh = json.load(open(ctx.dig("behavior.json"), encoding="utf-8"))

for kk, v in found.items():
    if kk == "_meta":
        continue
    boss, diff, spec = v["boss"], v["diff"], v["spec"]
    jb = best_jp_kill(boss, diff, spec) if spec else None
    if not jb:
        continue
    jdt = downtime("jp_cast", "report=? AND fid=?", (jb["report"], jb["fid"]), jb["dur"] * 1000)
    coh = c.execute("SELECT report,fid,player,dur FROM tp_kill WHERE boss=? AND diff=? AND spec=?",
                    (boss, diff, spec)).fetchall()
    cdt = [d for r in coh
           for d in [downtime("tp_cast", "report=? AND fid=? AND player=?",
                              (r["report"], r["fid"], r["player"]), r["dur"] * 1000)]
           if d is not None]
    if kk in beh:
        beh[kk]["downtime_jp_pct"] = round(jdt * 100, 1) if jdt is not None else None
        beh[kk]["downtime_cohort_med_pct"] = round(st.median(cdt) * 100, 1) if cdt else None

json.dump(beh, open(ctx.dig("behavior.json"), "w", encoding="utf-8"), ensure_ascii=False, indent=2)

# ─────────────────────────── synthèse (DONNÉES, pas verdicts) ───────────────────────────
print(f"SYNTHÈSE COMPORTEMENTALE ({len([k for k in found if k != '_meta'])} boss) — "
      f"joueur(J) vs cohorte médiane(c). DONNÉES, non-vérifiées Gate3.\n", flush=True)
print(f"{'boss':22s} {'d':2s} {'uptime J/c':>12s} {'snapDS J/c':>12s} {'downt J/c':>12s} {'cpm J/c':>10s}", flush=True)

for kk, v in found.items():
    if kk == "_meta":
        continue
    boss, diff, spec = v["boss"], v["diff"], v["spec"]
    b = beh.get(kk, {})
    fo = found[kk]
    # DoT principal du registre pour cette spé (1er de prcr.dots), sinon "—"
    dot_ids = prcr.dots(ctx.reg, spec) if spec else {}
    main_dot = prcr.dot_names(ctx.reg, spec)[next(iter(dot_ids))] if dot_ids else None
    up = (f"{b.get('jakpit_uptime', {}).get(main_dot, '?')}/"
          f"{b.get('cohort_uptime_med', {}).get(main_dot, '?')}") if main_dot else "—/—"
    sj = b.get("snapshot_capture_jp")
    sn = (f"{sj.get('rate_pct') if isinstance(sj, dict) else '—'}/"
          f"{b.get('snapshot_capture_cohort_med_pct', '—')}") if sj is not None else "no-snap"
    dt = f"{b.get('downtime_jp_pct', '?')}/{b.get('downtime_cohort_med_pct', '?')}"
    cp = f"{fo['jakpit']['cpm']}/{fo.get('cohort_cpm_med', '?')}"
    print(f"{ctx.boss_fr(boss):22s} {diff:2s} {up:>12s} {sn:>12s} {dt:>12s} {cp:>10s}", flush=True)

print("\nbehavior.json complet (uptime+snapshot+downtime+casts). Module comportemental BOUCLÉ.", flush=True)
