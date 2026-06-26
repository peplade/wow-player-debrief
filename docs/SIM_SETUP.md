# Câbler le simulateur (optionnel)

Le sim est **optionnel et corroborant**. Sans lui, le pipeline tourne et rend
tout ; l'étape sim se saute proprement (un `sim_summary.json` marqué `skipped`).
**L'arbitre du choix de spé reste le top-20 réel** (`tp_specdist`, invariant B7) —
le sim ne fait que confirmer, sur le gear exact du joueur, le DPS et les poids de
stats. (Le reforge n'étant pas exposé par WCL, un sim non-reforgé est de toute
façon un appui, pas une vérité.)

À câbler seulement si tu veux cette corroboration chiffrée.

## Ce qu'il faut

- **Go ≥ 1.25** + `protoc` (le build wowsims régénère le proto).
- Un checkout de **[wowsims/mop](https://github.com/wowsims/mop)** (le moteur de
  sim, open-source).

## Étapes

```bash
# 1. récupérer le moteur wowsims
git clone https://github.com/wowsims/mop ~/wowsims-mop
cd ~/wowsims-mop && make proto        # génère le proto Go/TS (une fois)

# 2. déposer le binaire générique de CE repo dans le checkout wowsims
SKILL=~/.claude/skills/wow-player-debrief        # ajuster si cloné ailleurs
mkdir -p cmd/wowsimgen
cp "$SKILL/sim/wowsimgen/main.go" cmd/wowsimgen/main.go

# 3. builder
go build -tags with_db -o /tmp/wowsimgen ./cmd/wowsimgen

# 4. pointer le pipeline dessus
export WOWSIMGEN=/tmp/wowsimgen          # chemin du binaire
export WOWSIMS_DIR=~/wowsims-mop         # cwd pour charger ui/<spec>/apls
```

Ensuite `run.py` (ou `sim_driver.py`) détecte le binaire et produit, par spé
candidate, le DPS et les poids EP sur le gear réel du joueur (CombatantInfo WCL)
dans `digests/sim_summary.json`.

## Comment ça marche (zéro switch Go)

`sim/wowsimgen/main.go` (≈ 230 lignes) n'importe **que** des packages upstream
(`github.com/wowsims/mop/sim`, `.../sim/core`, `.../sim/core/proto`). Il attache
la spé via **protojson** : `{"<specKey>": <specOptions>}` (ex `beastMasteryHunter`),
clé prise dans le bloc `sim.spec_key` du registre — d'où la couverture des **34
specs** sans une seule branche `switch`. Modes : `dps` / `weights` (EP) / `stats`.

> Il devrait builder contre un wowsims/mop **upstream** propre (imports upstream
> uniquement). Si le build casse sur un symbole, l'API wowsims a probablement
> bougé depuis 2026-06 — ouvre une issue avec l'erreur.

## Vérifier

```bash
WOWSIMGEN=/tmp/wowsimgen WOWSIMS_DIR=~/wowsims-mop \
  python3 engine/sim_driver.py --player <Name> --realm <slug> --class <class>
cat workdirs/<player>-<class>/digests/sim_summary.json    # specs avec dps + ep
```
Parité attendue : `wowsimgen` reproduit le sim de référence wowsims de la spé
(ex warlock Affliction : 280 513 vs 280 558, écart 0,016 %).
