#!/usr/bin/env python3
"""Trouve un joueur public d'une classe/spec donnée dans le top SoO (pour tests).
Usage : python3 find_player.py --class Hunter [--boss "Iron Juggernaut"] [--diff 3|4] [--size 10] [--workdir DIR]
Sort : top entrées (nom, serveur, spec, report) + recentReports du 1er candidat.
N'écrit pas de digests ; utilise un workdir cache. Class-agnostic (paramètre className)."""
import os, sys, argparse
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))  # wcl.py vendoré dans engine/
import wcl

ap = argparse.ArgumentParser()
ap.add_argument("--class", dest="cls", required=True, help="className WCL (ex Hunter)")
ap.add_argument("--boss", default="Iron Juggernaut")
ap.add_argument("--diff", type=int, default=4, help="3=NM 4=HM")
ap.add_argument("--size", type=int, default=10)
ap.add_argument("--workdir", default=os.path.normpath(os.path.join(
    os.path.dirname(os.path.abspath(__file__)), "..", "workdirs", "_findcache")))
a = ap.parse_args()
os.makedirs(a.workdir, exist_ok=True)
wcl.load_env(a.workdir)
be = wcl.Backend(a.workdir)

# 1) zone SoO + encounters
q = '{ worldData { zones { id name encounters { id name } } } }'
zones = wcl.unwrap(wcl.gql(be, q), "worldData", "zones") or []
soo = next((z for z in zones if "Orgrimmar" in (z.get("name") or "")), None)
if not soo:
    print("zones dispo:", [(z["id"], z["name"]) for z in zones][:40]); sys.exit("SoO introuvable")
print(f"SoO zone id={soo['id']}")
enc = next((e for e in soo["encounters"] if a.boss.lower() in (e.get("name") or "").lower()), None)
if not enc:
    print("encounters:", [(e["id"], e["name"]) for e in soo["encounters"]]); sys.exit("boss introuvable")
print(f"boss {enc['name']} encounterID={enc['id']}")

# 2) rankings className (sans specName → chaque entrée porte son spec)
q = ('{ worldData { encounter(id:%d){ characterRankings(metric:dps, difficulty:%d, size:%d, className:"%s") } } }'
     % (enc["id"], a.diff, a.size, a.cls))
cr = wcl.json_field(wcl.unwrap(wcl.gql(be, q), "worldData", "encounter", "characterRankings")) or {}
ranks = cr.get("rankings", [])
print(f"\n{len(ranks)} entrées {a.cls} sur {enc['name']} diff{a.diff} {a.size}m :")
for r in ranks[:12]:
    srv = (r.get("server") or {}).get("name") or (r.get("server") or {}).get("slug")
    print(f"  {r.get('amount',0):>10.0f} dps | {r.get('name'):16s} @ {srv:14s} | spec={r.get('spec'):14s} | report={(r.get('report') or {}).get('code')}")

# 3) recentReports du 1er candidat (pour vérifier qu'il a un clear récent multi-soir)
if ranks:
    r0 = ranks[0]
    name = r0["name"]; srv = (r0.get("server") or {})
    slug = srv.get("slug") or (srv.get("name") or "").lower().replace(" ", "-")
    reg = srv.get("region") or "eu"
    print(f"\nrecentReports de {name}@{slug} ({reg}) :")
    q = ('{ characterData { character(name:"%s", serverSlug:"%s", serverRegion:"%s"){ id classID '
         'recentReports(limit:20){ data{ code startTime zone{ id name } } } } } }' % (name, slug, reg))
    ch = wcl.unwrap(wcl.gql(be, q), "characterData", "character") or {}
    print(f"  id={ch.get('id')} classID={ch.get('classID')}")
    rr = (ch.get("recentReports") or {}).get("data") or []
    soo_reps = [x for x in rr if "Orgrimmar" in ((x.get("zone") or {}).get("name") or "")]
    print(f"  {len(rr)} reports récents, {len(soo_reps)} SoO :")
    for x in soo_reps[:12]:
        print(f"    {x['code']}  zone={(x.get('zone') or {}).get('name')}")
print("\nquota:", wcl.quota())
