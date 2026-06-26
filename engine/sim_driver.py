#!/usr/bin/env python3
"""sim_driver.py — pilote wowsimgen (binaire Go générique) pour TOUTE classe/spec.

Recette (généralisée depuis l'approche Jakpit, cf inventaire C) :
  1. Lit le gear RÉEL du joueur depuis jp_combatant (CombatantInfo WCL) → liste 16 slots.
  2. talents+glyphs = CANON du registre (sim block) — comme warlocksim (le joueur sim l'optimal).
  3. (option) bonusStats = stats RÉELLES (CI) − stats sim-brut → corrige le reforge non exposé
     par WCL vers le sheet réel du joueur (cf finding-reforge : WCL n'expose pas le reforge,
     le gear brut sur-cape le hit ; le joueur reforge au cap in-game).
  4. Invoque wowsimgen -mode dps + weights par spec candidate (registre) → sim_summary.json.

Le sim est CORROBORANT (invariant B7 : le top-20 réel est l'arbitre du choix de spé, pas le sim).

Usage : python3 sim_driver.py --player Sedakah --realm norushen --class hunter [--specs bm,mm,sv]
        [--ci-report CODE --ci-fid N]  (sinon : CI du kill le plus récent)
        [--no-bonus]  (désactive la correction bonusStats)
"""
import os, sys, json, subprocess, tempfile, shutil
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import prcr

WOWSIMGEN = os.environ.get("WOWSIMGEN", "/tmp/wowsimgen")
WOWSIMS_DIR = os.environ.get("WOWSIMS_DIR", "wowsims-mop")  # cwd pour ui/<spec>/apls (sim optionnel ; cf docs/SIM_SETUP.md)

# --- mapping ordre paperdoll WCL (0..17) -> 16 slots sim (head..offhand) ---
# WCL CombatantInfo.gear : ordre INVSLOT. shirt(3) et tabard(17) exclus du sim.
# sim order : head,neck,shoulder,back,chest,wrist,hands,waist,legs,feet,ring1,ring2,trinket1,trinket2,mainhand,offhand
WCL_SLOT_ORDER = [0, 1, 2, 14, 4, 8, 9, 5, 6, 7, 10, 11, 12, 13, 15, 16]
# NB : à VALIDER contre la vraie CI (chasseur = arme ranged ; voir _gear_from_ci).

# CI secondary stat key (WCL) -> proto.Stat (pour bonusStats). WCL fournit des ratings calculés.
CI_STAT_MAP = {
    "hitRating": "StatHitRating", "expertiseRating": "StatExpertiseRating",
    "critRating": "StatCritRating", "hasteRating": "StatHasteRating", "masteryRating": "StatMasteryRating",
    # variantes vues selon classes :
    "critSpell": "StatCritRating", "hasteSpell": "StatHasteRating",
    "critMelee": "StatCritRating", "hasteMelee": "StatHasteRating",
    "critRanged": "StatCritRating", "hasteRanged": "StatHasteRating",
    "hitMelee": "StatHitRating", "hitSpell": "StatHitRating",
}


def _gear_from_ci(ci):
    """CombatantInfo -> [{id,enchant,gems,ilvl}] dans l'ordre 16-slots du sim.
    Robuste aux variantes de clés ; VALIDATION sur vraie data requise (slot order chasseur)."""
    gear = ci.get("gear") or []
    out = []
    # si exactement 18 entrées (ordre paperdoll standard) -> remap par WCL_SLOT_ORDER
    if len(gear) >= 17:
        idx = WCL_SLOT_ORDER
    else:
        idx = list(range(len(gear)))  # fallback : prendre dans l'ordre fourni
    for i in idx:
        if i >= len(gear):
            continue
        g = gear[i] or {}
        iid = g.get("id") or g.get("gameID") or 0
        if not iid:
            continue
        gems = []
        for gem in (g.get("gems") or []):
            gid = gem.get("id") if isinstance(gem, dict) else gem
            if gid:
                gems.append(int(gid))
        ench = g.get("permanentEnchant") or g.get("onUseEnchant") or 0
        out.append({"id": int(iid), "enchant": int(ench or 0), "gems": gems,
                    "reforge": 0, "upgrade": 0, "tinker": 0, "ilvl": int(g.get("itemLevel") or 0)})
    return out


def _ci_secondaries(ci):
    """{proto.Stat -> rating réel} depuis les stats calculées de la CI (pour bonusStats)."""
    out = {}
    for k, v in ci.items():
        st = CI_STAT_MAP.get(k)
        if st and isinstance(v, (int, float)):
            out[st] = out.get(st, 0) + float(v)
    return out


def _run(cfg, mode, cwd=WOWSIMS_DIR, iterations=None):
    with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False) as f:
        json.dump(cfg, f)
        path = f.name
    cmd = [WOWSIMGEN, "-config", path, "-mode", mode]
    if iterations:
        cmd += ["-iterations", str(iterations)]
    try:
        r = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True, timeout=600)
    finally:
        os.unlink(path)
    if r.returncode != 0:
        raise RuntimeError(f"wowsimgen {mode} exit {r.returncode}: {r.stderr[-500:]}")
    # JSON = dernière ligne stdout (logs éventuels avant)
    line = [l for l in r.stdout.strip().splitlines() if l.strip().startswith("{")][-1]
    return json.loads(line)


def _spec_cfg(reg, spec_key, gear, bonus=None, targets=1, duration=300, iterations=10000):
    """Construit la config wowsimgen depuis le registre sim block + gear réel."""
    sd = prcr.spec_of(reg, spec_key)
    sim = sd["sim"]
    cfg = {
        "class": sim["class_enum"],
        "race": "Race" + sim["race"].replace("Race", ""),
        "talents": sim.get("default_talents") or "",
        "glyphs": sim.get("glyphs") or [],
        "specKey": sim["spec_key"],
        "specOptions": sim.get("class_options") or {},
        "gear": gear,
        "consumables": sim.get("consumables"),
        "aplDir": "ui/" + sim["wowsims_spec_dir"] + "/apls",
        "aplDefault": sim.get("apl_default") or "default",
        "aplMulti": sim.get("apl_multi") or "",
        "epRefStat": sim.get("ep_ref_stat") or "StatAttackPower",
        "statsToWeigh": sim.get("stats_to_weigh") or [],
        "distance": sim.get("distance", 25),
        "duration": duration, "targets": targets, "iterations": iterations,
    }
    if bonus:
        cfg["bonusStats"] = bonus  # name->delta (wowsimgen build UnitStats)
    return cfg


def main():
    def extra(p):
        p.add_argument("--specs", default="", help="liste de specs à simuler (défaut = toutes du registre)")
        p.add_argument("--ci-report", default="")
        p.add_argument("--ci-fid", type=int, default=0)
        p.add_argument("--no-bonus", action="store_true")
        p.add_argument("--targets", type=int, default=1)
        p.add_argument("--duration", type=float, default=300)
        p.add_argument("--iterations", type=int, default=10000)
    ctx, a = prcr.context(extra=extra)
    reg = ctx.reg

    # Le sim est OPTIONNEL et CORROBORANT (B7 : l'arbitre du choix de spé est le top-20 réel).
    # Binaire absent → on saute proprement (pipeline non bloqué) ; cf docs/SIM_SETUP.md.
    if not (shutil.which(WOWSIMGEN) or os.path.exists(WOWSIMGEN)):
        note = (f"wowsimgen introuvable ({WOWSIMGEN}) — sim sauté (optionnel, corroborant). "
                "Câblage : docs/SIM_SETUP.md.")
        print("[sim] " + note, flush=True)
        json.dump({"player": ctx.player, "class": ctx.cls, "specs": {}, "gear_n": 0, "skipped": note},
                  open(ctx.dig("sim_summary.json"), "w", encoding="utf-8"), ensure_ascii=False, indent=1)
        return

    be = ctx.be

    # 1) CI du joueur (kill le plus récent, ou précisé)
    if a.ci_report and a.ci_fid:
        row = be.con.execute("SELECT json FROM jp_combatant WHERE report=? AND fid=?", (a.ci_report, a.ci_fid)).fetchone()
    else:
        row = be.con.execute("SELECT c.json FROM jp_combatant c JOIN jp_kill k ON c.report=k.report AND c.fid=k.fid "
                             "ORDER BY k.dur DESC LIMIT 1").fetchone()
    if not row:
        sys.exit("[sim] aucune CombatantInfo en base — lance extract.py d'abord")
    ci = json.loads(row[0])
    gear = _gear_from_ci(ci)
    print(f"[sim] gear: {len(gear)} pièces ; ids={[g['id'] for g in gear]}", flush=True)
    if len(gear) < 14:
        print(f"[sim][WARN] seulement {len(gear)} pièces de gear — vérifier le mapping CI (Invariant 0)", flush=True)

    specs = [s.strip() for s in a.specs.split(",") if s.strip()] or list(reg["specs"])
    summary = {"player": ctx.player, "class": ctx.cls, "specs": {}, "gear_n": len(gear)}

    for spec in specs:
        sd = prcr.spec_of(reg, spec)
        if "sim" not in sd or not sd["sim"].get("spec_key"):
            print(f"[sim] {spec}: pas de bloc sim complet — skip (signalé, non inventé)", flush=True)
            continue
        # bonusStats : corriger vers le sheet réel (reforge non exposé par WCL)
        bonus = None
        if not a.no_bonus:
            try:
                cfg0 = _spec_cfg(reg, spec, gear, targets=a.targets, duration=a.duration, iterations=200)
                raw = _run(cfg0, "stats", iterations=200)
                # final_stats sim (UnitStats.stats[] positionnel) — comparé aux secondaires réels CI
                real = _ci_secondaries(ci)
                if real:
                    bonus = _bonus_delta(raw, real)
            except Exception as e:
                print(f"[sim] {spec}: bonusStats indisponible ({e}) — sim brut", flush=True)
        cfg = _spec_cfg(reg, spec, gear, bonus=bonus, targets=a.targets, duration=a.duration, iterations=a.iterations)
        dps = _run(cfg, "dps")
        wts = _run(cfg, "weights")
        summary["specs"][spec] = {
            "wcl_spec_name": sd["wcl_spec_name"],
            "dps": dps["dps"], "dpsStdev": dps["dpsStdev"],
            "ep": _parse_weights(wts),
            "bonus_applied": bonus or {},
            "actions": dps.get("actions", {}),
        }
        print(f"[sim] {spec:14s} dps={dps['dps']:.0f} ±{dps['dpsStdev']:.0f}", flush=True)

    json.dump(summary, open(ctx.dig("sim_summary.json"), "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    json.dump({"gear": gear, "from_ci": True}, open(ctx.dig("gear_sim.json"), "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    print(f"[sim] écrit {ctx.dig('sim_summary.json')}", flush=True)


def _bonus_delta(raw_stats, real):
    """delta = réel(CI) − sim(final_stats) par stat (UnitStats.stats[] positionnel)."""
    # raw_stats = ComputeStatsResult protojson ; final_stats sous .raidStats…/.finalStats selon schéma.
    # On extrait un dict {StatName: value} de façon défensive (validé sur vraie data).
    fs = None
    for path in (("finalStats",), ("raidStats", "parties", 0, "players", 0, "finalStats")):
        cur = raw_stats
        ok = True
        for k in path:
            cur = cur[k] if (isinstance(cur, dict) and k in cur) or (isinstance(cur, list) and isinstance(k, int) and k < len(cur)) else None
            if cur is None:
                ok = False
                break
        if ok:
            fs = cur
            break
    if not fs:
        return None
    arr = fs.get("stats") if isinstance(fs, dict) else fs
    # arr positionnel par enum Stat — mapping name->index via PROTO (chargé séparément) ; placeholder
    return _delta_from_array(arr, real)


def _delta_from_array(arr, real):
    # index des Stat dans l'enum (sous-ensemble utile). VALIDÉ contre proto sur vraie data.
    STAT_INDEX = json.loads(os.environ.get("STAT_INDEX", "{}")) or _load_stat_index()
    out = {}
    for name, realval in real.items():
        i = STAT_INDEX.get(name)
        if i is None or i >= len(arr):
            continue
        out[name] = round(realval - float(arr[i]), 1)
    return out


_STAT_INDEX_CACHE = None


def _load_stat_index():
    """Charge l'index name->position de l'enum proto.Stat depuis un dump (généré au build)."""
    global _STAT_INDEX_CACHE
    if _STAT_INDEX_CACHE is not None:
        return _STAT_INDEX_CACHE
    p = os.path.join(prcr.ROOT, "engine", "stat_index.json")
    _STAT_INDEX_CACHE = json.load(open(p)) if os.path.exists(p) else {}
    return _STAT_INDEX_CACHE


def _parse_weights(wts):
    """StatWeightsResult protojson -> {StatName: ep} (epValues positionnel)."""
    try:
        ep = wts["dps"]["epValues"]["stats"]
        idx = _load_stat_index()
        inv = {v: k for k, v in idx.items()}
        return {inv.get(i, str(i)): round(float(v), 3) for i, v in enumerate(ep) if v}
    except Exception:
        return {}


if __name__ == "__main__":
    main()
