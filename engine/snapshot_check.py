#!/usr/bin/env python3
"""snapshot_check.py — cross-check méca des fenêtres du CD snapshot à capture incomplète,
class-agnostic. Porté de jakpit-warlock/snapshot_check.py.

INVARIANT : ne pas blâmer un raté de snapshot qui est en réalité une fenêtre boss-indisponible.
Par fenêtre du CD snapshot (reg.snapshot_cd ; ex Dark Soul) : combien des DoT cœur snapshotables
(reg.dots[*].snapshots==true) (re)posés dedans + le BOSS prenait-il des dégâts dans la fenêtre
(= ciblable) ? Si capture<N ET boss-actif → vrai levier ; si boss-inactif → fenêtre gâchée par la
méca/timing (CD lancé hors cible), classée à part.

CONDITIONNÉ à prcr.has_module(reg, spec, "snapshot_dot") ET à un snapshot_cd non nul : si la spé
ne snapshot pas, on écrit un digest VIDE marqué proprement (« spé sans snapshot DoT — module N/A »),
PAS de crash. La spé jouée vient de jp_kill.spec (== foundation v["spec"]).

GARDE-FOU : snapshot = play PAR-COUP (gain déterministe par fenêtre), pas une moyenne ; on rapporte
chaque fenêtre individuellement et on isole la variable discriminante (boss actif ? execute ?),
jamais un % lissé qui mélangerait fenêtres blâmables et non-blâmables.

Écrit digests/snapshot_detail.json. Lecture seule.
Usage : python3 snapshot_check.py --player <Nom> --class <slug> [--raid soo] [--workdir ...]
"""
import os
import sys
import json

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import prcr  # noqa: E402

ctx, a = prcr.context()
c = ctx.be.con  # raid.db du Backend (row_factory=sqlite3.Row)


def series_of(report, fid):
    g = c.execute("SELECT payload FROM jp_graph WHERE report=? AND fid=?", (report, fid)).fetchone()
    if not g:
        return 0, []
    p = json.loads(g["payload"])
    fs = p.get("startTime", 0)
    out = []
    for s in p.get("series", []):
        if not s.get("data") or s.get("name") == "Total" or s.get("type") == "Total":
            continue
        out.append({"ps": s.get("pointStart", fs), "iv": s.get("pointInterval") or 1, "data": s["data"]})
    return fs, out


def dmg_in(fs, series, a_ms, b_ms):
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
    return acc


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


def best_kill(boss, diff, spec):
    jr = c.execute("SELECT report,fid,dur FROM jp_kill WHERE boss=? AND diff=? AND spec=?",
                   (boss, diff, spec)).fetchall()
    if not jr:
        return None
    return max(jr, key=lambda r: c.execute(
        "SELECT COALESCE(SUM(total),0) t FROM jp_dmg WHERE report=? AND fid=?",
        (r["report"], r["fid"])).fetchone()["t"] / (r["dur"] or 1))


found = json.load(open(ctx.dig("foundation.json"), encoding="utf-8"))
beh_p = ctx.dig("behavior.json")
beh = json.load(open(beh_p, encoding="utf-8")) if os.path.exists(beh_p) else {}

# --- gate module : au moins une spé jouée doit snapshot (has_module + snapshot_cd) ---
played_specs = {v.get("spec") for k, v in found.items() if k != "_meta" and v.get("spec")}
snap_specs = [s for s in played_specs
              if s != "?" and prcr.has_module(ctx.reg, s, "snapshot_dot") and prcr.snapshot_cd(ctx.reg, s)]
if not snap_specs:
    out = {"_meta": {"module": "snapshot_dot", "status": "N/A",
                     "note": f"spé(s) jouée(s) {sorted(played_specs)} sans snapshot DoT — module N/A "
                             "(aucune spé n'a section_modules:snapshot_dot + snapshot_cd)."}}
    json.dump(out, open(ctx.dig("snapshot_detail.json"), "w", encoding="utf-8"), ensure_ascii=False, indent=2)
    print(f"snapshot_detail.json écrit · module N/A (spé sans snapshot DoT : {sorted(played_specs)})", flush=True)
    sys.exit(0)

out = {}
print(f"{'boss':22s} {'d':3s} | fenêtres CD snapshot : (DoT capt /N, boss-actif?, phase, dmg fenêtre)")
for kk, v in found.items():
    if kk == "_meta":
        continue
    spec = v.get("spec")
    if not spec or spec == "?":
        continue
    # spé sans snapshot → ignorée pour ce module (autres spés du même joueur restent traitées)
    if not (prcr.has_module(ctx.reg, spec, "snapshot_dot") and prcr.snapshot_cd(ctx.reg, spec)):
        continue
    snap = beh.get(kk, {}).get("snapshot_capture_jp", {})
    # ne détailler que <100% (les fenêtres à 100% n'ont aucun levier) ; behavior.json absent => détailler tout
    if snap.get("rate_pct") == 100:
        continue
    boss, diff = v["boss"], v["diff"]
    SNAP_CD = prcr.snapshot_cd(ctx.reg, spec)
    CORE = prcr.core_dots(ctx.reg, spec)       # {id -> nom} DoT cœur à capturer (registre, hors spam-DoT)
    NCORE = len(CORE)
    jb = best_kill(boss, diff, spec)
    if jb is None:
        continue
    report, fid, dur = jb["report"], jb["fid"], jb["dur"]
    dur_ms = dur * 1000
    fs, series = series_of(report, fid)
    wins = snapcd_windows(report, fid, SNAP_CD, dur_ms)
    # phases pour situer
    ph = c.execute("SELECT phase_id,ts_rel FROM jp_phase WHERE report=? AND fid=? ORDER BY ts_rel",
                   (report, fid)).fetchall()

    def phase_at(t):
        p = "?"
        for r in ph:
            if r["ts_rel"] <= t:
                p = r["phase_id"]
        return p

    dps_best = v["jakpit"]["dps_best"]  # clé digest 'jakpit' = joueur principal (contrat foundation)
    detail = []
    real_miss = 0
    downtime_miss = 0
    for s, e in wins:
        got = sum(1 for aid in CORE if c.execute(
            "SELECT COUNT(*) n FROM jp_aura WHERE report=? AND fid=? AND ability_id=? "
            "AND (kind LIKE 'debuff:apply%' OR kind LIKE 'debuff:refresh%') AND ts_rel BETWEEN ? AND ?",
            (report, fid, aid, s, e)).fetchone()["n"] > 0)
        wd = dmg_in(fs, series, s, e)
        dps_win = wd / ((e - s) / 1000) if e > s else 0
        active = dps_win > 0.25 * dps_best          # >25% du DPS de réf = boss pris à partie
        is_exec = s > dur_ms - 20000                # 20 derniers s = execute : refresh DoT inutile, NE PAS blâmer
        miss = got < NCORE
        if miss and active and not is_exec:
            real_miss += 1
        elif miss and is_exec:
            downtime_miss += 1                      # 'execute' rangé avec downtime = non-blâmable
        elif miss and not active:
            downtime_miss += 1
        detail.append({"start_s": round(s / 1000, 1), "capture": got, "core_n": NCORE,
                       "active": active, "execute": is_exec, "phase": phase_at(s), "win_dps": round(dps_win)})
    out[kk] = {"boss": boss, "diff": diff, "spec": spec,
               "rate_pct": snap.get("rate_pct"), "windows": len(wins),
               "real_miss": real_miss, "downtime_miss": downtime_miss, "detail": detail}
    ds = " ".join(f"[{d['capture']}/{d['core_n']} "
                  f"{'EXEC' if d['execute'] else ('ACT' if d['active'] else 'idle')} "
                  f"P{d['phase']} @{d['start_s']}s]" for d in detail)
    rp = snap.get("rate_pct")
    print(f"{ctx.boss_fr(boss):22s} {diff:3s} | cap{rp if rp is not None else '?'}% {len(wins)}w → "
          f"vrais ratés={real_miss}, non-blâmable(exec/idle)={downtime_miss}", flush=True)
    if ds:
        print(f"   {ds}", flush=True)

json.dump(out, open(ctx.dig("snapshot_detail.json"), "w", encoding="utf-8"), ensure_ascii=False, indent=2)
print(f"\nsnapshot_detail.json écrit · {len(out)} boss <100% · vrais ratés = leviers ; "
      "downtime = méca (ne pas blâmer)", flush=True)
