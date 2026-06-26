#!/usr/bin/env python3
"""GATE 1 — contrat de complétude (class/raid-AGNOSTIQUE, porté de jakpit-warlock/scout.py).

Récupère les reports du raid courant pour le joueur principal (sur une fenêtre de
`--days`, défaut 14, OU une liste explicite `--reports CODE1,CODE2`), résout sa
présence par fight (friendlyPlayers), dédup les kills multi-loggers (boss+diff,
fenêtre 10 min en temps ABSOLU), classifie HM vs NM par boss (meilleure diff vue),
et écrit coverage.json (le manifest de couverture) dans ctx.workdir.

AUCUNE donnée class-spécifique codée en dur : nom/realm/region/classe via prcr ;
ensemble des boss + nom de zone dérivés du registre de raid (ctx.raid). Le mapping
de difficulté vient de prcr.DIFFNAME.

Idempotent (cache wcl_raw → re-run gratuit). Zéro cap silencieux : tout est listé
(Invariant 0 — pas de [:N]/LIMIT non loggé). Mode debug 1-report : `--test1`.

Usage :
  python3 scout.py --player Jakpit --realm auberdine --region eu --class warlock
  python3 scout.py --player Foo --class hunter --reports abcdEF12,Z9y8X7w   # liste explicite
  python3 scout.py --player Foo --class hunter --days 21                    # fenêtre 3 semaines
  python3 scout.py --player Foo --class hunter --test1                      # 1er report (debug)

NE LANCE PAS d'appel WCL sans creds (.env dans ctx.workdir / à côté des scripts).
"""
import os, sys, json, time
import prcr  # lib commune (charge wcl, registre, contexte)


def extra(p):
    p.add_argument("--reports", default="",
                   help="liste explicite de codes report (CODE1,CODE2). "
                        "Si absent : découverte via recentReports sur --days.")
    p.add_argument("--days", type=int, default=14,
                   help="fenêtre de découverte des reports (défaut 14 j) ; "
                        "ignorée si --reports est fourni.")
    p.add_argument("--limit-recent", type=int, default=60,
                   help="profondeur de recentReports interrogée (transparence).")
    p.add_argument("--test1", action="store_true",
                   help="DEBUG : ne traite QUE le 1er report retenu (cap EXPLICITE).")


ctx, a = prcr.context(extra=extra)
be = ctx.be
NAME = ctx.player
REGION = ctx.region
SERVER = ctx.realm
WCL_CLASS = ctx.reg["wcl_class_name"]          # EXACT pour characterData
DIFF = prcr.DIFFNAME                            # {1:LFR,3:NM,4:HM,5:M}
WINDOW_DAYS = a.days

# Ensemble des boss du raid courant + jeton de zone — DÉRIVÉS du registre de raid,
# jamais codés en dur. Le jeton de zone reproduit l'ancien filtre `"Orgrimmar" in zn`
# (dernier mot du nom de raid : "Siege of Orgrimmar" -> "Orgrimmar").
RAID_BOSSES = {b["en"] for b in ctx.raid["bosses"]}
RAID_NAME = ctx.raid.get("raid", "")
ZONE_TOKEN = RAID_NAME.split()[-1] if RAID_NAME else ""

# --- liste de reports : explicite (--reports) ou découverte (recentReports) ---
explicit = [c.strip() for c in a.reports.split(",") if c.strip()]
now_ms = time.time() * 1000.0
cutoff = now_ms - WINDOW_DAYS * 86400 * 1000.0

if explicit:
    # Reports fournis : on ne filtre PAS par fenêtre (l'utilisateur a choisi).
    # On résout quand même start/zone par report (transparence + dédup absolue).
    print(f"reports explicites : {len(explicit)} fournis ({', '.join(explicit)})", flush=True)
    raid_reps = []
    for code in explicit:
        # report-meta léger (title/zone/bounds) — pas wcl.report_meta() qui sys.exit
        # sur un report manquant : ici on veut juste WARN et continuer.
        q = ('{ reportData { report(code:"%s"){ title startTime endTime zone { id name } } } }' % code)
        rm = prcr.wcl.unwrap(prcr.wcl.gql(be, q), "reportData", "report")
        if not rm:
            print(f"  [WARN] report {code} vide (non caché ?) — re-run", flush=True)
            continue
        zn = (rm.get("zone") or {}).get("name") or ""
        in_zone = (ZONE_TOKEN and ZONE_TOKEN in zn)
        tag = "✓" if in_zone else f"zone≠{ZONE_TOKEN or RAID_NAME}"
        d = time.strftime("%Y-%m-%d", time.gmtime((rm.get("startTime") or 0) / 1000))
        print(f"  {d}  {code:18s} {zn:28s} [{tag}]", flush=True)
        # Liste TOUT (transparence) ; ne retient que la zone du raid courant.
        if in_zone:
            raid_reps.append({"code": code, "startTime": rm.get("startTime") or 0})
    # classID du perso : résolu via characterData léger (cohérence du manifest).
    qc = ('{ characterData { character(name:"%s", serverSlug:"%s", serverRegion:"%s"){ id classID } } }'
          % (NAME, SERVER, REGION))
    chc = prcr.wcl.unwrap(prcr.wcl.gql(be, qc), "characterData", "character")
    classID = (chc or {}).get("classID")
else:
    # --- 1) reports récents du perso (découverte) ---
    q = ('{ characterData { character(name:"%s", serverSlug:"%s", serverRegion:"%s"){ '
         'id classID '
         'recentReports(limit:%d){ data { code startTime endTime zone { id name } } } '
         '} } }' % (NAME, SERVER, REGION, a.limit_recent))
    ch = prcr.wcl.unwrap(prcr.wcl.gql(be, q), "characterData", "character")
    if not ch:
        sys.exit("character introuvable — vérifier --player/--realm/--region (réponse vide)")
    classID = ch.get("classID")
    reps = (ch.get("recentReports") or {}).get("data") or []
    print(f"perso id={ch.get('id')} classID={classID} ({WCL_CLASS}) · "
          f"{len(reps)} reports récents", flush=True)

    # Raid courant uniquement + fenêtre (on liste TOUT pour transparence)
    raid_reps = []
    for r in reps:
        zn = (r.get("zone") or {}).get("name") or ""
        in_zone = (ZONE_TOKEN and ZONE_TOKEN in zn)
        in_win = (r.get("startTime") or 0) >= cutoff
        tag = "✓" if (in_zone and in_win) else (f"zone≠{ZONE_TOKEN or RAID_NAME}" if not in_zone else "hors fenêtre")
        d = time.strftime("%Y-%m-%d", time.gmtime((r.get("startTime") or 0) / 1000))
        print(f"  {d}  {r['code']:18s} {zn:28s} [{tag}]", flush=True)
        if in_zone and in_win:
            raid_reps.append({"code": r["code"], "startTime": r["startTime"]})
    print(f"\n→ {len(raid_reps)} reports {RAID_NAME or ZONE_TOKEN} dans la fenêtre "
          f"{WINDOW_DAYS} j", flush=True)

if a.test1:
    # Cap EXPLICITE (debug) — loggé, jamais silencieux.
    raid_reps = raid_reps[:1]
    print(f"  [TEST1] cap explicite : 1 report ({raid_reps[0]['code'] if raid_reps else '—'})", flush=True)

if not raid_reps:
    sys.exit(f"aucun report {RAID_NAME or ZONE_TOKEN} retenu — rien à couvrir")

# --- 2) kills du joueur principal par report (présence via friendlyPlayers) ---
kills = []  # {boss, diff, diff_id, size, report, fid, abs_start, dur}
for r in raid_reps:
    code = r["code"]; rep_start = r["startTime"]
    q = ('{ reportData { report(code:"%s"){ '
         'masterData { actors(type:"Player"){ id name server } } '
         'fights(killType:Kills){ id name difficulty size startTime endTime friendlyPlayers } '
         '} } }' % code)
    rep = prcr.wcl.unwrap(prcr.wcl.gql(be, q), "reportData", "report")
    if not rep:
        print(f"  [WARN] report {code} vide (non caché ?) — re-run", flush=True); continue
    actors = (rep.get("masterData") or {}).get("actors") or []
    # sourceID/actorID varie PAR REPORT : on re-résout le joueur dans chaque report.
    pid = next((act["id"] for act in actors if act.get("name") == NAME), None)
    fights = rep.get("fights") or []
    n_present = 0
    for f in fights:
        if f.get("name") not in RAID_BOSSES:      # boss du raid courant uniquement
            continue
        if pid is not None and pid not in (f.get("friendlyPlayers") or []):
            continue  # joueur absent de ce kill
        n_present += 1
        kills.append({"boss": f["name"], "diff": DIFF.get(f["difficulty"], str(f["difficulty"])),
                      "diff_id": f["difficulty"], "size": f["size"], "report": code, "fid": f["id"],
                      "abs_start": rep_start + f["startTime"], "dur": (f["endTime"] - f["startTime"]) / 1000.0})
    print(f"  {code}: {NAME}_id={pid} · {n_present} kills {ZONE_TOKEN or 'raid'} présents "
          f"/ {len(fights)} kills report", flush=True)

# --- 3) dédup multi-loggers (boss+diff, fenêtre 10 min temps absolu) ---
kills.sort(key=lambda k: k["abs_start"])
dedup = []
for k in kills:
    dup = next((d for d in dedup if d["boss"] == k["boss"] and d["diff_id"] == k["diff_id"]
                and abs(d["abs_start"] - k["abs_start"]) < 600_000), None)
    if dup:
        dup.setdefault("dupes", []).append({"report": k["report"], "fid": k["fid"]})
    else:
        dedup.append(k)
print(f"\n→ {len(kills)} kills bruts → {len(dedup)} après dédup multi-loggers", flush=True)

# --- 4) classification HM vs NM par boss (meilleure diff dispo) ---
PRIO = {"M": 5, "HM": 4, "NM": 3, "LFR": 1}
by_boss = {}
for k in dedup:
    by_boss.setdefault(k["boss"], []).append(k)
manifest = {}
for boss, ks in by_boss.items():
    best = max(PRIO.get(k["diff"], 0) for k in ks)
    diff = next(d for d, p in PRIO.items() if p == best)
    chosen = [k for k in ks if k["diff"] == diff]
    manifest[boss] = {
        "analyze_diff": diff,
        "n_kills_chosen": len(chosen),
        "kills": [{"report": k["report"], "fid": k["fid"], "dur": round(k["dur"], 1),
                   "abs_start": k["abs_start"], "dupes": k.get("dupes", [])} for k in chosen],
        "all_diffs_seen": sorted({k["diff"] for k in ks}, key=lambda d: -PRIO.get(d, 0)),
    }

cov = {
    "character": {"name": NAME, "server": SERVER, "region": REGION,
                  "class": ctx.cls, "wcl_class_name": WCL_CLASS, "classID": classID},
    "raid": ctx.raid_slug,
    "window_days": (None if explicit else WINDOW_DAYS),
    "reports_explicit": explicit or None,
    "reports_raid": [{"code": r["code"], "start": r["startTime"]} for r in raid_reps],
    "n_kills_raw": len(kills), "n_kills_dedup": len(dedup),
    "bosses": manifest,
}
out = os.path.join(ctx.workdir, "coverage.json")
json.dump(cov, open(out, "w", encoding="utf-8"), ensure_ascii=False, indent=2)

print("\n========== COVERAGE MANIFEST ==========", flush=True)
hm = [b for b, m in manifest.items() if m["analyze_diff"] == "HM"]
nm = [b for b, m in manifest.items() if m["analyze_diff"] == "NM"]
other = [b for b, m in manifest.items() if m["analyze_diff"] not in ("HM", "NM")]
for b, m in sorted(manifest.items()):
    seen = "/".join(m["all_diffs_seen"])
    print(f"  {b:26s} → {m['analyze_diff']:3s}  ({m['n_kills_chosen']} kill(s) ; vu en {seen})", flush=True)
print(f"\n  HM ({len(hm)}): {', '.join(sorted(hm)) or '—'}", flush=True)
print(f"  NM ({len(nm)}): {', '.join(sorted(nm)) or '—'}", flush=True)
if other:
    print(f"  AUTRE ({len(other)}): {', '.join(sorted(other))}", flush=True)
print(f"\n  → {len(manifest)} boss couverts · coverage.json écrit ({out})", flush=True)
print(f"  quota: {prcr.wcl.quota()}", flush=True)
