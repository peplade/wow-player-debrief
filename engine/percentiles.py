#!/usr/bin/env python3
"""percentiles.py — VRAI percentile WCL du joueur principal par boss, class-agnostic.

Son RANG dans la population de sa classe/spé à la taille de raid jouée
(size:10 = filtre TAILLE DE RAID, difficulty=NM/HM/M), via PAGINATION de la
distribution complète. percentile = 100*(1 - rang/total). + DPS aux paliers
p50/p75/p90/p95/p99. Cache Backend → re-run gratuit. Zéro cap silencieux.

Généralisation vs jakpit-warlock/percentiles.py :
  - className="Warlock"  -> ctx.reg["wcl_class_name"]
  - specName="Affliction" (codé en dur) -> spé jouée par le joueur sur CE boss,
    lue dans jp_kill.spec (rempli class-agnostiquement par extract). On pagine la
    population de CETTE spé (cohorte la plus comparable), comme l'original.
La logique de bandes/percentiles et la pagination WCL sont conservées telles quelles.

Garde-fous WCL :
  - `size:` = TAILLE DE RAID (10), PAS un numéro de page.
  - pagination via `page:N` (boucle jusqu'à hasMorePages=False), garde-fou MAXPAGE.
  - characterRankings renvoie une CHAÎNE JSON → wcl.json_field() avant .get(...).
  - cache wcl_raw (be) : re-run sans coût de points API.
Zéro cap silencieux : si MAXPAGE est atteint avant hasMorePages=False, la
distribution est tronquée → flag `capped` posé, loggé, ET exit≠0 (Invariant 0).

Usage :
  python3 percentiles.py --player <Nom> --class <slug> [--raid soo] [--workdir ...]
"""
import os
import sys
import json

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import prcr  # noqa: E402

ctx, a = prcr.context()
be = ctx.be
c = be.con  # raid.db du Backend (row_factory=sqlite3.Row)

CLASSNAME = ctx.reg["wcl_class_name"]
DIFFID = {"LFR": 1, "NM": 3, "HM": 4, "M": 5}
MAXPAGE = 60  # garde-fou ; on logge ET on sort en code≠0 si atteint


def enc_id(code, fid):
    """encounterID résolu au runtime (pas stocké dans le registre raid)."""
    f = prcr.wcl.unwrap(
        prcr.wcl.gql(be, '{ reportData { report(code:"%s"){ fights(fightIDs:[%d]){ encounterID } } } }' % (code, fid)),
        "reportData", "report", "fights")
    return f[0]["encounterID"] if f else None


def jp_dps(boss, diff, spec):
    """meilleur DPS du joueur principal sur (boss, diff, spec) depuis jp_kill/jp_dmg
    (mêmes tables/forme que l'original ; le DPS = SUM(dmg)/durée du meilleur kill)."""
    r = c.execute("SELECT report,fid,dur FROM jp_kill WHERE boss=? AND diff=? AND spec=?", (boss, diff, spec)).fetchall()
    if not r:
        return None
    best = max(r, key=lambda x: c.execute(
        "SELECT COALESCE(SUM(total),0) t FROM jp_dmg WHERE report=? AND fid=?", (x["report"], x["fid"])).fetchone()["t"] / (x["dur"] or 1))
    tot = c.execute("SELECT COALESCE(SUM(total),0) t FROM jp_dmg WHERE report=? AND fid=?", (best["report"], best["fid"])).fetchone()["t"]
    return tot / (best["dur"] or 1)


def full_dist(enc, diff_id, spec):
    """toutes les `amount` (DPS) de la population classe/spé à size:10, triées desc.
    Pagine page:1..N jusqu'à hasMorePages=False. capped=True si MAXPAGE atteint."""
    amts = []
    page = 1
    capped = False
    while page <= MAXPAGE:
        q = ('{ worldData { encounter(id:%d){ characterRankings(metric:dps, difficulty:%d, size:10, '
             'className:"%s", specName:"%s", page:%d) } } }' % (enc, diff_id, CLASSNAME, spec, page))
        cr = prcr.wcl.json_field(prcr.wcl.unwrap(prcr.wcl.gql(be, q), "worldData", "encounter", "characterRankings")) or {}
        rk = cr.get("rankings", [])
        if not rk:
            break
        amts += [r.get("amount", 0) for r in rk]
        if not cr.get("hasMorePages"):
            break
        page += 1
    else:
        capped = True
    return sorted(amts, reverse=True), capped


# (boss, diff, spec) distincts effectivement tués par le joueur principal —
# généralise le DISTINCT ... WHERE spec='Affliction' codé en dur.
kills = c.execute("SELECT DISTINCT boss,diff,spec FROM jp_kill ORDER BY boss").fetchall()
out = {}
ANY_CAPPED = False

for k in kills:
    boss, diff, spec = k["boss"], k["diff"], k["spec"]
    did = DIFFID.get(diff)
    if did is None:
        print(f"{ctx.boss_fr(boss):24s} diff inconnue {diff!r} — skip", flush=True)
        continue
    row = c.execute("SELECT report,fid FROM jp_kill WHERE boss=? AND diff=? AND spec=? LIMIT 1", (boss, diff, spec)).fetchone()
    enc = enc_id(row["report"], row["fid"])
    if not enc:
        print(f"{ctx.boss_fr(boss):24s} no enc", flush=True)
        continue
    jd = jp_dps(boss, diff, spec)
    if jd is None:
        print(f"{ctx.boss_fr(boss):24s} pas de DPS joueur (jp_dmg vide) — skip", flush=True)
        continue
    dist, capped = full_dist(enc, did, spec)
    ANY_CAPPED = ANY_CAPPED or capped
    n = len(dist)
    rank = sum(1 for x in dist if x > jd) + 1
    pct = round(100 * (1 - rank / n), 1) if n else None

    def at(p):  # DPS au palier p (percentile) dans la distribution triée desc
        idx = min(n - 1, max(0, int((1 - p / 100) * n)))
        return round(dist[idx]) if n else None

    out[boss] = {"diff": diff, "spec": spec, "jp_dps": round(jd), "rank": rank, "total": n, "percentile": pct,
                 "capped": capped, "p50": at(50), "p75": at(75), "p90": at(90), "p95": at(95), "p99": at(99)}
    flag = " WARN-CAP" if capped else ""
    p50, p90, p99 = at(50), at(90), at(99)
    print(f"{ctx.boss_fr(boss):24s} {diff} {spec[:4]}  p{pct}  (rang {rank}/{n})  son {jd/1000:.0f}k | "
          f"p50={p50//1000 if p50 else '?'}k p90={p90//1000 if p90 else '?'}k p99={p99//1000 if p99 else '?'}k{flag}", flush=True)

json.dump(out, open(ctx.dig("percentiles.json"), "w", encoding="utf-8"), ensure_ascii=False, indent=2)
print(f"\npercentiles.json · {len(out)} boss · quota={prcr.wcl.quota()}", flush=True)
if ANY_CAPPED:
    # Invariant 0 : une distribution tronquée à MAXPAGE = percentile faussé.
    # Données écrites + flag `capped` posé, mais on sort en code≠0 pour le signaler.
    print(f"\n[INVARIANT 0] au moins une distribution a atteint MAXPAGE={MAXPAGE} "
          f"(percentile potentiellement tronqué) — augmenter MAXPAGE et relancer.", flush=True)
    sys.exit(2)
