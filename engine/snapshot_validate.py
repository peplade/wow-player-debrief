#!/usr/bin/env python3
"""snapshot_validate.py — cross-check méca FIN du levier snapshot (CD pivot), class-agnostic.
Porté de jakpit-warlock/snapshot_validate.py. INVARIANT : valider avant de blâmer.

Pour chaque fenêtre du CD snapshot (reg.snapshot_cd ; ex Dark Soul) où la capture des DoT cœur
snapshotables (reg.dots[*].snapshots==true) ÉCHOUE, on regarde :
  - combien de DoT cœur (re)posés DANS la fenêtre
  - combien de casts TOTAL dans la fenêtre (>0 = boss ciblable → vrai miss ; 0 = inactif/untarget)
  - le temps restant des DoT non-refresh au début de la fenêtre (durées de base via prcr.dot_dur) :
    s'ils avaient bcp de durée, le non-clip est un choix sub-optimal mais explicable ; courts = oubli
→ classe chaque miss : REAL (ciblable, oubli) vs MECH (inactif=untarget probable) vs CHOICE
(DoT long non-clippé). C'est la variable DISCRIMINANTE isolée, pas un agrégat.

CONDITIONNÉ à prcr.has_module(reg, spec, "snapshot_dot") ET snapshot_cd non nul : spé sans
snapshot → digest VIDE marqué (« spé sans snapshot DoT — module N/A »), pas de crash. Spé via
jp_kill.spec (== foundation v["spec"]).

GARDE-FOU : par-coup (gain déterministe par fenêtre), pas de moyenne ; on n'inscrit jamais une
tautologie (une fenêtre inactive n'est pas un raté). Lecture seule.
Usage : python3 snapshot_validate.py --player <Nom> --class <slug> [--raid soo] [--workdir ...]
"""
import os
import sys
import json

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import prcr  # noqa: E402

ctx, a = prcr.context()
c = ctx.be.con  # raid.db du Backend (row_factory=sqlite3.Row)


def snapcd_windows(report, fid, snap_id, dur_ms):
    ev = c.execute("SELECT ts_rel,kind FROM jp_aura WHERE report=? AND fid=? AND ability_id=? "
                   "AND kind LIKE 'buff:%' ORDER BY ts_rel", (report, fid, snap_id)).fetchall()
    wins = []
    o = None
    for r in ev:
        if "apply" in r["kind"] and o is None:
            o = r["ts_rel"]
        elif "remove" in r["kind"] and o is not None:
            wins.append((o, r["ts_rel"]))
            o = None
    if o is not None:
        wins.append((o, min(dur_ms, o + 20000)))
    return wins


def last_apply_before(report, fid, aid, t):
    r = c.execute("SELECT MAX(ts_rel) m FROM jp_aura WHERE report=? AND fid=? AND ability_id=? "
                  "AND (kind LIKE 'debuff:apply%' OR kind LIKE 'debuff:refresh%') AND ts_rel<=?",
                  (report, fid, aid, t)).fetchone()
    return r["m"]


def best_kill(boss, diff, spec):
    """meilleur kill par DPS total (parité avec l'original : max SUM(total))."""
    jr = c.execute("SELECT report,fid,dur FROM jp_kill WHERE boss=? AND diff=? AND spec=?",
                   (boss, diff, spec)).fetchall()
    if not jr:
        return None
    return max(jr, key=lambda r: c.execute(
        "SELECT COALESCE(SUM(total),0) t FROM jp_dmg WHERE report=? AND fid=?",
        (r["report"], r["fid"])).fetchone()["t"])


found = json.load(open(ctx.dig("foundation.json"), encoding="utf-8"))
beh_p = ctx.dig("behavior.json")
beh = json.load(open(beh_p, encoding="utf-8")) if os.path.exists(beh_p) else {}

# --- gate module ---
played_specs = {v.get("spec") for k, v in found.items() if k != "_meta" and v.get("spec")}
snap_specs = [s for s in played_specs
              if s != "?" and prcr.has_module(ctx.reg, s, "snapshot_dot") and prcr.snapshot_cd(ctx.reg, s)]
if not snap_specs:
    audit = {"_meta": {"module": "snapshot_dot", "status": "N/A",
                       "note": f"spé(s) jouée(s) {sorted(played_specs)} sans snapshot DoT — module N/A."}}
    json.dump(audit, open(ctx.dig("snapshot_audit.json"), "w", encoding="utf-8"), ensure_ascii=False, indent=2)
    print(f"snapshot_audit.json écrit · module N/A (spé sans snapshot DoT : {sorted(played_specs)})", flush=True)
    sys.exit(0)

audit = {}
print(f"{'boss':22s} {'win':>3s} {'casts':>5s} {'DoTn':>4s}  classement (DoT manquants : restant début fenêtre)")
for kk, v in found.items():
    if kk == "_meta":
        continue
    spec = v.get("spec")
    if not spec or spec == "?":
        continue
    if not (prcr.has_module(ctx.reg, spec, "snapshot_dot") and prcr.snapshot_cd(ctx.reg, spec)):
        continue
    rate = beh.get(kk, {}).get("snapshot_capture_jp", {}).get("rate_pct")
    if rate is not None and rate >= 100:   # behavior.json présent → seulement les boss avec miss
        continue
    boss, diff = v["boss"], v["diff"]
    SNAP_CD = prcr.snapshot_cd(ctx.reg, spec)
    CORE = prcr.core_dots(ctx.reg, spec)        # {id -> nom} DoT cœur (registre, hors spam-DoT)
    NCORE = len(CORE)
    DOT_DUR = prcr.dot_dur(ctx.reg, spec)       # {id -> dur_ms} (registre) — temps-restant
    jb = best_kill(boss, diff, spec)
    if jb is None:
        continue
    report, fid, dur = jb["report"], jb["fid"], jb["dur"] * 1000
    wins = snapcd_windows(report, fid, SNAP_CD, dur)
    rows = []
    for wi, (s, e) in enumerate(wins):
        ncast = c.execute("SELECT COUNT(*) n FROM jp_cast WHERE report=? AND fid=? AND ts_rel BETWEEN ? AND ?",
                          (report, fid, s, e)).fetchone()["n"]
        got = {}
        missing = []
        for aid, nm in CORE.items():
            n = c.execute("SELECT COUNT(*) n FROM jp_aura WHERE report=? AND fid=? AND ability_id=? "
                          "AND (kind LIKE 'debuff:apply%' OR kind LIKE 'debuff:refresh%') AND ts_rel BETWEEN ? AND ?",
                          (report, fid, aid, s, e)).fetchone()["n"]
            got[aid] = n > 0
            if n == 0:
                la = last_apply_before(report, fid, aid, s)
                dd = DOT_DUR.get(aid)
                rem = (la + dd - s) if (la is not None and dd) else None  # ms restant au début de la fenêtre
                missing.append((nm, round(rem / 1000, 1) if rem is not None else None))
        full = all(got.values())
        if full:
            continue
        # classement (variable discriminante : ciblable ? DoT encore long ?)
        if ncast == 0:
            cls = "MECH(inactif/untarget)"
        elif missing and all(m[1] is not None and m[1] > 12 for m in missing):
            cls = "CHOICE(DoT long non-clippé)"
        else:
            cls = "REAL(ciblable, oubli)"
        rows.append({"win": wi, "casts": ncast, "dotn": sum(got.values()), "core_n": NCORE,
                     "missing": missing, "class": cls})
        print(f"{ctx.boss_fr(boss):22s} {wi:>3d} {ncast:>5d} {sum(got.values()):>3d}/{NCORE}  "
              f"{cls:26s} manquants={missing}", flush=True)
    audit[kk] = {"boss": boss, "diff": diff, "spec": spec, "rate_pct": rate,
                 "n_windows": len(wins), "misses": rows}

json.dump(audit, open(ctx.dig("snapshot_audit.json"), "w", encoding="utf-8"), ensure_ascii=False, indent=2)
real = sum(1 for k, a2 in audit.items() if k != "_meta" for r in a2["misses"] if r["class"].startswith("REAL"))
mech = sum(1 for k, a2 in audit.items() if k != "_meta" for r in a2["misses"] if r["class"].startswith("MECH"))
choice = sum(1 for k, a2 in audit.items() if k != "_meta" for r in a2["misses"] if r["class"].startswith("CHOICE"))
print(f"\nsnapshot_audit.json écrit · misses : REAL={real} CHOICE={choice} MECH={mech} "
      "(seuls REAL+CHOICE = leviers individuels)", flush=True)
