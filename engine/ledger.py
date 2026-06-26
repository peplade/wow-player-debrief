#!/usr/bin/env python3
"""ledger.py — LEDGER des fuites + DIAGNOSTIC de standing, class-agnostic. SYNTHÉTISEUR :
lit TOUS les digests (foundation/behavior/opener/snapshot_detail/sim) + le sim apparié, et
produit les fuites chiffrées + le standing relatif. Porté de jakpit-warlock/ledger.py.

RIGUEUR (anti-inflation, inchangée) :
  - LEDGER = coûts EXACTS uniquement (sim contrefactuel apparié : potion, spec). Seuls % « tu
    perds X » défendables (jamais soustraire un écart-cohorte du total : la cohorte top-20 =
    aspirationnel + biais kill-rapide → % faux).
  - DIAGNOSTIC = standing RELATIF vs top-20 (ratios d'ouverture, points d'uptime, DPS/phase) —
    présenté comme ÉCART, pas comme coût soustractif. Flag boss availability-limité (cohorte<85%).
  - snapshot = compté (hors execute, fenêtres incertaines exclues) — uniquement si la spé snapshot.

Tout ce qui était warlock-spécifique passe par le REGISTRE (prcr) :
  - DoT (noms) → prcr.dots(reg, spec) ; CD snapshot/Dark Soul → reg.snapshot_cd ;
  - choix de spec → specs du registre + deltas du sim (sim_summary.json, pas de boss-list codée) ;
  - défensifs (module survie) → prcr.defensives(reg).

RUBRIQUE DE PROFONDEUR PAR FUITE (conservée) : chaque ligne porte
  {lever, scope, occ, cost_pct, base(=intervalle de confiance/provenance), conf, type
   (exécution|stratégie|structurel), fix, wa(WA-able ?), control(joueur|raid)}.

Lit tous les digests, écrit digests/ledger.json. Re-runnable. Lecture seule sur raid.db.
GARDE-FOUS : 1 seule potion/combat (A13) ; pas de tautologie (variable discriminante isolée) ;
zéro cap silencieux (scopes chevauchants → moyenne pondérée, jamais une somme).
Usage : python3 ledger.py --player <Nom> --class <slug> [--raid soo] [--workdir ...]
"""
import os
import sys
import json

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import prcr  # noqa: E402

ctx, a = prcr.context()
c = ctx.be.con  # raid.db du Backend (row_factory=sqlite3.Row)


def load(n):
    p = ctx.dig(n)
    return json.load(open(p, encoding="utf-8")) if os.path.exists(p) else None


found = load("foundation.json") or {}
beh = load("behavior.json") or {}
opener = load("opener.json") or {}
snap = load("snapshot_detail.json") or {}
potion = load("potion_sim.json")
spec_delta = load("spec_delta.json")
sim_sum = load("sim_summary.json")
survie = load("section_survie.json")

N_BOSS = len(ctx.raid["bosses"])
# spé majoritaire du joueur (baseline du lever 'choix de spec') + ensemble des spés jouées
played = [v.get("spec") for k, v in found.items() if k != "_meta" and v.get("spec") and v.get("spec") != "?"]
main_spec = max(set(played), key=played.count) if played else None
# noms FR des DoT entretenus de la spé majoritaire (pour le diagnostic uptime) — registre
DOT_NAMES = list(prcr.dot_names(ctx.reg, main_spec).values()) if main_spec else []

rows = []

# ============ LEDGER : coûts EXACTS sim uniquement ============
# (1) POTIONS — coûts du sim apparié potion_sim.json (2pot vs régimes dégradés). 1 potion/combat (A13).
combat_only = [v["boss"] for v in opener.values() if v.get("regime") == "combat-only"]
prepot_only = [v["boss"] for v in opener.values() if v.get("regime") == "prepot-only"]
if potion and combat_only and potion.get("cost_no_prepot_pct") is not None:
    rows.append({"lever": "Pas de pré-potion (combat seul)", "scope": ", ".join(map(ctx.boss_fr, combat_only)),
                 "occ": len(combat_only), "cost_pct": round(potion["cost_no_prepot_pct"], 2),
                 "base": "sim apparié (2pot vs combat-seul, même gear)", "conf": "haute", "type": "exécution",
                 "fix": "pré-pot à -1s (la pré-pot snapshot l'ouverture)",
                 "wa": "Pré-pot Reminder (compte à rebours pull)", "control": "joueur"})
if potion and prepot_only and potion.get("cost_no_combat_repot_pct") is not None:
    rows.append({"lever": "Pas de 2e potion (pré-pot seule, pas de re-pot combat)",
                 "scope": ", ".join(map(ctx.boss_fr, prepot_only)), "occ": len(prepot_only),
                 "cost_pct": round(potion["cost_no_combat_repot_pct"], 2), "base": "sim apparié (2pot vs pré-pot-seule)",
                 "conf": "haute", "type": "exécution", "fix": "re-pot en combat (~25s, dès le 1er CD potion dispo)",
                 "wa": "Pré-pot Reminder (rappel re-pot combat)", "control": "joueur"})

# (2) CHOIX DE SPEC — oracle ST patchwerk du sim (générique : specs du registre, pas de boss-list ni
#     de noms de spé codés en dur). RIGUEUR ANTI-INFLATION (esprit de l'original) : un « tu perds X% en
#     jouant la mauvaise spé » n'est défendable que si le sim ST le dit NETTEMENT (>1%) ET que les deux
#     sources de sim ne se CONTREDISENT pas. On n'inscrit JAMAIS le plus gros des deux chiffres : si elles
#     divergent de signe, on dégrade la confiance et on annote (variable discriminante non tranchée).
def _spec_token_match(tok, spec):
    """un token de clé spec_delta (ex 'aff','demo','destro') désigne-t-il la spé `spec` ?
    Tolère l'abréviation : préfixe de l'un dans l'autre (les clés legacy abrègent)."""
    t, s = tok.lower(), spec.lower()
    return s.startswith(t) or t.startswith(s)


def alt_delta_from_specdelta(sd, main):
    """meilleur delta_<alt>_vs_<main>_pct du spec_delta.json (source de l'original).
    Robuste aux tokens abrégés (delta_demo_vs_aff_pct vs spé 'demonology'/'affliction')."""
    if not sd or not main:
        return None, None
    specs_lower = [k.lower() for k in ctx.reg["specs"]]
    best = None
    for k, val in sd.items():
        if not (isinstance(val, (int, float)) and k.startswith("delta_") and k.endswith("_pct")):
            continue
        body = k[len("delta_"):-len("_pct")]
        if "_vs_" not in body:
            continue
        alt_tok, main_tok = body.split("_vs_", 1)
        if not _spec_token_match(main_tok, main):
            continue
        # résout le token alt vers le nom de spé complet du registre si possible
        alt_full = next((s for s in specs_lower if _spec_token_match(alt_tok, s)), alt_tok)
        if best is None or val > best[1]:
            best = (alt_full, val)
    return best if best else (None, None)


def alt_delta_from_simsum(ss, main):
    """meilleure alternative ST@1 cible vs spé jouée, depuis dps_by_spec_targets (source 'fraîche')."""
    st = (ss or {}).get("dps_by_spec_targets", {})
    if not st or not main:
        return None, None
    base_key = next((k for k in st if k.lower() == main.lower()), None)
    base = (st.get(base_key, {}) or {}).get("1") if base_key else None
    if not base:
        return None, None
    alts = {k: (d or {}).get("1") for k, d in st.items() if k != base_key and (d or {}).get("1")}
    if not alts:
        return None, None
    best_alt, best_dps = max(alts.items(), key=lambda kv: kv[1])
    return best_alt, (best_dps - base) / base * 100


spec_cost = None
if main_spec:
    sd_alt, sd_delta = alt_delta_from_specdelta(spec_delta, main_spec)
    ss_alt, ss_delta = alt_delta_from_simsum(sim_sum, main_spec)
    # source primaire = la plus fraîche disponible (sim_summary), sinon spec_delta (legacy)
    if ss_delta is not None:
        alt, delta, src = ss_alt, ss_delta, "sim_summary.json (ST@1)"
        cross = sd_delta
    elif sd_delta is not None:
        alt, delta, src = sd_alt, sd_delta, "spec_delta.json (legacy, possiblement STALE)"
        cross = None
    else:
        alt, delta, src, cross = None, None, None, None
    if alt and delta is not None and delta > 1:
        # cross-check de cohérence : les deux sources s'accordent-elles sur le SIGNE ?
        contradicted = cross is not None and cross <= 0
        conf = "basse" if (contradicted or "STALE" in (src or "")) else "moyenne"
        note_x = (f" ⚠ CONTRADICTION : l'autre sim donne {round(cross, 2)}% (≤0) — "
                  "ne pas conclure sans rafraîchir le sim" if contradicted else "")
        spec_cost = round(delta, 2)
        rows.append({
            "lever": f"Choix de spec ({main_spec.capitalize()}) vs {alt.capitalize()} (oracle sim ST)",
            "scope": "boss patchwerk où le sim ST favorise l'alternative (cleave/mobilité boss à nuancer)",
            "occ": None, "cost_pct": spec_cost,
            "base": f"sim ST patchwerk 1 cible, source={src} (BORNE — ne capte ni cleave/adds ni "
                    f"mobilité ; son gear){note_x}",
            "conf": conf, "type": "stratégie",
            "fix": f"tester {alt.capitalize()} sur les boss patchwerk ; "
                   f"{main_spec.capitalize()} peut rester reine en multidot/mécanique",
            "wa": "—", "control": "joueur"})

rows.sort(key=lambda r: -(r["cost_pct"] if r["cost_pct"] is not None else -1))

# total potion FIGHT-WEIGHTED (scopes se chevauchent : les boss à 0 pot sont un sous-ensemble — NE PAS sommer).
# Pondéré sur le NB DE BOSS du raid (N_BOSS), comme l'original (14).
potion_weighted = None
if potion:
    cnp = potion.get("cost_no_prepot_pct", 0) or 0
    crp = potion.get("cost_no_combat_repot_pct", 0) or 0
    potion_weighted = round((len(combat_only) * cnp + len(prepot_only) * crp) / N_BOSS, 2) if N_BOSS else None
ledger_total = potion_weighted  # coût récurrent moyen/combat des potions (levier sim n°1) ; spec à part (conditionnel boss)

# ============ DIAGNOSTIC : standing relatif vs top-20 (PAS un coût soustractif) ============
diag = {"opener": [], "uptime": [], "snapshot": None, "survie": None}

# ouverture : ratio open30 vs cohorte, SEULEMENT là où son raid lust au pull (levier individuel)
for kk, v in opener.items():
    if v.get("raid_lust_s") is None or v["raid_lust_s"] >= 15 or v.get("open_ratio") is None:
        continue
    if v["open_ratio"] >= 0.9:
        continue
    diag["opener"].append({"boss": v["boss"], "diff": v["diff"], "ratio": v["open_ratio"],
                           "jp": v["open30_jp"], "coh": v["open30_cohort_med"], "prepot": v["prepot"]})
diag["opener"].sort(key=lambda r: r["ratio"])

# uptime : points de déficit vs cohorte sur les DoT entretenus (noms = registre) ; flag availability (<85%)
for kk, v in beh.items():
    if kk == "_meta":
        continue
    f = found.get(kk)
    if not f or not f.get("spec"):
        continue
    worst = None
    for nm in DOT_NAMES:
        ju = v.get("jakpit_uptime", {}).get(nm)
        cu = v.get("cohort_uptime_med", {}).get(nm)
        if ju is None or cu is None:
            continue
        dpts = cu - ju
        if worst is None or dpts > worst["deficit_pts"]:
            worst = {"dot": nm, "jp": ju, "coh": cu, "deficit_pts": round(dpts, 1), "avail_limited": cu < 85}
    if worst and worst["deficit_pts"] >= 3:
        diag["uptime"].append({"boss": f["boss"], "diff": f["diff"], **worst})
diag["uptime"].sort(key=lambda r: -r["deficit_pts"])

# snapshot : compté UNIQUEMENT si la spé majoritaire snapshot (sinon N/A propre)
if main_spec and prcr.has_module(ctx.reg, main_spec, "snapshot_dot") and prcr.snapshot_cd(ctx.reg, main_spec):
    real_miss = sum(v.get("real_miss", 0) for k, v in snap.items() if k != "_meta")
    diag["snapshot"] = {"real_miss": real_miss,
                        "verdict": f"discipline snapshot : {real_miss} refresh mid-fight manqués hors execute "
                                   "(execute correctement zappé ; fenêtres incertaines exclues)"}
else:
    diag["snapshot"] = {"real_miss": None, "verdict": "spé sans snapshot DoT — N/A"}

# survie : déficit défensif vs cohorte — défensifs nommés via prcr.defensives(reg) (pas de coût inventé)
DEFENSIVES = prcr.defensives(ctx.reg)  # {id -> nom FR}
if survie and isinstance(survie, dict):
    dt = survie.get("deaths_total")
    diag["survie"] = {"deaths_total": dt, "defensives_known": list(DEFENSIVES.values()),
                      "note": "morts = levier potentiel n°1 (perte de tout le DPS résiduel) ; "
                              "vérifier l'usage des CD défensifs avant blâme — coût NON soustractif"}

out = {"player": ctx.player, "class": ctx.cls, "main_spec": main_spec,
       "ledger_rows": rows, "potion_weighted_pct": potion_weighted, "ledger_total_pct": ledger_total,
       "spec_cost_pct": spec_cost, "diagnostic": diag,
       "sim_ready": {"potion": bool(potion), "spec": bool(sim_sum or spec_delta)},
       "note": "Ledger = coûts sim exacts (défendables). Potions: scopes chevauchants → "
               "total=moyenne pondérée/combat sur N_BOSS. Diagnostic = standing vs top-20 (écart, pas coût)."}
json.dump(out, open(ctx.dig("ledger.json"), "w", encoding="utf-8"), ensure_ascii=False, indent=2)

print("=== LEDGER (coûts sim exacts) ===")
print(f"{'levier':42s} {'scope':30s} {'occ':>3s} {'coût%':>6s} {'conf':6s}")
for r in rows:
    cp = f"{r['cost_pct']:.2f}" if r["cost_pct"] is not None else "  —"
    occ = r["occ"] if r["occ"] is not None else "—"
    print(f"{r['lever'][:42]:42s} {r['scope'][:30]:30s} {str(occ):>3} {cp:>6} {r['conf']:6s}")
print(f"potion (moyenne pondérée/combat, scopes chevauchants) = {potion_weighted}%   "
      f"spec = {spec_cost}   sim prêt: {out['sim_ready']}")
print("\n=== DIAGNOSTIC ouverture (ratio open30 vs top-20, lust-pull présent) ===")
for r in diag["opener"]:
    print(f"  {ctx.boss_fr(r['boss']):22s} {r['diff']:3s} {r['ratio']:.2f}× "
          f"({(r['jp'] or 0)//1000}k vs {(r['coh'] or 0)//1000}k) pré-pot={r['prepot']}")
print("=== DIAGNOSTIC uptime (déficit pts vs top-20 ; avail=boss availability-limité) ===")
for r in diag["uptime"]:
    print(f"  {ctx.boss_fr(r['boss']):22s} {r['diff']:3s} {r['dot']:14s} {r['jp']:.1f}% vs {r['coh']:.1f}% "
          f"(−{r['deficit_pts']}pts){' avail' if r['avail_limited'] else ''}")
print(f"=== snapshot: {diag['snapshot']['verdict']}")
if diag["survie"]:
    print(f"=== survie: morts={diag['survie']['deaths_total']} · défensifs connus={diag['survie']['defensives_known']}")
print(f"\nledger.json écrit · {len(rows)} fuites chiffrées · main_spec={main_spec}")
