#!/usr/bin/env python3
"""analyze2.py — MODULE comportemental 1/3 (behavior.json), class-agnostique.
Uptime des DoT entretenus (union d'intervalles par cible, refresh garde l'intervalle
ouvert, cible PRIMAIRE = max → évite la dilution multidot) + fenêtres du buff snapshot/burst
de la spé (pivot snapshot_cd) avec le nb de refreshes de DoT cœur DEDANS (capture snapshot).
Joueur-best vs cohorte-médiane, MÊME formule. Lecture seule.

Généralisation vs jakpit-warlock/analyze2.py :
  - DOTS={980:…} codé en dur            -> prcr.dots(ctx.reg, spec)  (par spé jouée sur CE boss)
  - DARKSOUL=113860 codé en dur          -> snapshot_cd de la spé (spec_of(reg,spec)["snapshot_cd"])
  - le module snapshot est GATÉ par prcr.has_module(reg, spec, "snapshot_dot") : si la spé ne
    snapshot pas (ex Démono/Destru), la section snapshot est écrite VIDE proprement (pas de crash)
    et la ligne est loggée « spé sans snapshot ».
  - filtre source_id (jp) / player (tp) ajouté sur jp_aura : robustesse class-agnostique (un DoT
    « partageable » comme SW:Pain peut être posé par d'autres ; no-op sur warlock — toutes les
    lignes Agony sont déjà du joueur). uptime/capture RECALCULÉS (jamais le champ uptime WCL).

Itère chaque (boss,diff,spec) effectivement joué (depuis foundation.json), pas une spé fixe.

Usage :
  python3 analyze2.py --player <Nom> --class <slug> [--raid soo] [...]
  python3 analyze2.py --player <Nom> --class <slug> ... check   # valide 1 boss en détail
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


def uptime(rows, dur_ms):
    """rows = debuff rows (ts_rel, kind, target_id) d'UNE ability. Uptime CIBLE PRIMAIRE
    = max sur les cibles de (temps actif / durée fight) — évite la dilution union-toutes-cibles
    sur les boss multidot (adds courts) ; sur single-target = uptime boss.
    apply/applystack/refresh ouvre, remove ferme. RECALCULÉ (jamais le champ uptime WCL)."""
    by_t = {}
    for r in rows:
        by_t.setdefault(r["target_id"], []).append((r["ts_rel"], r["kind"]))
    best = 0.0
    for _, evs in by_t.items():
        evs.sort()
        open_ts = None
        tot = 0
        for ts, kind in evs:
            if "apply" in kind or "refresh" in kind:
                if open_ts is None:
                    open_ts = ts
            elif "remove" in kind:
                if open_ts is not None:
                    tot += ts - open_ts
                    open_ts = None
        if open_ts is not None:
            tot += dur_ms - open_ts
        best = max(best, tot / dur_ms if dur_ms else 0)
    return min(1.0, best)


def dot_uptimes_jp(report, fid, dur_ms, dot_ids):
    sid = _sid(report, fid)
    out = {}
    for aid in dot_ids:
        rows = c.execute("SELECT ts_rel,kind,target_id FROM jp_aura WHERE report=? AND fid=? AND source_id=? "
                         "AND ability_id=? AND kind LIKE 'debuff:%'", (report, fid, sid, aid)).fetchall()
        out[aid] = uptime(rows, dur_ms)
    return out


def dot_uptimes_tp(report, fid, player, dur_ms, dot_ids):
    out = {}
    for aid in dot_ids:
        rows = c.execute("SELECT ts_rel,kind,target_id FROM tp_aura WHERE report=? AND fid=? AND player=? "
                         "AND ability_id=? AND kind LIKE 'debuff:%'", (report, fid, player, aid)).fetchall()
        out[aid] = uptime(rows, dur_ms)
    return out


def snap_capture_jp(report, fid, dur_ms, snap_id, core_ids):
    """fenêtres du buff snapshot (apply→remove snap_id) + nb de (re)pose de DoT cœur DEDANS.
    GÉNÉRIQUE (snap_id + core_ids du registre). Intervalle ouvert fermé à +20s (durée CD nominale)."""
    sid = _sid(report, fid)
    ev = c.execute("SELECT ts_rel,kind FROM jp_aura WHERE report=? AND fid=? AND source_id=? "
                   "AND ability_id=? AND kind LIKE 'buff:%' ORDER BY ts_rel",
                   (report, fid, sid, snap_id)).fetchall()
    wins = []
    open_ts = None
    for r in ev:
        if "apply" in r["kind"] and open_ts is None:
            open_ts = r["ts_rel"]
        elif "remove" in r["kind"] and open_ts is not None:
            wins.append((open_ts, r["ts_rel"]))
            open_ts = None
    if open_ts is not None:
        wins.append((open_ts, min(dur_ms, open_ts + 20000)))
    if not core_ids:
        return wins, []
    ph = ",".join("?" * len(core_ids))
    caps = []
    for s, e in wins:
        n = c.execute(
            f"SELECT COUNT(*) n FROM jp_aura WHERE report=? AND fid=? AND source_id=? AND ability_id IN ({ph}) "
            f"AND (kind LIKE 'debuff:apply%' OR kind LIKE 'debuff:refresh%') AND ts_rel BETWEEN ? AND ?",
            (report, fid, sid, *core_ids, s, e)).fetchone()["n"]
        caps.append(n)
    return wins, caps


def best_jp_kill(boss, diff, spec):
    jr = c.execute("SELECT report,fid,dur FROM jp_kill WHERE boss=? AND diff=? AND spec=?",
                   (boss, diff, spec)).fetchall()
    if not jr:
        return None
    return max(jr, key=lambda r: c.execute(
        "SELECT COALESCE(SUM(total),0) t FROM jp_dmg WHERE report=? AND fid=?",
        (r["report"], r["fid"])).fetchone()["t"])


# ─────────────────────────── mode check (1 boss en détail) ───────────────────────────
if CHECK:
    found = json.load(open(ctx.dig("foundation.json"), encoding="utf-8"))
    kk, v = next(iter(found.items()))
    boss, diff, spec = v["boss"], v["diff"], v["spec"]
    dot_ids = prcr.dots(ctx.reg, spec)
    dnames = prcr.dot_names(ctx.reg, spec)
    jb = best_jp_kill(boss, diff, spec)
    up = dot_uptimes_jp(jb["report"], jb["fid"], jb["dur"] * 1000, dot_ids)
    print(f"VALIDATION {ctx.boss_fr(boss)} {diff} {spec} ({jb['dur']:.0f}s) — uptime DoT joueur:")
    for aid, u in up.items():
        print(f"  {dnames.get(aid, aid):22s} {u * 100:5.1f}%")
    snap_id = prcr.snapshot_cd(ctx.reg, spec)
    if prcr.has_module(ctx.reg, spec, "snapshot_dot") and snap_id:
        # TOTAL de refreshes dans la fenêtre = TOUS les DoT snapshottables (≠ gate de
        # pleine-capture d'analyze3 qui, lui, n'exige que les snapshot_core entretenus).
        core = [aid for aid, d in prcr.dots(ctx.reg, spec).items() if d.get("snapshots")]
        wins, caps = snap_capture_jp(jb["report"], jb["fid"], jb["dur"] * 1000, snap_id, core)
        print(f"  Snapshot ({prcr.snap_names(ctx.reg).get(snap_id, snap_id)}) — {len(wins)} fenêtres, "
              f"refreshes DoT snapshottables dedans: {caps}")
    else:
        print("  spé sans snapshot — section snapshot vide")
    sys.exit(0)


# ─────────────────────────── généralisation : chaque (boss,diff,spec) joué ───────────────────────────
found = json.load(open(ctx.dig("foundation.json"), encoding="utf-8"))
out = {}
for kk, v in found.items():
    if kk == "_meta":
        continue
    boss, diff, spec = v["boss"], v["diff"], v["spec"]
    if not spec:
        print(f"{ctx.boss_fr(boss):24s} {diff} — spé inconnue, skip", flush=True)
        continue
    dot_ids = prcr.dots(ctx.reg, spec)
    dnames = prcr.dot_names(ctx.reg, spec)
    if not dot_ids:
        # spé sans DoT entretenu (ex melee pur) : behavior n'a pas de levier uptime, on note.
        out[kk] = {"boss": boss, "diff": diff, "spec": spec, "jakpit_uptime": {},
                   "cohort_uptime_med": {}, "snapshot": "spé sans DoT", "cohort_n": 0}
        print(f"{ctx.boss_fr(boss):24s} {diff} {spec} — spé sans DoT entretenu", flush=True)
        continue

    jb = best_jp_kill(boss, diff, spec)
    if not jb:
        continue
    jup = dot_uptimes_jp(jb["report"], jb["fid"], jb["dur"] * 1000, dot_ids)

    # cohorte : uptime médian par DoT (top-20 deep, spec-matché par boss)
    coh = c.execute("SELECT report,fid,player,dur FROM tp_kill WHERE boss=? AND diff=? AND spec=?",
                    (boss, diff, spec)).fetchall()
    coh_up = {aid: [] for aid in dot_ids}
    for r in coh:
        cu = dot_uptimes_tp(r["report"], r["fid"], r["player"], r["dur"] * 1000, dot_ids)
        for aid in dot_ids:
            coh_up[aid].append(cu[aid])

    rec = {"boss": boss, "diff": diff, "spec": spec,
           "jakpit_uptime": {dnames[a]: round(jup[a] * 100, 1) for a in dot_ids},
           "cohort_uptime_med": {dnames[a]: round(st.median(coh_up[a]) * 100, 1) if coh_up[a] else None
                                 for a in dot_ids},
           "cohort_n": len(coh)}

    # capture snapshot — GATÉ par le module de la spé
    snap_id = prcr.snapshot_cd(ctx.reg, spec)
    if prcr.has_module(ctx.reg, spec, "snapshot_dot") and snap_id:
        # snapshot_refreshes = TOTAL des (re)pose de DoT snapshottables dans la fenêtre (tous
        # les snapshots:true, ici 4 avec Hantise) ; le TAUX de pleine-capture est calculé par
        # analyze3 sur le sous-ensemble snapshot_core (3 DoT entretenus).
        core = [aid for aid, d in prcr.dots(ctx.reg, spec).items() if d.get("snapshots")]
        jwins, jcaps = snap_capture_jp(jb["report"], jb["fid"], jb["dur"] * 1000, snap_id, core)
        rec["snapshot_buff"] = prcr.snap_names(ctx.reg).get(snap_id, snap_id)
        rec["snapshot_windows"] = len(jwins)
        rec["snapshot_refreshes"] = jcaps
    else:
        rec["snapshot"] = "spé sans snapshot"
    out[kk] = rec

    # ligne de log (DoT principal = 1er du registre pour la spé)
    main_dot = dnames[next(iter(dot_ids))]
    jline = rec["jakpit_uptime"].get(main_dot, "?")
    cline = rec["cohort_uptime_med"].get(main_dot, "?")
    snap_str = (f"snap {rec.get('snapshot_windows')}w {rec.get('snapshot_refreshes')}"
                if "snapshot_windows" in rec else "(no-snap)")
    print(f"{ctx.boss_fr(boss):24s} {diff} {spec[:4]} | {main_dot} J{jline}/c{cline} | {snap_str}", flush=True)

json.dump(out, open(ctx.dig("behavior.json"), "w", encoding="utf-8"), ensure_ascii=False, indent=2)
print(f"\nbehavior.json écrit · {len(out)} boss", flush=True)
