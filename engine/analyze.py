#!/usr/bin/env python3
"""analyze.py — SOCLE (foundation.json), class-agnostique. DPS du joueur principal vs
cohorte top-20, MÊME formule des deux côtés (somme table DamageDone / durée → pets INCLUS,
vérifié), percentile interne à la cohorte, casts/min, durée. Lecture seule sur raid.db.
Phases/snapshot/downtime = modules suivants (analyze2…4, segment).

Généralisation vs jakpit-warlock/analyze.py :
  - Le socle ne contenait DÉJÀ ~aucun spell-ID (DPS = SUM(jp_dmg)/dur). Seuls changements :
    DB ouverte via ctx.be.con (plus de WD/glob codé en dur), digests via ctx.dig, noms FR
    via ctx.boss_fr. La spé est lue par boss dans jp_kill.spec (rempli class-agnostiquement
    par extract) — plus de 'Affliction' nulle part.
  - La cohorte tp_kill est déjà spec-homogène par boss (top20 deep-parse la spé jouée sur CE
    boss) ; le filtre boss/diff suffit, on n'introduit pas de couplage spé en dur.

Garde-fous (Invariant 0) : on n'écrase aucune donnée silencieusement ; toute incohérence
(DPS ≤0 ou > 2× max cohorte) est listée et fait sortir en code≠0.

Usage :
  python3 analyze.py --player <Nom> --class <slug> [--raid soo] [--workdir ...]
"""
import os
import sys
import json
import statistics as st

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import prcr  # noqa: E402

ctx, a = prcr.context()
c = ctx.be.con  # raid.db du Backend (row_factory=sqlite3.Row), read-only sur jp_*/tp_*


def bands(vals):
    if not vals:
        return {}
    s = sorted(vals)
    q = lambda p: s[max(0, min(len(s) - 1, int(round(p / 100 * (len(s) - 1)))))]
    return {"n": len(s), "min": round(min(s)), "p50": round(q(50)), "p75": round(q(75)),
            "p90": round(q(90)), "p99": round(q(99)), "max": round(max(s)), "med_dur": None}


ORDER = {"HM": 0, "NM": 1, "M": -1, "LFR": 2}
bosses = c.execute("SELECT DISTINCT boss,diff FROM jp_kill").fetchall()
out = {}
print(f"{'boss':24s} {'diff':4s} {'spec':4s} {'JP DPS':>9s} {'dur':>5s} | "
      f"{'coh p50':>8s} {'p90':>7s} {'max':>7s} {'cdur':>5s} | pct  casts/min J|coh", flush=True)

for b in sorted(bosses, key=lambda r: (ORDER.get(r["diff"], 9), r["boss"])):
    boss, diff = b["boss"], b["diff"]
    # joueur principal : tous ses kills sur ce boss (DPS = somme jp_dmg / dur, pets inclus)
    jk = []
    for k in c.execute("SELECT report,fid,dur,spec,n_casts FROM jp_kill WHERE boss=? AND diff=?", (boss, diff)):
        dtot = c.execute("SELECT COALESCE(SUM(total),0) t FROM jp_dmg WHERE report=? AND fid=?",
                         (k["report"], k["fid"])).fetchone()["t"]
        jk.append({"dps": dtot / k["dur"] if k["dur"] else 0, "dur": k["dur"], "spec": k["spec"],
                   "cpm": k["n_casts"] / k["dur"] * 60 if k["dur"] else 0,
                   "report": k["report"], "fid": k["fid"]})
    if not jk:
        continue
    jbest = max(jk, key=lambda x: x["dps"])
    # cohorte : tp_kill (20 deep, dps déjà = somme tp_dmg / dur, pets inclus ; spec-homogène par boss)
    coh = c.execute("SELECT dps,dur,n_casts FROM tp_kill WHERE boss=? AND diff=?", (boss, diff)).fetchall()
    cdps = [r["dps"] for r in coh]
    cdur = [r["dur"] for r in coh]
    ccpm = [r["n_casts"] / r["dur"] * 60 for r in coh if r["dur"]]
    bd = bands(cdps)
    bd["med_dur"] = round(st.median(cdur)) if cdur else None
    pct = round(100 * sum(1 for d in cdps if d < jbest["dps"]) / len(cdps)) if cdps else None
    out[f"{boss}|{diff}"] = {
        "boss": boss, "diff": diff, "spec": jbest["spec"], "n_kills": len(jk),
        "jakpit": {"dps_best": round(jbest["dps"]), "dps_all": [round(x["dps"]) for x in jk],
                   "dur": round(jbest["dur"]), "cpm": round(jbest["cpm"], 1)},
        "cohort": bd, "cohort_cpm_med": round(st.median(ccpm), 1) if ccpm else None,
        "pct_in_cohort": pct}
    p50 = bd.get("p50", 0) or 0
    p90 = bd.get("p90", 0) or 0
    mx = bd.get("max", 0) or 0
    print(f"{ctx.boss_fr(boss):24s} {diff:4s} {(jbest['spec'] or '?')[:4]:4s} {round(jbest['dps']):>9,} "
          f"{round(jbest['dur']):>5} | {p50:>8,} {p90:>7,} {mx:>7,} {str(bd.get('med_dur')):>5} | "
          f"{str(pct) + '%':>4} {jbest['cpm']:>4.1f}|{out[f'{boss}|{diff}']['cohort_cpm_med']}", flush=True)

json.dump(out, open(ctx.dig("foundation.json"), "w", encoding="utf-8"), ensure_ascii=False, indent=2)

# garde-fou cohérence (Invariant 0) : DPS du joueur dans une plage plausible vs cohorte
alarms = [k for k, v in out.items()
          if v["jakpit"]["dps_best"] <= 0
          or (v["cohort"].get("max") and v["jakpit"]["dps_best"] > 2 * v["cohort"]["max"])]
n_boss = len(ctx.raid["bosses"])
print(f"\nfoundation.json · {len(out)}/{n_boss} boss · alarmes cohérence: {alarms or 'aucune'}", flush=True)
if alarms:
    print(f"[INVARIANT 0] {len(alarms)} boss avec DPS implausibles — vérifier l'extraction.", flush=True)
    sys.exit(2)
