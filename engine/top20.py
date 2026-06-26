#!/usr/bin/env python3
"""top20.py — Top-20 par boss (BENCH de cohorte + ORACLE de spé), class-agnostic.

Étage le plus important du pipeline : ses tables sont l'ARBITRE empirique.
Invariant cardinal — « le top-20 RÉEL est l'arbitre, pas le sim ». Le sim ne
sert qu'à expliquer un écart, jamais à le décréter ; ici on mesure la cohorte
qui a effectivement tué le boss.

Toute donnée class-spécifique vient du REGISTRE (via prcr.context) — aucun nom
de classe/spé ni spell-ID codé en dur. Généralisation vs jakpit-warlock/top20.py :
  - className="Warlock"               -> ctx.reg["wcl_class_name"]
  - SPECS=["Affliction",...]          -> [sd["wcl_spec_name"] for sd in reg["specs"].values()]
  - spec du joueur par boss            -> jp_kill.spec (rempli class-agnostiquement par extract)

Par boss du manifest de couverture (ctx.coverage()) :
  (a) RANKINGS top-20 SPEC-MATCHÉ (la spé que le joueur a jouée sur CE boss) →
      bandes de cohorte p50/p75/p90/p99/top1 sur `amount` (DPS) → tp_rank.
  (b) DISTRIBUTION des spés parmi le top des joueurs de la classe (oracle) :
      rankings SANS specName, chaque entrée porte son `spec` → Counter → tp_specdist.
  (c) DEEP behavioral des top-N spec-matchés : MÊME extraction que le joueur
      principal (symétrie benchmark joueur/cohorte) → tp_kill/tp_castn/tp_dmg/
      tp_cast/tp_aura/tp_phase/tp_graph/tp_ci.

Idempotent (cache WCL Backend + be.done/mark). Zéro cap silencieux : « top-20 »
= TOPN_BANDS=20 et DEEP_N=20 (jamais 10 — le `size:10` WCL est la TAILLE DE RAID,
pas une page ni un cap de résultats) ; tout sous-ensemble réel < quota attendu est
loggé ET fait sortir en code≠0 (Invariant 0).

Garde-fous WCL :
  - `size:` dans characterRankings = TAILLE DE RAID (10), PAS un numéro de page.
  - rankings = chaîne JSON dans la réponse → wcl.json_field() avant .get("rankings").
  - oracle cross-spec = characterRankings SANS specName (chaque entrée a `spec`).
  - bandes/percentiles calculés sur le champ `amount` (DPS du parse).
  - idempotence : be.done/be.mark par parse + cache wcl_raw (re-run gratuit).

Usage :
  python3 top20.py --player <Nom> --class <slug> [--raid soo] [--workdir ...] test1
      → 1 boss (HM si dispo, sinon le 1er), valide rankings + 1 deep parse.
  python3 top20.py --player <Nom> --class <slug> [...]
      → tous les boss du manifest de couverture.
"""
import os
import sys
import json
import statistics as st  # noqa: F401  (parité d'import avec l'original ; bandes via sorted+index)
from collections import Counter

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import prcr  # noqa: E402

# --- flag test1 retiré d'argv AVANT le parsing prcr (qui n'accepte que les opts connues) ---
TEST1 = "test1" in sys.argv[1:]
ARGV = [x for x in sys.argv[1:] if x != "test1"]

ctx, a = prcr.context(argv=ARGV)
be = ctx.be
con = be.con  # garde row_factory=sqlite3.Row du Backend (cache_get fait r["response"])

# --- paramètres class-agnostiques tirés du registre ---
CLASSNAME = ctx.reg["wcl_class_name"]
SPECS = [sd["wcl_spec_name"] for sd in ctx.reg["specs"].values()]  # parité avec l'ancien SPECS
DIFFID = {"LFR": 1, "NM": 3, "HM": 4, "M": 5}

TOPN_BANDS = 20   # rankings → bandes de cohorte (« top-20 » = 20, jamais 10)
DEEP_N = 20       # parses deep behavioral = LES 20 (exhaustif, pas de cap de confort)
DIST_N = 50       # taille échantillon distribution de spé (oracle)

# --- schéma tp_* (INCHANGÉ vs jakpit-warlock/top20.py) ---
con.executescript("""
CREATE TABLE IF NOT EXISTS tp_rank(boss TEXT,diff TEXT,spec TEXT,rank INT,player TEXT,server TEXT,
  dps REAL,dur REAL,pct REAL,report TEXT,fid INT,PRIMARY KEY(boss,diff,spec,rank));
CREATE TABLE IF NOT EXISTS tp_specdist(boss TEXT,diff TEXT,spec TEXT,n INT,best_dps REAL,PRIMARY KEY(boss,diff,spec));
CREATE TABLE IF NOT EXISTS tp_kill(boss TEXT,diff TEXT,spec TEXT,rank INT,player TEXT,report TEXT,fid INT,
  dps REAL,dur REAL,pct REAL,n_casts INT,n_dmg INT,n_dot_ev INT,n_buff_ev INT,n_phases INT,
  PRIMARY KEY(report,fid,player));
CREATE TABLE IF NOT EXISTS tp_castn(report TEXT,fid INT,player TEXT,ability_id INT,ability TEXT,casts INT,PRIMARY KEY(report,fid,player,ability_id));
CREATE TABLE IF NOT EXISTS tp_dmg(report TEXT,fid INT,player TEXT,ability_id INT,ability TEXT,total INT,PRIMARY KEY(report,fid,player,ability_id));
CREATE TABLE IF NOT EXISTS tp_cast(report TEXT,fid INT,player TEXT,ts_rel INT,ability_id INT);
CREATE TABLE IF NOT EXISTS tp_aura(report TEXT,fid INT,player TEXT,ts_rel INT,kind TEXT,ability_id INT,source_id INT,target_id INT,stack INT);
CREATE TABLE IF NOT EXISTS tp_phase(report TEXT,fid INT,idx INT,phase_id INT,ts_rel INT,PRIMARY KEY(report,fid,idx));
CREATE TABLE IF NOT EXISTS tp_graph(report TEXT,fid INT,player TEXT,payload TEXT,PRIMARY KEY(report,fid,player));
CREATE TABLE IF NOT EXISTS tp_ci(report TEXT,fid INT,player TEXT,json TEXT,PRIMARY KEY(report,fid,player));
""")
be.commit()

# --- manifest de couverture + spé du joueur PAR BOSS (jp_kill rempli par extract, class-agnostique) ---
cov = ctx.coverage()
# spé jouée par le joueur principal sur chaque boss (clé EN canonique du manifest).
# Fallback = 1re spé du registre (au lieu d'un "Affliction" codé en dur).
DEFAULT_SPEC = SPECS[0]
jspec = {r["boss"]: r["spec"] for r in con.execute("SELECT boss,spec FROM jp_kill").fetchall()}

BOSSES = []
for boss, m in cov["bosses"].items():
    rep = m["kills"][0]
    BOSSES.append((boss, m["analyze_diff"], jspec.get(boss, DEFAULT_SPEC), rep["report"], rep["fid"]))
if TEST1:
    # un boss HM pour le test ; à défaut le 1er du manifest (zéro cap silencieux).
    BOSSES = [next((b for b in BOSSES if b[1] == "HM"), BOSSES[0])] if BOSSES else []


def enc_id(code, fid):
    """encounterID résolu AU RUNTIME (jamais stocké dans le registre raid)."""
    q = '{ reportData { report(code:"%s"){ fights(fightIDs:[%d]){ encounterID name } } } }' % (code, fid)
    f = (prcr.wcl.unwrap(prcr.wcl.gql(be, q), "reportData", "report", "fights") or [{}])[0]
    return f.get("encounterID")


def rankings(enc, diff_id, spec=None):
    """top de la classe sur l'encounter. spec=None => ORACLE cross-spec (chaque
    entrée porte son `spec`). size:10 = TAILLE DE RAID, pas une page."""
    cs = ', className:"%s"' % CLASSNAME + (', specName:"%s"' % spec if spec else "")
    q = ('{ worldData { encounter(id:%d){ characterRankings(metric:dps, difficulty:%d, size:10%s) } } }'
         % (enc, diff_id, cs))
    cr = prcr.wcl.json_field(prcr.wcl.unwrap(prcr.wcl.gql(be, q), "worldData", "encounter", "characterRankings")) or {}
    return cr.get("rankings", [])


def tbl(code, fid, fs, fe, dt, sid):
    raw = prcr.wcl.fetch_table(be, code, fid, fs, fe, dt, extra=",sourceID:%d" % sid)
    return (raw.get("data", raw) or {}).get("entries", []) if isinstance(raw, dict) else []


def deep_parse(boss, diff, spec, rank, player, code, fid):
    """Extraction behavioral d'UN top-parse — STRICTEMENT la même que pour le
    joueur principal (mêmes dataType/filtres/colonnes) => symétrie de benchmark.
    pid résolu via masterData.actors (par nom). Idempotent (tp_deep_<player>)."""
    if be.done(code, fid, "tp_deep_%s" % player):
        return "skip"
    q = ('{ reportData { report(code:"%s"){ masterData{actors{id name}} '
         'fights(fightIDs:[%d]){ startTime endTime size phaseTransitions{id startTime} } } } }' % (code, fid))
    rep = prcr.wcl.unwrap(prcr.wcl.gql(be, q), "reportData", "report")
    if not rep or not rep.get("fights"):
        print(f"      [WARN] {player} {code} f{fid} vide", flush=True)
        return "empty"
    f = rep["fights"][0]
    fs, fe = f["startTime"], f["endTime"]
    dur = (fe - fs) / 1000.0
    pid = next((x["id"] for x in (rep.get("masterData") or {}).get("actors", []) if x.get("name") == player), None)
    if pid is None:
        print(f"      [WARN] {player} introuvable dans {code}", flush=True)
        return "noactor"
    castn = tbl(code, fid, fs, fe, "Casts", pid)
    cast_ev = prcr.wcl.fetch_events(be, code, fid, fs, fe, "Casts", extra=",sourceID:%d" % pid)
    dmg = tbl(code, fid, fs, fe, "DamageDone", pid)
    deb = [e for e in prcr.wcl.fetch_events(be, code, fid, fs, fe, "Debuffs", extra=",hostilityType:Enemies") if e.get("sourceID") == pid]
    buf = prcr.wcl.fetch_events(be, code, fid, fs, fe, "Buffs", extra=",sourceID:%d" % pid)
    ci = prcr.wcl.fetch_events(be, code, fid, fs, fe, "CombatantInfo", extra=",sourceID:%d" % pid)
    graph = prcr.wcl.fetch_graph(be, code, fid, fs, fe, "DamageDone", extra=",sourceID:%d" % pid)
    dtot = sum(e.get("total", 0) for e in dmg)
    be.upsert("tp_kill", {"boss": boss, "diff": diff, "spec": spec, "rank": rank, "player": player,
        "report": code, "fid": fid, "dps": dtot / dur if dur else 0, "dur": dur, "pct": 0,
        "n_casts": len(cast_ev), "n_dmg": len(dmg), "n_dot_ev": len(deb), "n_buff_ev": len(buf),
        "n_phases": len(f.get("phaseTransitions") or [])}, ["report", "fid", "player"])
    for e in castn:
        be.upsert("tp_castn", {"report": code, "fid": fid, "player": player, "ability_id": e.get("guid"),
            "ability": e.get("name"), "casts": e.get("total", 0)}, ["report", "fid", "player", "ability_id"])
    for e in dmg:
        be.upsert("tp_dmg", {"report": code, "fid": fid, "player": player, "ability_id": e.get("guid"),
            "ability": e.get("name"), "total": e.get("total", 0)}, ["report", "fid", "player", "ability_id"])
    con.execute("DELETE FROM tp_cast WHERE report=? AND fid=? AND player=?", (code, fid, player))
    for e in cast_ev:
        con.execute("INSERT INTO tp_cast VALUES(?,?,?,?,?)", (code, fid, player, (e.get("timestamp") or fs) - fs, e.get("abilityGameID")))
    con.execute("DELETE FROM tp_aura WHERE report=? AND fid=? AND player=?", (code, fid, player))
    for e in deb:
        con.execute("INSERT INTO tp_aura VALUES(?,?,?,?,?,?,?,?,?)", (code, fid, player, (e.get("timestamp") or fs) - fs,
            "debuff:" + (e.get("type") or ""), e.get("abilityGameID"), e.get("sourceID"), e.get("targetID"), e.get("stack")))
    for e in buf:
        con.execute("INSERT INTO tp_aura VALUES(?,?,?,?,?,?,?,?,?)", (code, fid, player, (e.get("timestamp") or fs) - fs,
            "buff:" + (e.get("type") or ""), e.get("abilityGameID"), e.get("sourceID"), e.get("targetID"), e.get("stack")))
    for i, p in enumerate(f.get("phaseTransitions") or []):
        be.upsert("tp_phase", {"report": code, "fid": fid, "idx": i, "phase_id": p["id"], "ts_rel": p["startTime"] - fs}, ["report", "fid", "idx"])
    if ci:
        be.upsert("tp_ci", {"report": code, "fid": fid, "player": player, "json": json.dumps(ci[0])}, ["report", "fid", "player"])
    be.upsert("tp_graph", {"report": code, "fid": fid, "player": player, "payload": json.dumps(graph)}, ["report", "fid", "player"])
    be.mark(code, fid, "tp_deep_%s" % player)
    be.commit()
    return "ok"


# ------------------------------------------------------------------ exécution
SHORTFALL = []  # (Invariant 0) tout sous-ensemble réel < attendu, loggé + exit≠0

print(f"{ctx.player} [{ctx.cls}] · classe WCL={CLASSNAME} · spés={SPECS}", flush=True)
print(f"{len(BOSSES)} boss · bands top-{TOPN_BANDS} · deep top-{DEEP_N}" + (" (TEST1)" if TEST1 else ""), flush=True)

for boss, diff, spec, rcode, rfid in BOSSES:
    did = DIFFID.get(diff)
    if did is None:
        print(f"[WARN] difficulté inconnue {diff!r} pour {boss} — skip", flush=True)
        SHORTFALL.append(f"{boss}: diff inconnue {diff!r}")
        continue
    enc = enc_id(rcode, rfid)
    if not enc:
        print(f"[WARN] pas d'encounterID pour {boss} — skip", flush=True)
        SHORTFALL.append(f"{boss}: pas d'encounterID")
        continue
    print(f"\n### {ctx.boss_fr(boss)} ({boss}) [{diff}] enc={enc} · spé {ctx.player}={spec}", flush=True)

    # (a) bandes spec-matché (la spé que le joueur a jouée sur CE boss)
    rk = rankings(enc, did, spec)[:TOPN_BANDS]
    for i, e in enumerate(rk):
        rep = e.get("report", {})
        be.upsert("tp_rank", {"boss": boss, "diff": diff, "spec": spec, "rank": i + 1,
            "player": e.get("name"),
            "server": (e.get("server") or {}).get("name") if isinstance(e.get("server"), dict) else e.get("server"),
            "dps": e.get("amount", 0), "dur": (e.get("duration", 0) or 0) / 1000.0, "pct": e.get("percentile", 0) or 0,
            "report": rep.get("code"), "fid": rep.get("fightID")}, ["boss", "diff", "spec", "rank"])
    dps_list = [e.get("amount", 0) for e in rk]

    def band(p):
        if not dps_list:
            return 0
        s = sorted(dps_list)
        k = max(0, min(len(s) - 1, int(round(p / 100 * (len(s) - 1)))))
        return round(s[k])

    print(f"  bandes spé={spec}: n={len(rk)} top1={band(100)} p90={band(90)} p75={band(75)} p50={band(50)}", flush=True)
    # Zéro cap silencieux : on attend TOPN_BANDS entrées ; moins = cohorte réellement
    # plus petite côté WCL (population du boss/diff), à signaler explicitement.
    if len(rk) < TOPN_BANDS:
        msg = f"{boss}[{diff}] {spec}: bandes n={len(rk)} < {TOPN_BANDS} (population WCL limitée)"
        print(f"  [SHORTFALL] {msg}", flush=True)
        SHORTFALL.append(msg)

    # (b) distribution de spé (ORACLE) — rankings SANS specName, chaque entrée a `spec`
    distall = rankings(enc, did, None)[:DIST_N]
    cnt = Counter(e.get("spec") for e in distall)
    best = {}
    for e in distall:
        s = e.get("spec")
        best[s] = max(best.get(s, 0), e.get("amount", 0))
    for s, n in cnt.items():
        be.upsert("tp_specdist", {"boss": boss, "diff": diff, "spec": s, "n": n, "best_dps": best.get(s, 0)}, ["boss", "diff", "spec"])
    print(f"  distrib top-{len(distall)} {CLASSNAME}: {dict(cnt)}", flush=True)
    be.commit()

    # (c) deep behavioral top-N spec-matché (MÊME extraction que le joueur principal)
    ndeep = 1 if TEST1 else DEEP_N
    res = Counter()
    for i, e in enumerate(rk[:ndeep]):
        rep = e.get("report", {})
        if not rep.get("code"):
            res["norep"] += 1
            continue
        r = deep_parse(boss, diff, spec, i + 1, e.get("name"), rep["code"], rep["fightID"])
        res[r] += 1
    print(f"  deep top-{ndeep}: {dict(res)} · quota={prcr.wcl.quota()}", flush=True)
    # Zéro cap silencieux sur le deep : succès attendus = min(len(rk), ndeep).
    if not TEST1:
        got = res.get("ok", 0) + res.get("skip", 0)
        want = min(len(rk), ndeep)
        if got < want:
            msg = f"{boss}[{diff}] {spec}: deep {got}/{want} (manqués: {dict(res)})"
            print(f"  [SHORTFALL] {msg}", flush=True)
            SHORTFALL.append(msg)

    if TEST1:
        print("\n--- VÉRIF TEST1 ---", flush=True)
        rows = con.execute("SELECT player,dps,dur,n_casts,n_dot_ev,n_buff_ev,n_phases FROM tp_kill WHERE boss=?", (boss,)).fetchall()
        for row in rows:
            print("  tp_kill:", tuple(row), flush=True)
        cm = con.execute("SELECT ability,casts FROM tp_castn WHERE report=? ORDER BY casts DESC LIMIT 8",
                         (rk[0]["report"]["code"],)).fetchall() if rk and rk[0].get("report", {}).get("code") else []
        print("  top casts du #1:", [tuple(r) for r in cm], flush=True)

print("\nDONE top20. quota=", prcr.wcl.quota(), flush=True)
if SHORTFALL and not TEST1:
    # Invariant 0 : un sous-ensemble réel < quota attendu ne doit JAMAIS passer
    # silencieusement. On a tout écrit/loggé, mais on sort en code≠0 pour que
    # l'orchestrateur/le CI le voie.
    print(f"\n[INVARIANT 0] {len(SHORTFALL)} shortfall(s) (non bloquant pour les données, mais signalé) :", flush=True)
    for s in SHORTFALL:
        print(f"  - {s}", flush=True)
    sys.exit(2)
