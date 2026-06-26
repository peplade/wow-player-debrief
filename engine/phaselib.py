#!/usr/bin/env python3
"""phaselib.py — LIBRAIRIE de primitives phase-à-phase (joueur principal vs cohorte top-20),
class-agnostique. Importée par segment.py (et tout étage timeline/CD). N'écrit aucun digest.

Généralisation vs jakpit-warlock/phaselib.py :
  - Le MOTEUR GRAPH est 100 % générique (aucun ID n'y intervient) : window_damage /
    window_dps / graph_series / sanity_ratio / wcl_phases. Conservés tels quels.
  - Toute donnée class-spécifique (DOTS, KEYCAST, snapshot_cd) ne vit PLUS en constantes :
    elle est passée par l'appelant qui la tire du registre via prcr (`prcr.dots(reg,spec)`,
    `prcr.keycast(reg,spec)`, `spec_of(reg,spec)["snapshot_cd"]`). Les fonctions qui en
    dépendaient prennent désormais ces dictionnaires/ids en paramètre.
  - La connexion DB n'est plus ouverte ici (pas de WD codé en dur) : l'appelant passe
    `c = ctx.be.con` (sqlite3.Row). Cela conserve le préfixe jp_*/tp_* et le read-only.

SÉMANTIQUE DONNÉES (vérifiée 2026-06-25 — NE PAS re-supposer, classe d'erreur récurrente) :
  • jp_dmg / jp_graph / jp_cast / jp_kill / jp_death = PRÉ-filtrés joueur principal (rien à filtrer).
  • jp_aura = TOUTES les auras impliquant le joueur (ses debuffs SORTANTS + buffs ENTRANTS du raid).
      Pour ses DoTs/debuffs sortants, source_id = SON actor_id, **qui varie par report**.
      → toujours filtrer source_id = main_sid(c,report,fid)  (lu dans jp_combatant.json.sourceID).
  • tp_* = cohorte. tp_aura.player isole le joueur ; tp_graph/tp_cast par (report,fid[,player]).
  • DPS depuis le graph : EXCLURE la série 'Total' (=somme) ; data[i] = TAUX DPS du bucket ;
      dmg = data[i] × overlap_s.  Cohérence graph≈jp_dmg ≈ 0.99..1.01 (sanity_ratio).
  • WCL phases quasi inexistantes en MoP (jp_phase/tp_phase souvent 1 ligne ; deep_phase VIDE)
      → DÉRIVER des events/bandes (target-count DoT, ou fenêtre unique en dernier recours).

Signaux de phase disponibles (choisir selon le boss) :
  (a) target-count DoT  → vagues multidot (FP/Spoils/Siege/Paragons/Galakras/Norushen)
  (b) WCL phase          → bosses où jp_phase a >1 ligne (Garrosh/Nazgrim/Malkorok/IronJugg…)
  (c) HP-bracket         → si deep_dmg_taken couvre le boss (souvent VIDE — vérifier d'abord)
  (d) void/untargetable  → gaps dans le graph (drinks Thok pour melee ; ranged ≈ patchwerk)

GARDE-FOUS hérités (commentés in-line) :
  • graph DamageTaken empoisonné ×100 par des aptitudes nominal 1e9 → ne JAMAIS dériver une
    DTPS du graph DamageTaken ; ici on ne lit que le graph DamageDone (jamais empoisonné).
  • uptime WCL non fiable → on RECALCULE apply/applystack/refresh→remove (jamais le champ uptime).
  • tables raid-wide (jp_aura) filtrées par source_id (jp) / player (tp) ; dédup implicite via
    union d'intervalles (un re-apply pendant un intervalle ouvert ne le rouvre pas).
"""
import collections
import json
import statistics as st


# ════════════════════════════════ identité du joueur principal ════════════════════════════════
def main_sid(c, report, fid):
    """actor_id du joueur principal pour ce (report,fid) — via jp_combatant.json.sourceID.
    GÉNÉRIQUE : remplace l'ancien jakpit_sid (même mécanisme, nom neutre)."""
    r = c.execute("SELECT json FROM jp_combatant WHERE report=? AND fid=?", (report, fid)).fetchone()
    return json.loads(r["json"]).get("sourceID") if r else None


def main_talents(c, report, fid):
    """(talent_ids, customPowerSet_spellIDs) choisis ce fight — varie par fight, à vérifier
    (ne jamais supposer). GÉNÉRIQUE : ex-jakpit_talents."""
    r = c.execute("SELECT json FROM jp_combatant WHERE report=? AND fid=?", (report, fid)).fetchone()
    if not r:
        return [], []
    j = json.loads(r["json"])
    return ([t.get("id") for t in j.get("talents", [])],
            [t.get("spellID") for t in j.get("customPowerSet", [])])


# ════════════════════════════════ sélection de kills ════════════════════════════════
def best_kill_dps(c, boss, diff, spec):
    """kill du joueur principal au DPS max (cohérent header/foundation) → Row(report,fid,dur).
    spec = wcl_spec_name effectivement joué sur CE boss (jp_kill.spec)."""
    jr = c.execute("SELECT report,fid,dur FROM jp_kill WHERE boss=? AND diff=? AND spec=?",
                   (boss, diff, spec)).fetchall()
    if not jr:
        return None
    return max(jr, key=lambda r: (c.execute(
        "SELECT COALESCE(SUM(total),0) t FROM jp_dmg WHERE report=? AND fid=?",
        (r["report"], r["fid"])).fetchone()["t"]) / (r["dur"] or 1))


def cohort_kills(c, boss, diff, spec):
    """logs cohorte top-20 spec-matchés → [Row(report,fid,player,dur,dps,rank,pct)].
    spec = celle jouée par le joueur principal sur CE boss (symétrie de benchmark)."""
    return c.execute(
        "SELECT report,fid,player,dur,dps,rank,pct FROM tp_kill WHERE boss=? AND diff=? AND spec=? ORDER BY rank",
        (boss, diff, spec)).fetchall()


# ════════════════════════════════ MOTEUR GRAPH (100 % générique, aucun ID) ════════════════════════════════
def graph_series(c, report, fid, gtable, player=None):
    """(fight_start_ms, [series]) depuis jp_graph/tp_graph. série 'Total' EXCLUE (=somme des
    composants). tp → filtrer player. GÉNÉRIQUE."""
    if player is not None:
        g = c.execute(f"SELECT payload FROM {gtable} WHERE report=? AND fid=? AND player=?",
                      (report, fid, player)).fetchone()
    else:
        g = c.execute(f"SELECT payload FROM {gtable} WHERE report=? AND fid=?", (report, fid)).fetchone()
    if not g:
        return None, []
    p = json.loads(g["payload"])
    fs = p.get("startTime", 0)
    out = []
    for s in p.get("series", []):
        d = s.get("data")
        if not d or s.get("name") == "Total" or s.get("type") == "Total":
            continue
        out.append({"name": s.get("name", "?"), "guid": s.get("guid"),
                    "ps": s.get("pointStart", fs), "iv": s.get("pointInterval") or 1, "data": d})
    return fs, out


def window_damage(fs, series, a_ms, b_ms):
    """(total_dmg, {série:dmg}) dans [a,b] ts_rel — overlap FRACTIONNAIRE, data×overlap_s.
    PROUVÉ : series.total = Σ data×interval_s → dégât = taux DPS × secondes de chevauchement.
    GÉNÉRIQUE (graph DamageDone : jamais empoisonné ×100 contrairement au graph DamageTaken)."""
    per = {}
    for s in series:
        ps, iv, data = s["ps"], s["iv"], s["data"]
        acc = 0.0
        for i, val in enumerate(data):
            if val is None:
                continue
            b0 = (ps + i * iv) - fs            # bucket start ts_rel
            b1 = b0 + iv
            ov = max(0.0, min(b1, b_ms) - max(b0, a_ms))
            if ov > 0:
                acc += val * (ov / 1000.0)
        if acc > 0:
            per[s["name"]] = per.get(s["name"], 0.0) + acc
    return sum(per.values()), per


def window_dps(fs, series, a_ms, b_ms):
    tot, _ = window_damage(fs, series, a_ms, b_ms)
    return tot / ((b_ms - a_ms) / 1000.0) if b_ms > a_ms else 0.0


def sanity_ratio(c, report, fid):
    """graph fenêtré total / jp_dmg total — doit être ~0.95-1.05 sinon dérivation suspecte.
    GÉNÉRIQUE (aucun ID)."""
    fs, series = graph_series(c, report, fid, "jp_graph")
    if not series:
        return None
    dur_ms = (c.execute("SELECT dur FROM jp_kill WHERE report=? AND fid=?", (report, fid)).fetchone()["dur"]) * 1000
    tot, _ = window_damage(fs, series, 0, dur_ms)
    dtot = c.execute("SELECT SUM(total) t FROM jp_dmg WHERE report=? AND fid=?", (report, fid)).fetchone()["t"]
    return tot / dtot if dtot else None


def cohort_median(vals):
    vals = [v for v in vals if v is not None]
    return round(st.median(vals)) if vals else None


# ════════════════════════════════ phases ════════════════════════════════
def wcl_phases(c, report, fid, prefix, dur_ms):
    """[(idx,phase_id,a,b)] depuis {prefix}_phase si >1 ligne, sinon [] (=pas de phase WCL).
    GÉNÉRIQUE."""
    rows = c.execute(f"SELECT idx,phase_id,ts_rel FROM {prefix}_phase WHERE report=? AND fid=? ORDER BY idx",
                     (report, fid)).fetchall()
    if len(rows) <= 1:
        return []
    w = []
    for i, r in enumerate(rows):
        end = rows[i + 1]["ts_rel"] if i + 1 < len(rows) else dur_ms
        w.append((r["idx"], r["phase_id"], r["ts_rel"], end))
    return w


def phase_windows(c, prefix, report, fid, dur_ms):
    """([(idx,phase_id,start,end)], has_phases). Bornes WCL si >0 lignes, sinon 1 fenêtre [0,dur].
    (segment.py s'en sert pour dériver des phases quand phaseTransitions est VIDE en MoP.)
    GÉNÉRIQUE."""
    rows = c.execute(f"SELECT idx,phase_id,ts_rel FROM {prefix}_phase WHERE report=? AND fid=? ORDER BY idx",
                     (report, fid)).fetchall()
    if not rows:
        return [(0, 1, 0, dur_ms)], False
    w = []
    for i, r in enumerate(rows):
        end = rows[i + 1]["ts_rel"] if i + 1 < len(rows) else dur_ms
        w.append((r["idx"], r["phase_id"], r["ts_rel"], end))
    return w, True


# ════════════════════════════════ DoT (registre-driven : core_ids passés par l'appelant) ════════════════════════════════
def dot_target_timeline(c, report, fid, who, core_ids, bucket_ms=5000, prefix="jp"):
    """{bucket_idx: set(target_id)} des cibles recevant un apply/refresh d'un DoT CŒUR.
    core_ids = ids de DoT « cœur » de la spé (passés par l'appelant via le registre).
    jp → who=source_id ; tp → who=player. Signal de vagues multidot."""
    out = collections.defaultdict(set)
    ids = list(core_ids)
    if not ids:
        return out
    ph = ",".join("?" * len(ids))
    if prefix == "jp":
        q = (f"SELECT ts_rel,kind,target_id FROM jp_aura WHERE report=? AND fid=? AND source_id=? "
             f"AND ability_id IN ({ph}) AND kind LIKE 'debuff:%'")
        rows = c.execute(q, (report, fid, who, *ids))
    else:
        q = (f"SELECT ts_rel,kind,target_id FROM tp_aura WHERE report=? AND fid=? AND player=? "
             f"AND ability_id IN ({ph}) AND kind LIKE 'debuff:%'")
        rows = c.execute(q, (report, fid, who, *ids))
    for e in rows:
        if "apply" in e["kind"] or "refresh" in e["kind"]:
            out[e["ts_rel"] // bucket_ms].add(e["target_id"])
    return out


def target_count_at(tl, bucket_idx, span=2):
    """nb cibles actives autour d'un bucket (fenêtre ±span buckets, union) — lisse le bruit."""
    s = set()
    for b in range(bucket_idx - span, bucket_idx + span + 1):
        s |= tl.get(b, set())
    return len(s)


def uptime_in(c, report, fid, who, aid, a, b, prefix="jp"):
    """uptime d'un DoT (meilleure cible) clampé à [a,b] en fraction. who=source_id(jp)/player(tp).
    RECALCULÉ depuis apply/applystack/refresh→remove (jamais le champ uptime WCL non fiable).
    GÉNÉRIQUE (aid passé par l'appelant)."""
    if prefix == "jp":
        rows = c.execute("SELECT ts_rel,kind,target_id FROM jp_aura WHERE report=? AND fid=? AND source_id=? "
                         "AND ability_id=? AND kind LIKE 'debuff:%' ORDER BY ts_rel",
                         (report, fid, who, aid)).fetchall()
    else:
        rows = c.execute("SELECT ts_rel,kind,target_id FROM tp_aura WHERE report=? AND fid=? AND player=? "
                         "AND ability_id=? AND kind LIKE 'debuff:%' ORDER BY ts_rel",
                         (report, fid, who, aid)).fetchall()
    by_t = {}
    for r in rows:
        by_t.setdefault(r["target_id"], []).append((r["ts_rel"], r["kind"]))
    win = b - a
    best = 0.0
    for _, evs in by_t.items():
        evs.sort()
        op = None
        tot = 0
        for ts, kind in evs:
            if "apply" in kind or "refresh" in kind:
                if op is None:
                    op = ts
            elif "remove" in kind and op is not None:
                if min(ts, b) > max(op, a):
                    tot += min(ts, b) - max(op, a)
                op = None
        if op is not None and b > max(op, a):
            tot += b - max(op, a)
        best = max(best, tot / win if win else 0)
    return min(1.0, best)


def dot_load(c, report, fid, who, aid, a, b, dur_ms_fallback, prefix="jp", step_ms=1000):
    """nb MOYEN de cibles portant SIMULTANÉMENT le DoT `aid` sur [a,b] (échantillonné step_ms).
    Vraie densité multidot (≠ uptime best-target). who=source_id(jp)/player(tp). VÉRIFIÉ Gate-3.
    dur_ms_fallback = durée base du DoT (registre : dot_dur) pour fermer un intervalle ouvert.
    GÉNÉRIQUE (aid + dur_ms_fallback passés par l'appelant)."""
    if prefix == "jp":
        rows = c.execute("SELECT ts_rel,kind,target_id FROM jp_aura WHERE report=? AND fid=? AND source_id=? "
                         "AND ability_id=? AND kind LIKE 'debuff:%' ORDER BY ts_rel",
                         (report, fid, who, aid)).fetchall()
    else:
        rows = c.execute("SELECT ts_rel,kind,target_id FROM tp_aura WHERE report=? AND fid=? AND player=? "
                         "AND ability_id=? AND kind LIKE 'debuff:%' ORDER BY ts_rel",
                         (report, fid, who, aid)).fetchall()
    iv = {}
    for r in rows:
        t = r["target_id"]
        if "apply" in r["kind"] or "refresh" in r["kind"]:
            iv.setdefault(t, [])
            if not iv[t] or iv[t][-1][1] is not None:
                iv[t].append([r["ts_rel"], None])
        elif "remove" in r["kind"] and iv.get(t) and iv[t][-1][1] is None:
            iv[t][-1][1] = r["ts_rel"]
    for t in iv:
        for seg in iv[t]:
            if seg[1] is None:
                seg[1] = seg[0] + (dur_ms_fallback or 0)
    samples = []
    tt = a
    while tt < b:
        samples.append(sum(1 for t in iv for s in iv[t] if s[0] <= tt < s[1]))
        tt += step_ms
    return round(sum(samples) / len(samples), 2) if samples else 0


# ════════════════════════════════ casts (jp pré-filtré ; tp par player) ════════════════════════════════
def casts_in(c, report, fid, a, b, prefix="jp", player=None):
    """{ability_id: n} casts dans [a,b]. jp → jp_cast (pré-filtré) ; tp → tp_cast filtré player.
    GÉNÉRIQUE."""
    if prefix == "jp":
        rows = c.execute("SELECT ability_id,COUNT(*) n FROM jp_cast WHERE report=? AND fid=? AND ts_rel>=? AND ts_rel<? GROUP BY ability_id",
                         (report, fid, a, b)).fetchall()
    else:
        rows = c.execute("SELECT ability_id,COUNT(*) n FROM tp_cast WHERE report=? AND fid=? AND player=? AND ts_rel>=? AND ts_rel<? GROUP BY ability_id",
                         (report, fid, player, a, b)).fetchall()
    return {r["ability_id"]: r["n"] for r in rows}


# ════════════════════════════════ fenêtres de buff burst/snapshot (snap_cd passé par l'appelant) ════════════════════════════════
def buff_windows(c, report, fid, who, buff_id, dur_ms, prefix="jp", fallback_ms=20000):
    """[(start,end)] des fenêtres d'un buff persos (apply→remove). buff_id = pivot snapshot/burst
    de la spé (registre : snapshot_cd, sinon n'importe quel snap_hint). Intervalle ouvert fermé à
    +fallback_ms (durée nominale du CD). GÉNÉRIQUE (buff_id passé par l'appelant)."""
    if buff_id is None:
        return []
    if prefix == "jp":
        ev = c.execute("SELECT ts_rel,kind FROM jp_aura WHERE report=? AND fid=? AND source_id=? "
                       "AND ability_id=? AND kind LIKE 'buff:%' ORDER BY ts_rel",
                       (report, fid, who, buff_id)).fetchall()
    else:
        ev = c.execute("SELECT ts_rel,kind FROM tp_aura WHERE report=? AND fid=? AND player=? "
                       "AND ability_id=? AND kind LIKE 'buff:%' ORDER BY ts_rel",
                       (report, fid, who, buff_id)).fetchall()
    wins = []
    o = None
    for r in ev:
        if "apply" in r["kind"] and o is None:
            o = r["ts_rel"]
        elif "remove" in r["kind"] and o is not None:
            wins.append((o, r["ts_rel"]))
            o = None
    if o is not None:
        wins.append((o, min(dur_ms, o + fallback_ms)))
    return wins


def buff_overlap_s(c, report, fid, who, buff_id, a, b, dur_ms, prefix="jp", fallback_ms=20000):
    """(secondes de buff chevauchant [a,b], nb fenêtres). GÉNÉRIQUE — ex-ds_overlap_s sans le 113860 codé."""
    wins = buff_windows(c, report, fid, who, buff_id, dur_ms, prefix, fallback_ms)
    n = 0
    ov = 0
    for s, e in wins:
        x = max(0, min(e, b) - max(s, a))
        if x > 0:
            n += 1
            ov += x
    return ov / 1000.0, n


# ════════════════════════════════ bandes par target-count (alignement par TYPE de fenêtre) ════════════════════════════════
def default_band(n):
    """classe un bucket par nb de cibles dotées : ST(≤1) / core(2-3) / wave(4+). Surcharger par boss."""
    return "ST" if n <= 1 else ("core" if n <= 3 else "wave")


def log_band_dps(c, report, fid, who, prefix, core_ids, bandfn=default_band, bucket_ms=5000):
    """Pour UN log : classe chaque bucket de 5s par target-count lissé → {band:{dps,timeshare}}.
    Aligne la cohorte par TYPE de fenêtre (pas par temps absolu — les vagues tombent à des t
    différents). who=source_id(jp)/player(tp). core_ids = DoT cœur de la spé (registre). PROUVÉ
    via le graph du log."""
    kr = c.execute(f"SELECT dur FROM {prefix}_kill WHERE report=? AND fid=?", (report, fid)).fetchone()
    if not kr:
        return {}
    dur_ms = int(kr["dur"] * 1000)
    fs, series = graph_series(c, report, fid, f"{prefix}_graph", player=(who if prefix == "tp" else None))
    if not series:
        return {}
    tl = dot_target_timeline(c, report, fid, who, core_ids, bucket_ms, prefix)
    out = {}
    for bi in range(dur_ms // bucket_ms + 1):
        lab = bandfn(target_count_at(tl, bi, span=1))
        t0 = bi * bucket_ms
        t1 = min((bi + 1) * bucket_ms, dur_ms)
        if t1 <= t0:
            continue
        d, _ = window_damage(fs, series, t0, t1)
        o = out.setdefault(lab, {"dmg": 0.0, "dur_ms": 0})
        o["dmg"] += d
        o["dur_ms"] += (t1 - t0)
    return {k: {"dps": round(v["dmg"] / (v["dur_ms"] / 1000)) if v["dur_ms"] else 0,
                "timeshare": round(v["dur_ms"] / dur_ms * 100, 1)} for k, v in out.items()}


def cohort_band_dps(c, boss, diff, spec, core_ids, bandfn=default_band):
    """médiane cohorte du DPS par band + timeshare moyen (alignement par type de fenêtre).
    spec = celle jouée par le joueur sur CE boss ; core_ids du registre."""
    agg = collections.defaultdict(lambda: {"dps": [], "ts": []})
    for k in cohort_kills(c, boss, diff, spec):
        for lab, m in log_band_dps(c, k["report"], k["fid"], k["player"], "tp", core_ids, bandfn).items():
            agg[lab]["dps"].append(m["dps"])
            agg[lab]["ts"].append(m["timeshare"])
    return {lab: {"dps_med": cohort_median(v["dps"]), "n": len(v["dps"]),
                  "timeshare_avg": round(sum(v["ts"]) / len(v["ts"]), 1) if v["ts"] else 0}
            for lab, v in agg.items()}


def cohort_wcl_phase_dps(c, boss, diff, spec):
    """médiane cohorte DPS par phase_id WCL (bosses où tp_phase a >1 ligne). spec du joueur."""
    agg = collections.defaultdict(list)
    for k in cohort_kills(c, boss, diff, spec):
        w = wcl_phases(c, k["report"], k["fid"], "tp", int(k["dur"] * 1000))
        if not w:
            continue
        fs, series = graph_series(c, k["report"], k["fid"], "tp_graph", player=k["player"])
        if not series:
            continue
        for _, pid, a, b in w:
            agg[pid].append(window_dps(fs, series, a, b))
    return {pid: cohort_median(v) for pid, v in agg.items()}


# ════════════════════════════════ auto-test (nécessite prcr + un workdir peuplé) ════════════════════════════════
if __name__ == "__main__":
    # auto-test générique : ouvre le contexte (registre + Backend) et sonde 3 boss du joueur.
    import os
    import sys
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    import prcr  # noqa: E402
    ctx, a = prcr.context()
    c = ctx.be.con
    jspec = {r["boss"]: (r["spec"], r["diff"]) for r in c.execute("SELECT DISTINCT boss,spec,diff FROM jp_kill")}
    for boss in list(jspec)[:3]:
        spec, diff = jspec[boss]
        k = best_kill_dps(c, boss, diff, spec)
        if not k:
            print(f"{ctx.boss_fr(boss)}: pas de kill")
            continue
        sid = main_sid(c, k["report"], k["fid"])
        sr = sanity_ratio(c, k["report"], k["fid"])
        wcl = wcl_phases(c, k["report"], k["fid"], "jp", k["dur"] * 1000)
        core = list(prcr.dots(ctx.reg, spec))
        tl = dot_target_timeline(c, k["report"], k["fid"], sid, core)
        maxt = max((len(v) for v in tl.values()), default=0)
        ntot = len(set().union(*tl.values())) if tl else 0
        print(f"{ctx.boss_fr(boss):24s} {diff} {spec} sid={sid} dur={k['dur']:.0f}s "
              f"sanity={sr:.3f} wcl_phases={len(wcl)} max_targets={maxt} distinct_targets={ntot} "
              f"cohort={len(cohort_kills(c, boss, diff, spec))}")
