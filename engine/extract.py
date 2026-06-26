#!/usr/bin/env python3
"""GATE 1 (suite) — extraction profonde des kills du joueur principal (coverage.json).
Class/raid-AGNOSTIQUE, porté de jakpit-warlock/extract.py.

Par kill : CombatantInfo (gear/talents/spec), casts (table+events), dégâts/sort,
DoTs appliqués (Debuffs events) + buffs sur lui (snapshot), morts, pets, phases,
courbe DPS bucket. Stocke en jp_* SQLite (schéma INCHANGÉ vs Jakpit). Idempotent
(be.done + cache wcl_raw). La spec est détectée par signatures de cast (specID=0 en
MoP) — signatures et buffs snapshot viennent TOUS du registre (prcr), zéro ID en dur.

Usage : python3 extract.py --player Jakpit --realm auberdine --class warlock --test1
            → 1er kill, verbeux, vérif des filtres (cap EXPLICITE)
        python3 extract.py --player Jakpit --realm auberdine --class warlock
            → tous les kills du manifest
Zéro cap silencieux : compte tout, signale tout vide inattendu (Invariant 0)."""
import os, sys, json
import prcr  # lib commune (charge wcl, registre, contexte)


def extra(p):
    p.add_argument("--test1", action="store_true",
                   help="DEBUG : extrait UNIQUEMENT le 1er kill, verbeux (cap EXPLICITE).")


ctx, a = prcr.context(extra=extra)
be = ctx.be
NAME = ctx.player
TEST1 = a.test1
DIFFNAME = prcr.DIFFNAME

# signatures de cast pour détecter la spec (IDs MoP, distinctifs) — DEPUIS LE REGISTRE
#   {wcl_spec_name -> {id(int): nom}} ; on score chaque spec sur les counts de casts.
SIG = prcr.sig_by_spec(ctx.reg)
# buffs « snapshot/burst » à pister sur le joueur (Dark Soul/équiv., Lust, potion,
# trinkets) — DEPUIS LE REGISTRE (lust + potions + snap_hint de toutes les spés).
SNAP_SET = prcr.snap_set(ctx.reg)          # set d'ids à détecter
SNAP_NAMES = prcr.snap_names(ctx.reg)      # {id -> nom} pour l'affichage debug

# Schéma de tables jp_* INCHANGÉ (joueur principal). Préfixe jp_ conservé.
be.con.executescript("""
CREATE TABLE IF NOT EXISTS jp_kill(report TEXT,fid INT,boss TEXT,diff TEXT,size INT,dur REAL,
  jid INT,spec TEXT,spec_conf TEXT,n_casts INT,n_dmg INT,n_dot_ev INT,n_buff_ev INT,n_deaths INT,
  n_pets INT,n_phases INT,PRIMARY KEY(report,fid));
CREATE TABLE IF NOT EXISTS jp_combatant(report TEXT,fid INT,json TEXT,PRIMARY KEY(report,fid));
CREATE TABLE IF NOT EXISTS jp_cast(report TEXT,fid INT,ts_rel INT,ability_id INT,PRIMARY KEY(report,fid,ts_rel,ability_id));
CREATE TABLE IF NOT EXISTS jp_castn(report TEXT,fid INT,ability_id INT,ability TEXT,casts INT,PRIMARY KEY(report,fid,ability_id));
CREATE TABLE IF NOT EXISTS jp_dmg(report TEXT,fid INT,ability_id INT,ability TEXT,total INT,hits INT,PRIMARY KEY(report,fid,ability_id));
CREATE TABLE IF NOT EXISTS jp_aura(report TEXT,fid INT,ts_rel INT,kind TEXT,ability_id INT,source_id INT,target_id INT,stack INT);
CREATE TABLE IF NOT EXISTS jp_death(report TEXT,fid INT,ts_rel INT,ability TEXT,overkill INT);
CREATE TABLE IF NOT EXISTS jp_petdmg(report TEXT,fid INT,pet_id INT,pet_name TEXT,total INT,PRIMARY KEY(report,fid,pet_id));
CREATE TABLE IF NOT EXISTS jp_phase(report TEXT,fid INT,idx INT,phase_id INT,ts_rel INT,PRIMARY KEY(report,fid,idx));
CREATE TABLE IF NOT EXISTS jp_graph(report TEXT,fid INT,payload TEXT,PRIMARY KEY(report,fid));
""")
be.commit()

cov = ctx.coverage()
JOBS = []  # (boss, diff, report, fid)
for boss, m in cov["bosses"].items():
    for k in m["kills"]:
        JOBS.append((boss, m["analyze_diff"], k["report"], k["fid"]))
if TEST1:
    JOBS = JOBS[:1]  # cap EXPLICITE (debug), loggé ci-dessous
print(f"{len(JOBS)} kills à extraire" + (" (TEST1)" if TEST1 else ""), flush=True)


def fight_meta(code, fid):
    q = ('{ reportData { report(code:"%s"){ '
         'masterData { actors { id name type petOwner } } '
         'fights(fightIDs:[%d]){ id name difficulty size startTime endTime phaseTransitions { id startTime } } '
         '} } }' % (code, fid))
    rep = prcr.wcl.unwrap(prcr.wcl.gql(be, q), "reportData", "report")
    f = rep["fights"][0]
    actors = (rep.get("masterData") or {}).get("actors") or []
    return f, actors


def tbl_entries(code, fid, fs, fe, dt, sid):
    raw = prcr.wcl.fetch_table(be, code, fid, fs, fe, dt, extra=",sourceID:%d" % sid)
    return (raw.get("data", raw) or {}).get("entries", []) if isinstance(raw, dict) else []


done = skipped = 0
for boss, diff, code, fid in JOBS:
    if not TEST1 and be.done(code, fid, "jp_deep"):
        skipped += 1
        continue
    f, actors = fight_meta(code, fid)
    fs, fe = f["startTime"], f["endTime"]; dur = (fe - fs) / 1000.0
    # sourceID/actorID VARIE PAR REPORT : on re-résout le joueur dans chaque report.
    jid = next((act["id"] for act in actors if act.get("name") == NAME), None)
    if jid is None:
        print(f"  [WARN] {NAME} absent masterData {code} f{fid} — skip", flush=True); continue
    pets = [(act["id"], act.get("name")) for act in actors if act.get("petOwner") == jid]

    # casts (table = counts + spec, events = timeline)
    castn = tbl_entries(code, fid, fs, fe, "Casts", jid)
    cast_ev = prcr.wcl.fetch_events(be, code, fid, fs, fe, "Casts", extra=",sourceID:%d" % jid)
    # spec detection — score chaque spec sur les counts de casts de ses signatures
    counts = {g: e.get("total", 0) for e in castn for g in [e.get("guid")]}
    score = {sp: sum(counts.get(i, 0) for i in ids) for sp, ids in SIG.items()}
    spec = max(score, key=score.get) if any(score.values()) else "?"
    conf = "casts:%s" % json.dumps(score)
    # damage par sort
    dmg = tbl_entries(code, fid, fs, fe, "DamageDone", jid)
    # DoTs appliqués (Debuffs events, source=joueur) + buffs sur lui (Buffs events, source=joueur)
    # GARDE-FOU WCL : Debuffs+sourceID échoue EN SILENCE (cf DamageTaken+targetID,
    # même bug API classic) → on fetch hostilityType:Enemies (FULL) puis on filtre
    # sourceID==jid CÔTÉ CODE. Valider par un POSITIF attendu, jamais par l'absence d'erreur.
    deb = [e for e in prcr.wcl.fetch_events(be, code, fid, fs, fe, "Debuffs", extra=",hostilityType:Enemies")
           if e.get("sourceID") == jid]
    buf = prcr.wcl.fetch_events(be, code, fid, fs, fe, "Buffs", extra=",sourceID:%d" % jid)
    # CombatantInfo (gear/talents) — events type CombatantInfo, source joueur.
    # NB : l'info gear exposée par WCL = id/itemLevel/gems/permanentEnchant/onUseEnchant
    # SANS reforge ni upgrade (reforge non récupérable de l'API).
    ci = prcr.wcl.fetch_events(be, code, fid, fs, fe, "CombatantInfo", extra=",sourceID:%d" % jid)
    # morts du joueur (table Deaths report-wide → filtre)
    deaths_raw = prcr.wcl.fetch_table(be, code, fid, fs, fe, "Deaths")
    deaths = [d for d in ((deaths_raw.get("data", deaths_raw) or {}).get("entries", []) if isinstance(deaths_raw, dict) else [])
              if d.get("id") == jid or d.get("name") == NAME]
    # courbe DPS bucket
    graph = prcr.wcl.fetch_graph(be, code, fid, fs, fe, "DamageDone", extra=",sourceID:%d" % jid)
    # pets damage
    petrows = []
    for pid, pname in pets:
        pe = tbl_entries(code, fid, fs, fe, "DamageDone", pid)
        ptot = sum(e.get("total", 0) for e in pe)
        petrows.append((pid, pname, ptot))

    # ---- store
    be.upsert("jp_kill", {"report": code, "fid": fid, "boss": boss, "diff": diff, "size": f["size"],
        "dur": dur, "jid": jid, "spec": spec, "spec_conf": conf, "n_casts": len(cast_ev),
        "n_dmg": len(dmg), "n_dot_ev": len(deb), "n_buff_ev": len(buf), "n_deaths": len(deaths),
        "n_pets": len(pets), "n_phases": len(f.get("phaseTransitions") or [])}, ["report", "fid"])
    if ci:
        be.upsert("jp_combatant", {"report": code, "fid": fid, "json": json.dumps(ci[0])}, ["report", "fid"])
    for e in castn:
        be.upsert("jp_castn", {"report": code, "fid": fid, "ability_id": e.get("guid"),
            "ability": e.get("name"), "casts": e.get("total", 0)}, ["report", "fid", "ability_id"])
    for e in dmg:
        be.upsert("jp_dmg", {"report": code, "fid": fid, "ability_id": e.get("guid"), "ability": e.get("name"),
            "total": e.get("total", 0), "hits": e.get("hitCount", 0) + e.get("tickCount", 0)}, ["report", "fid", "ability_id"])
    for e in cast_ev:
        be.upsert("jp_cast", {"report": code, "fid": fid, "ts_rel": (e.get("timestamp") or fs) - fs,
            "ability_id": e.get("abilityGameID")}, ["report", "fid", "ts_rel", "ability_id"])
    be.con.execute("DELETE FROM jp_aura WHERE report=? AND fid=?", (code, fid))
    for e in deb:
        be.con.execute("INSERT INTO jp_aura VALUES(?,?,?,?,?,?,?,?)", (code, fid, (e.get("timestamp") or fs) - fs,
            "debuff:" + (e.get("type") or ""), e.get("abilityGameID"), e.get("sourceID"), e.get("targetID"), e.get("stack")))
    for e in buf:
        be.con.execute("INSERT INTO jp_aura VALUES(?,?,?,?,?,?,?,?)", (code, fid, (e.get("timestamp") or fs) - fs,
            "buff:" + (e.get("type") or ""), e.get("abilityGameID"), e.get("sourceID"), e.get("targetID"), e.get("stack")))
    be.con.execute("DELETE FROM jp_death WHERE report=? AND fid=?", (code, fid))
    for d in deaths:
        # nom du coup fatal : ability{name} OU killingBlow (qui peut être un dict {name} OU une str)
        ab = d.get("ability")
        kb = d.get("killingBlow")
        kill_name = (ab.get("name") if isinstance(ab, dict) else None) \
            or (kb.get("name") if isinstance(kb, dict) else kb)
        kill_name = str(kill_name) if kill_name is not None else None
        be.con.execute("INSERT INTO jp_death VALUES(?,?,?,?,?)", (code, fid, d.get("deathTime", 0),
            kill_name, d.get("overkill", 0)))
    for pid, pname, ptot in petrows:
        be.upsert("jp_petdmg", {"report": code, "fid": fid, "pet_id": pid, "pet_name": pname, "total": ptot}, ["report", "fid", "pet_id"])
    for i, p in enumerate(f.get("phaseTransitions") or []):
        be.upsert("jp_phase", {"report": code, "fid": fid, "idx": i, "phase_id": p["id"],
            "ts_rel": p["startTime"] - fs}, ["report", "fid", "idx"])
    be.upsert("jp_graph", {"report": code, "fid": fid, "payload": json.dumps(graph)}, ["report", "fid"])
    be.mark(code, fid, "jp_deep")
    be.commit()
    done += 1
    print(f"  [{diff}] {boss:24s} f{fid} {dur:5.0f}s spec={spec:11s} "
          f"casts={len(cast_ev)} dmgSpells={len(dmg)} dot_ev={len(deb)} buff_ev={len(buf)} "
          f"CI={'Y' if ci else 'N'} deaths={len(deaths)} pets={len(pets)} phases={len(f.get('phaseTransitions') or [])}", flush=True)

    if TEST1:
        print("\n--- VÉRIF TEST1 ---", flush=True)
        print("spec score:", score, flush=True)
        print("top casts:", sorted([(e.get('name'), e.get('total')) for e in castn], key=lambda x: -(x[1] or 0))[:12], flush=True)
        print("top dmg:", sorted([(e.get('name'), e.get('total')) for e in dmg], key=lambda x: -(x[1] or 0))[:10], flush=True)
        dotids = sorted({e.get("abilityGameID") for e in deb})
        print("DoT/debuff ability ids appliqués:", dotids[:20], flush=True)
        snap = sorted({e.get("abilityGameID") for e in buf} & SNAP_SET)
        print("buffs snapshot/burst détectés:", [(i, SNAP_NAMES.get(i, "?")) for i in snap], flush=True)
        print("pets:", pets, "petdmg:", [(n, t) for _, n, t in petrows], flush=True)
        print("CombatantInfo keys:", list(ci[0].keys()) if ci else "VIDE ⚠", flush=True)
        print("phases:", [(p['id'], (p['startTime']-fs)//1000) for p in (f.get('phaseTransitions') or [])], flush=True)

print(f"\nDONE: {done} extraits, {skipped} déjà faits. quota={prcr.wcl.quota()}", flush=True)
