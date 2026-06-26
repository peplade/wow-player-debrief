#!/usr/bin/env python3
"""analyze3.py — MODULE comportemental 2/3 : taux de CAPTURE snapshot (levier des spés qui
snapshot leurs DoT). Par fenêtre du buff snapshot (pivot snapshot_cd), les DoT cœur snapshotables
sont-ils (re)posés DANS la fenêtre (= snapshot capturé) ? Taux = fenêtres pleine-capture / total.
Joueur vs cohorte, même formule. Lecture seule. Met à jour behavior.json (ajoute la capture).

Généralisation vs jakpit-warlock/analyze3.py :
  - CORE=[980,30108,146739] / DS=113860 codés en dur -> registre, PAR spé jouée sur CE boss :
      DS  = spec_of(reg,spec)["snapshot_cd"]
      CORE= [aid for aid,d in prcr.dots(reg,spec).items() if d["snapshots"]]
  - MODULE GATÉ : prcr.has_module(reg, spec, "snapshot_dot"). Spé sans snapshot → section écrite
    proprement (snapshot_capture_jp=None + note « spé sans snapshot ») sans crash ni faux 0 %.
  - filtre source_id (jp) / player (tp) ajouté (robustesse class-agnostique). Capture RECALCULÉE.

Itère chaque (boss,diff,spec) joué (depuis foundation.json/behavior.json).

Usage :
  python3 analyze3.py --player <Nom> --class <slug> [...]
  python3 analyze3.py --player <Nom> --class <slug> ... check   # valide quelques boss
"""
import os
import sys
import json
import statistics as st

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import prcr  # noqa: E402

CHECK = "check" in sys.argv[1:]
ARGV = [x for x in sys.argv[1:] if x != "check"]
ctx, a = prcr.context(argv=ARGV)
c = ctx.be.con


def _sid(report, fid):
    r = c.execute("SELECT json FROM jp_combatant WHERE report=? AND fid=?", (report, fid)).fetchone()
    return json.loads(r["json"]).get("sourceID") if r else None


def windows(table, where, args, snap_id, dur_ms):
    """fenêtres du buff snapshot (apply→remove snap_id). Intervalle ouvert fermé à +20s."""
    ev = c.execute(f"SELECT ts_rel,kind FROM {table} WHERE {where} AND ability_id={snap_id} "
                   f"AND kind LIKE 'buff:%' ORDER BY ts_rel", args).fetchall()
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


def capture(table, where, args, wins, core_ids):
    """par fenêtre : chaque DoT cœur snapshotable (re)posé dedans ? → (n_full, n_total, détail)."""
    full = 0
    detail = []
    for s, e in wins:
        got = {}
        for aid in core_ids:
            n = c.execute(
                f"SELECT COUNT(*) n FROM {table} WHERE {where} AND ability_id={aid} "
                f"AND (kind LIKE 'debuff:apply%' OR kind LIKE 'debuff:refresh%') AND ts_rel BETWEEN ? AND ?",
                (*args, s, e)).fetchone()["n"]
            got[aid] = n > 0
        if core_ids and all(got.values()):
            full += 1
        detail.append(sum(got.values()))
    return full, len(wins), detail


def jp(report, fid, dur_ms, snap_id, core_ids):
    sid = _sid(report, fid)
    where = "report=? AND fid=? AND source_id=?"
    args = (report, fid, sid)
    w = windows("jp_aura", where, args, snap_id, dur_ms)
    return capture("jp_aura", where, args, w, core_ids)


def tp(report, fid, player, dur_ms, snap_id, core_ids):
    where = "report=? AND fid=? AND player=?"
    args = (report, fid, player)
    w = windows("tp_aura", where, args, snap_id, dur_ms)
    return capture("tp_aura", where, args, w, core_ids)


def best_jp_kill(boss, diff, spec):
    jr = c.execute("SELECT report,fid,dur FROM jp_kill WHERE boss=? AND diff=? AND spec=?",
                   (boss, diff, spec)).fetchall()
    if not jr:
        return None
    return max(jr, key=lambda r: c.execute(
        "SELECT COALESCE(SUM(total),0) t FROM jp_dmg WHERE report=? AND fid=?",
        (r["report"], r["fid"])).fetchone()["t"])


# ─────────────────────────── mode check ───────────────────────────
if CHECK:
    found = json.load(open(ctx.dig("foundation.json"), encoding="utf-8"))
    seen = 0
    for kk, v in found.items():
        if kk == "_meta" or seen >= 3:
            continue
        boss, diff, spec = v["boss"], v["diff"], v["spec"]
        snap_id = prcr.snapshot_cd(ctx.reg, spec) if spec else None
        if not (spec and prcr.has_module(ctx.reg, spec, "snapshot_dot") and snap_id):
            print(f"{ctx.boss_fr(boss):20s} {spec}: spé sans snapshot")
            continue
        core = list(prcr.core_dots(ctx.reg, spec))  # GATE pleine-capture (exclut p.ex. Hantise)
        k = best_jp_kill(boss, diff, spec)
        if not k:
            continue
        f, n, d = jp(k["report"], k["fid"], k["dur"] * 1000, snap_id, core)
        print(f"{ctx.boss_fr(boss):20s} {spec}: {f}/{n} fenêtres pleine-capture "
              f"({len(core)}/{len(core)} DoT) · détail par fenêtre: {d}")
        seen += 1
    sys.exit(0)


# ─────────────────────────── généralisation ───────────────────────────
found = json.load(open(ctx.dig("foundation.json"), encoding="utf-8"))
beh = json.load(open(ctx.dig("behavior.json"), encoding="utf-8"))
print(f"{'boss':24s} {'diff':4s} | capture joueur | cohorte médiane", flush=True)

for kk, v in found.items():
    if kk == "_meta":
        continue
    boss, diff, spec = v["boss"], v["diff"], v["spec"]
    if kk not in beh:
        beh[kk] = {"boss": boss, "diff": diff, "spec": spec}
    snap_id = prcr.snapshot_cd(ctx.reg, spec) if spec else None
    if not (spec and prcr.has_module(ctx.reg, spec, "snapshot_dot") and snap_id):
        # spé sans snapshot : section écrite proprement (pas de faux 0 %).
        beh[kk]["snapshot_capture_jp"] = None
        beh[kk]["snapshot_capture_cohort_med_pct"] = None
        beh[kk]["snapshot_note"] = "spé sans snapshot"
        print(f"{ctx.boss_fr(boss):24s} {diff:4s} | spé sans snapshot ({spec})", flush=True)
        continue

    core = list(prcr.core_dots(ctx.reg, spec))  # GATE pleine-capture (3 DoT cœur, exclut Hantise)
    jb = best_jp_kill(boss, diff, spec)
    if not jb:
        continue
    jf, jn, jd = jp(jb["report"], jb["fid"], jb["dur"] * 1000, snap_id, core)
    coh = c.execute("SELECT report,fid,player,dur FROM tp_kill WHERE boss=? AND diff=? AND spec=?",
                    (boss, diff, spec)).fetchall()
    rates = []
    for r in coh:
        cf, cn, _ = tp(r["report"], r["fid"], r["player"], r["dur"] * 1000, snap_id, core)
        if cn:
            rates.append(cf / cn)
    jrate = jf / jn if jn else None
    cmed = round(st.median(rates) * 100, 1) if rates else None
    beh[kk]["snapshot_capture_jp"] = {"full": jf, "windows": jn,
                                      "rate_pct": round(jrate * 100, 1) if jrate is not None else None,
                                      "per_window": jd}
    beh[kk]["snapshot_capture_cohort_med_pct"] = cmed
    print(f"{ctx.boss_fr(boss):24s} {diff:4s} | {jf}/{jn} = "
          f"{(round(jrate * 100) if jrate is not None else '—')}% | {cmed}% (n={len(rates)})", flush=True)

json.dump(beh, open(ctx.dig("behavior.json"), "w", encoding="utf-8"), ensure_ascii=False, indent=2)
print("\nbehavior.json mis à jour (capture snapshot ajoutée)", flush=True)
