#!/usr/bin/env python3
"""segment.py — PHASE-PAR-PHASE (phases.json), class-agnostique. Importe phaselib (moteur graph).
Pour chaque boss, segmente le best kill (par DPS) du joueur principal par phase (bornes WCL si
jp_phase a >1 ligne ; sinon fenêtre unique — phaseTransitions est souvent VIDE en MoP) et calcule
PAR phase :
  - DPS (depuis jp_graph : Σ buckets dégât/temps, overlap fractionnaire ; graph DamageDone, jamais
    empoisonné ×100 contrairement au graph DamageTaken)
  - part par aptitude (top contributeurs)
  - casts des boutons clés de la spé (registre : prcr.keycast)
  - fenêtres du buff snapshot/burst chevauchant la phase (alignement burst↔phase ; registre)
  - uptime DoT cœur clampé à la fenêtre (RECALCULÉ apply/refresh→remove, jamais le champ WCL)
Comparé à la cohorte top-20 : DPS médian par phase_id (tp_graph + tp_phase). Lecture seule.
Écrit digests/phases.json.

Généralisation vs jakpit-warlock/segment.py :
  - KEYCAST / CORE_DOTS / DS codés en dur -> registre, PAR spé jouée sur CE boss :
      keyc  = prcr.keycast(reg, spec)
      core  = prcr.dots(reg, spec)  (uptime sur ses ids ; libellés prcr.dot_names)
      snap  = spec_of(reg,spec)["snapshot_cd"]  (sinon 1er snap_hint, sinon aucune fenêtre burst)
  - tout le MOTEUR (window_damage/graph_series/window_dps/wcl_phases/phase_windows/uptime_in/
    casts_in/buff_overlap_s) vient de phaselib (générique, déjà porté) — plus de duplication.
  - filtre source_id (jp) ajouté via phaselib.uptime_in/buff_overlap_s (robustesse class-agnostique).
  - itère chaque (boss,diff,spec) joué ; cohorte spec-matchée par boss.

Usage :
  python3 segment.py --player <Nom> --class <slug> [--raid soo] [...]
  python3 segment.py --player <Nom> --class <slug> ... check <Boss>   # 1 boss en détail + sanity
"""
import os
import sys
import json
import statistics as st

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import prcr  # noqa: E402
import phaselib as pl  # noqa: E402

# --- arg 'check <Boss>' retiré d'argv avant le parsing prcr ---
CHECK_BOSS = None
_argv = sys.argv[1:]
if "check" in _argv:
    i = _argv.index("check")
    CHECK_BOSS = _argv[i + 1] if i + 1 < len(_argv) else ""
    _argv = _argv[:i] + _argv[i + 2:]

ctx, a = prcr.context(argv=_argv)
c = ctx.be.con


def best_jp_kill(boss, diff, spec):
    """best kill par DPS (cohérent foundation/header)."""
    jr = c.execute("SELECT report,fid,dur FROM jp_kill WHERE boss=? AND diff=? AND spec=?",
                   (boss, diff, spec)).fetchall()
    if not jr:
        return None
    return max(jr, key=lambda r: c.execute(
        "SELECT COALESCE(SUM(total),0) t FROM jp_dmg WHERE report=? AND fid=?",
        (r["report"], r["fid"])).fetchone()["t"] / (r["dur"] or 1))


def cohort_phase_dps(boss, diff, spec):
    """DPS médian cohorte par phase_id (tp_phase + tp_graph). spec-matché par boss.
    Utilise phase_windows (gate >0 ligne tp_phase) — PAS wcl_phases (gate >1) : l'original
    incluait les membres à 1 seule ligne de phase (1 fenêtre [ts_rel,dur]) dans la médiane ;
    les exclure fausse le dps_cohort_med (vérifié sur Malkorok/Thok)."""
    coh = c.execute("SELECT report,fid,player,dur FROM tp_kill WHERE boss=? AND diff=? AND spec=?",
                    (boss, diff, spec)).fetchall()
    by_pid = {}
    for r in coh:
        w, has = pl.phase_windows(c, "tp", r["report"], r["fid"], int(r["dur"] * 1000))
        if not has:
            continue
        fs, series = pl.graph_series(c, r["report"], r["fid"], "tp_graph", player=r["player"])
        if not series:
            continue
        for _, pid, aa, bb in w:
            by_pid.setdefault(pid, []).append(pl.window_dps(fs, series, aa, bb))
    return {pid: pl.cohort_median(v) for pid, v in by_pid.items() if v}


def snap_pivot(spec):
    """id du buff burst/snapshot à pister par phase : snapshot_cd si présent, sinon 1er snap_hint."""
    cd = prcr.snapshot_cd(ctx.reg, spec)
    if cd:
        return cd
    sh = prcr.spec_of(ctx.reg, spec).get("snap_hint", {})
    return int(next(iter(sh))) if sh else None


def cast_label_map(spec):
    """{ability_id -> libellé court} des boutons SUIVIS par phase. Reconstitue le KEYCAST riche
    de l'original SANS hardcoder : keycast (rotation) ∪ casts de DoT (les DoT sont aussi des
    boutons) ∪ pivot snapshot/CD ∪ défensifs. Tout vient du registre."""
    m = dict(prcr.keycast(ctx.reg, spec))                       # boutons de rotation
    for aid, d in prcr.dots(ctx.reg, spec).items():             # poser un DoT = un cast suivi
        m.setdefault(aid, d["name"])
    sd = prcr.spec_of(ctx.reg, spec)
    for sid_, n in sd.get("snap_hint", {}).items():             # CD burst/snapshot (Dark Soul…)
        m.setdefault(int(sid_), n)
    cd = prcr.snapshot_cd(ctx.reg, spec)
    if cd:
        m.setdefault(cd, prcr.snap_names(ctx.reg).get(cd, cd))
    for did, n in prcr.defensives(ctx.reg).items():             # défensifs (cast = temps hors DPS)
        m.setdefault(did, n)
    return m


def process(boss, diff, spec, verbose=False):
    jb = best_jp_kill(boss, diff, spec)
    if not jb:
        return None
    report, fid, dur = jb["report"], jb["fid"], jb["dur"]
    dur_ms = int(dur * 1000)
    sid = pl.main_sid(c, report, fid)
    wins, has_phases = pl.phase_windows(c, "jp", report, fid, dur_ms)
    fs, series = pl.graph_series(c, report, fid, "jp_graph")
    coh_pid = cohort_phase_dps(boss, diff, spec) if has_phases else {}

    keyc_map = cast_label_map(spec)               # boutons suivis (rotation+DoT+CD+défensifs)
    up_dots = prcr.core_dots(ctx.reg, spec)        # uptime sur les DoT cœur entretenus (3 ; exclut Hantise)
    if not up_dots:                                # spé sans snapshot_core → tous les DoT entretenus
        up_dots = prcr.dot_names(ctx.reg, spec)
    snap_id = snap_pivot(spec)
    snap_label = prcr.snap_names(ctx.reg).get(snap_id, snap_id) if snap_id else None

    segs = []
    for idx, pid, aa, bb in wins:
        seg_dur = (bb - aa) / 1000
        tot, per = pl.window_damage(fs, series, aa, bb) if series else (0, {})
        top = sorted(per.items(), key=lambda kv: -kv[1])[:5]
        kc = pl.casts_in(c, report, fid, aa, bb, prefix="jp")
        keyc = {keyc_map[k]: v for k, v in kc.items() if k in keyc_map}
        if snap_id:
            snap_ov_s, snap_n = pl.buff_overlap_s(c, report, fid, sid, snap_id, aa, bb, dur_ms, prefix="jp")
        else:
            snap_ov_s, snap_n = 0.0, 0
        ups = {name: round(pl.uptime_in(c, report, fid, sid, aid, aa, bb, prefix="jp") * 100, 1)
               for aid, name in up_dots.items()}
        segs.append({"idx": idx, "phase_id": pid, "start_s": round(aa / 1000, 1), "end_s": round(bb / 1000, 1),
                     "dur_s": round(seg_dur, 1), "dps": round(tot / seg_dur) if seg_dur else 0,
                     "dps_cohort_med": coh_pid.get(pid), "top": [(n, round(d)) for n, d in top],
                     "key_casts": keyc, "snap_windows": snap_n, "snap_overlap_s": round(snap_ov_s, 1),
                     "snap_buff": snap_label, "uptime": ups})

    # agrégat par phase_id (narratif)
    by_pid = {}
    for s in segs:
        p = by_pid.setdefault(s["phase_id"], {"dur_s": 0, "dmg": 0, "snap_windows": 0})
        p["dur_s"] += s["dur_s"]
        p["dmg"] += s["dps"] * s["dur_s"]
        p["snap_windows"] += s["snap_windows"]
    pid_agg = {pid: {"dur_s": round(v["dur_s"], 1), "dps": round(v["dmg"] / v["dur_s"]) if v["dur_s"] else 0,
                     "dps_cohort_med": coh_pid.get(pid), "snap_windows": v["snap_windows"]}
               for pid, v in by_pid.items()}

    if verbose:
        print(f"\n=== {ctx.boss_fr(boss)} {diff} {spec} ({dur:.0f}s, "
              f"{'phases WCL' if has_phases else 'mono-phase (phaseTransitions vide)'}) "
              f"report={report} fid={fid} ===", flush=True)
        for s in segs:
            cm = f" vs coh {s['dps_cohort_med']:,}" if s["dps_cohort_med"] else ""
            snstr = f"  {snap_label}×{s['snap_windows']}" if snap_id else ""
            print(f"  P{s['phase_id']} idx{s['idx']} [{s['start_s']:6.1f}-{s['end_s']:6.1f}] {s['dur_s']:5.1f}s  "
                  f"DPS {s['dps']:>8,}{cm}{snstr}  casts={s['key_casts']}", flush=True)
            print(f"        top: {', '.join(f'{n} {d:,}' for n, d in s['top'])}  | up {s['uptime']}", flush=True)

    return {"boss": boss, "diff": diff, "spec": spec, "report": report, "fid": fid, "dur_s": round(dur, 1),
            "has_phases": has_phases, "segments": segs, "by_phase_id": pid_agg}


# ─────────────────────────── mode check <Boss> ───────────────────────────
if CHECK_BOSS is not None:
    row = c.execute("SELECT DISTINCT boss,diff,spec FROM jp_kill WHERE boss LIKE ?",
                    (f"%{CHECK_BOSS}%",)).fetchone()
    if not row:
        print("boss introuvable", flush=True)
        sys.exit(1)
    r = process(row["boss"], row["diff"], row["spec"], verbose=True)
    # sanity : somme graph fenêtré vs jp_dmg total (doit être ~1.0)
    tot_graph = sum(s["dps"] * s["dur_s"] for s in r["segments"])
    dtot = c.execute("SELECT SUM(total) t FROM jp_dmg WHERE report=? AND fid=?",
                     (r["report"], r["fid"])).fetchone()["t"]
    ratio = tot_graph / dtot if dtot else 0
    print(f"\n  COHÉRENCE: somme graph fenêtré={tot_graph:,.0f}  vs jp_dmg total={dtot:,}  "
          f"ratio={ratio:.3f} (attendu ~1.0)", flush=True)
    if not (0.9 <= ratio <= 1.1):
        print("  [INVARIANT 0] ratio hors [0.9,1.1] — dérivation graph suspecte.", flush=True)
        sys.exit(2)
    sys.exit(0)


# ─────────────────────────── généralisation ───────────────────────────
found = json.load(open(ctx.dig("foundation.json"), encoding="utf-8"))
out = {}
print(f"{'boss':24s} {'d':3s} {'ph':3s} {'nseg':4s}  DPS par phase_id (J|coh)", flush=True)
for kk, v in found.items():
    if kk == "_meta":
        continue
    boss, diff, spec = v["boss"], v["diff"], v["spec"]
    if not spec:
        continue
    r = process(boss, diff, spec)
    if not r:
        continue
    out[kk] = r
    pstr = " ".join(
        f"P{pid}:{aa['dps'] // 1000}k" + (f"/{aa['dps_cohort_med'] // 1000}k" if aa['dps_cohort_med'] else "")
        for pid, aa in sorted(r["by_phase_id"].items()))
    print(f"{ctx.boss_fr(boss):24s} {diff:3s} {'Y' if r['has_phases'] else 'n':3s} {len(r['segments']):4d}  {pstr}",
          flush=True)

json.dump(out, open(ctx.dig("phases.json"), "w", encoding="utf-8"), ensure_ascii=False, indent=2)
print(f"\nphases.json écrit · {len(out)} boss · {sum(len(r['segments']) for r in out.values())} segments",
      flush=True)
