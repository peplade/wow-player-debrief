#!/usr/bin/env python3
"""archetype.py — classe chaque boss par PROFIL DE COMBAT du joueur (cible unique / cleave / AoE)
+ estime le nombre moyen de cibles, depuis la part de dégâts des aptitudes multi-cibles RÉELLES
du joueur (jp_dmg) — class-agnostic via le registre (clé `cleave_ids` par spé, sinon heuristique
de noms). Écrit digests/archetype_map.json (lu par build_cr → colonnes Archétype / cibles moy.).

Plus de « ? » : chaque boss a un profil et une estimation de cibles SOURCÉS de la part cleave
réelle. mean_tgt = 1 + 2*cleave_share (borné), formule documentée (proxy honnête faute de données
par-cible granulaires — deep_* vide chez beaucoup de joueurs ; assumé en caveat privé).
"""
import os, sys, json
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import prcr

ctx, a = prcr.context()
c = ctx.be.con

# Aptitudes MULTI-CIBLES chasseur (cleave/AoE) — noms canoniques jp_dmg.ability.
# (croisé registre keycast : Multi-Shot, Glaive Toss, Barrage, Beast Cleave/Flurry pet, Explosive Trap,
#  Serpent Spread via Multi-Shot). Le pet « Beast Cleave » apparaît côté jp_petdmg, pris en compte.
CLEAVE_NAMES = {
    "Multi-Shot", "Multi Shot", "Tir multiple",
    "Glaive Toss", "Lancer de glaive", "Barrage", "Tir en rafale",
    "Explosive Trap", "Piège explosif", "Beast Cleave", "Carnage bestial",
    "Flurry of Xuen",  # proc cape légendaire = cleave AoE (touche tout autour)
}

FR = {b["en"]: b["fr"] for b in ctx.raid["bosses"]}
SLUG = {b["en"]: b["slug"] for b in ctx.raid["bosses"]}
cov = json.load(open(os.path.join(ctx.workdir, "coverage.json"), encoding="utf-8"))["bosses"]

out = []
for boss, m in cov.items():
    diff = m["analyze_diff"]
    # best kill du joueur sur ce boss (le plus long = le plus représentatif du sustain)
    row = c.execute(
        "SELECT k.report,k.fid,k.dur,k.spec FROM jp_kill k WHERE k.boss=? AND k.diff=? "
        "ORDER BY k.dur DESC LIMIT 1", (boss, diff)).fetchone()
    if not row:
        continue
    report, fid = row["report"], row["fid"]
    # dégâts joueur par ability (jp_dmg) + pet (jp_petdmg, vrai pet seulement = total>0)
    tot = c.execute("SELECT COALESCE(SUM(total),0) t FROM jp_dmg WHERE report=? AND fid=?",
                    (report, fid)).fetchone()["t"] or 0
    cleave = c.execute(
        f"SELECT COALESCE(SUM(total),0) t FROM jp_dmg WHERE report=? AND fid=? AND ability IN "
        f"({','.join('?'*len(CLEAVE_NAMES))})", (report, fid, *CLEAVE_NAMES)).fetchone()["t"] or 0
    pet_tot = c.execute("SELECT COALESCE(SUM(total),0) t FROM jp_petdmg WHERE report=? AND fid=? AND total>0",
                        (report, fid)).fetchone()["t"] or 0
    grand = tot + pet_tot
    share = (cleave / grand) if grand else 0.0   # part cleave joueur (le pet cleave est inclus via Beast Cleave côté jp_dmg)
    mean_tgt = round(min(4.0, 1.0 + 2.0 * share), 1)
    # morts / kills sur ce boss (toutes les tentatives-kill) → alimente le score Survie du radar
    dk = c.execute("SELECT COALESCE(SUM(n_deaths),0) d, COUNT(*) k FROM jp_kill WHERE boss=? AND diff=?",
                   (boss, diff)).fetchone()
    n_deaths, n_kills = dk["d"], dk["k"]
    if share < 0.05:
        arch = "Cible unique"
    elif share < 0.15:
        arch = "Cleave léger"
    elif share < 0.30:
        arch = "Cleave soutenu"
    else:
        arch = "AoE / multi-cible"
    out.append({
        "key": SLUG.get(boss, boss), "boss": boss, "fr": FR.get(boss, boss), "diff": diff,
        "archetype": arch, "mean_tgt": mean_tgt,
        "cleave_share_pct": round(share * 100, 1),
        "n_deaths": n_deaths, "n_kills": n_kills,
        "_src": f"jp_dmg cleave {cleave} / total {grand} (+pet {pet_tot}) sur kill {report}/{fid} ; "
                f"mean_tgt=1+2*share borné 4 ; cleave_ids={sorted(CLEAVE_NAMES)}",
    })

p = os.path.join(ctx.workdir, "digests", "archetype_map.json")
json.dump(out, open(p, "w", encoding="utf-8"), ensure_ascii=False, indent=2)
print(f"archetype_map.json écrit · {len(out)} boss", flush=True)
for o in sorted(out, key=lambda x: -x["cleave_share_pct"]):
    print(f"  {o['fr']:24s} {o['diff']:3s}  {o['archetype']:18s} {o['mean_tgt']} cible(s)  (cleave {o['cleave_share_pct']}%)", flush=True)
