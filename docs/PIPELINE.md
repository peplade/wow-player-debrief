# Player-CR — pipeline reproductible de compte-rendu theorycraft joueur (toutes classes)

Reproduit le CR deep par-joueur (type « Jakpit ») à partir d'**un ou plusieurs reports
WarcraftLogs**, pour **n'importe quelle classe/spec** MoP Classic. Généralisé depuis
`jakpit-warlock/` (warlock-only) — la donnée class-spé est isolée dans un **registre** ;
tout le reste est class-agnostic.

## Approche : hybride (déterministe + IA + vérification adversariale)
- **Déterministe** (scripts) : extraction WCL → SQLite → digests de FAITS (chiffres re-vérifiables).
- **IA** (agents templatés) : les faits → prose d'analyse (dossiers/sections), invariants intégrés.
- **Vérification** (gates) : re-dérivation + canaries + `wow-cr-verifier` (NO-GO si BLOCKER).
> Reproductibilité : mêmes reports + mêmes digests + mêmes templates + mêmes gates. Le FOND
> (chiffres, mécaniques) est déterministe et re-vérifiable ; seule la formulation varie.

## Arborescence
```
wow-player-debrief/
├── engine/        scripts class-agnostic (prcr.py = lib commune) + wcl.py + schema.sql (vendorés)
├── registry/      classes/<class>.json (LA donnée class-spé) + raid/soo.json + raid/soo_burst.json
├── templates/     CONTENT_RECIPE.md + dossier_prompt.md + section_prompt.md + page_copy.schema.json
├── agents/        wow-cr-verifier.md (le reviewer adversarial)
├── sim/           wowsimgen/main.go (sim générique Go, OPTIONNEL — cf docs/SIM_SETUP.md)
└── docs/          PIPELINE.md (ce fichier) + PORTING.md + SIM_SETUP.md
workdirs/<player>-<class>/   workdir par-run (raid.db, coverage.json, digests/, pages/index.html)
```
Le binaire Go générique est **optionnel** : `sim/wowsimgen/main.go` se build dans un checkout
wowsims/mop (cf `docs/SIM_SETUP.md`). Absent → l'étage sim se saute proprement.

## Prérequis
- Creds WCL : `.env` à la racine du repo (`WCL_CLIENT_ID`/`SECRET`) — `cp .env.example .env`, auto-chargé.
- Python 3.9+ stdlib only (`wcl.py` + `schema.sql` vendorés ; zéro pip).
- *(optionnel)* Go ≥1.25 + un checkout wowsims/mop pour le sim corroborant — cf `docs/SIM_SETUP.md`.

## Lancer
```sh
cd engine
# backbone déterministe complet (data → digests → sim) :
python3 run.py --player <Nom> --realm <slug> --region eu --class <classe> [--reports A,B,C]
# puis : génération du CONTENU (étape IA, voir templates/CONTENT_RECIPE.md)
# puis : build_cr + verify (gate) + héberger pages/index.html (hors-scope)
```
`run.py` options : `--from/--to <étage>`, `--only <csv>`, `--skip-wcl`. Idempotent (cache `wcl_raw`
+ `be.done`) → relancer reprend où ça s'est arrêté. Tout étage en échec STOPPE (Invariant 0).

## Le DAG (étages canoniques)
| # | étage | type | entrée → sortie |
|---|-------|------|-----------------|
| 1 | `scout` | WCL | reports/joueur → `coverage.json` (manifest 14 boss, dédup multi-loggers, HM/NM par-joueur) |
| 2 | `extract` | WCL | coverage → `jp_*` (casts/dmg/auras/morts/pets/phases/graph/CombatantInfo) |
| 3 | `top20` | WCL | rankings → `tp_*` + **oracle spé** (`tp_specdist`) + bandes percentiles (`tp_rank`) |
| 4 | `percentiles` | WCL | → `percentiles.json` (paliers du joueur vs population) |
| 5 | `analyze`(1-4) | db→dig | `jp_*`/`tp_*` → `foundation.json` + `behavior.json` (uptime/snapshot/downtime) |
| 6 | `segment` | db→dig | → `phases.json` (segments, DPS/gap par phase, key casts) |
| 7 | `opener` | db→dig | → `opener.json` (burst kind par-boss, pré-pot, régime d'ouverture) |
| 8 | `snapshot_check/validate` | db→dig | → `snapshot_*` (si spé à snapshot, sinon N/A propre) |
| 9 | `timeline` | db→dig | → `timeline.json` |
| 10 | `ledger` | db→dig | → `ledger.json` (fuites + verdicts, rubrique coût/IC/type/WA) |
| 11 | `sim_driver` | sim | CI réelle → `wowsimgen` par spé → `sim_summary.json` (DPS + EP) + `gear_sim.json` |
| — | **CONTENU** | **IA** | digests → `dossier_*`×14 + `section_*` + `phases_v2.json` + `page_copy.json` |
| 12 | `build_cr` | rendu | digests → `pages/index.html` |
| 13 | `verify` | gate | re-dérivation + canaries → PASS/NO-GO |
| 14 | (héberger) | — | `pages/index.html` = site statique autonome → héberge où tu veux (hors-scope du repo) |

## Le registre (porter une classe = 1 fichier)
`registry/classes/<class>.json` : par spé — `sig` (inférence spé, specID=0 MoP), `dots`, `keycast`,
`snap_hint`, `section_modules`, `radar_axes`, `ground_truth` (APL SimC/Hekili/wowsims), bloc `sim`
(spec_key oneof, class_options, race, talents/glyphs canon, apl_default, ep_ref_stat, conso, caps).
**Sourcing anti-hallucination** : chaque ID croisé ≥2 autorités (wowsims Go n°1 + SimC + Hekili) ou
laissé `null`. Détail : `registry/SCHEMA.md`. Modules conditionnés = (rôle) × (primitives du boss).

## Le sim générique (le point dur résolu)
`wowsimgen` (Go) sim n'importe laquelle des 34 specs : le oneof de spec est posé par **protojson**
(`{"<specKey>":{...}}`, clé du registre) — zéro switch Go. Gear réel du joueur (CombatantInfo WCL)
→ `sim_driver.gearconv` (ordre 16-slots, l'arme chasseur = mainhand, pas d'offhand). talents/glyphs =
CANON du registre. 3 modes : `dps` / `weights` (EP) / `stats`. **Reforge** : WCL ne l'expose pas ;
option `bonusStats` = stats réelles (CI) − sim-brut, ou heuristique cap→meilleur-EP (table
`core.ReforgeStatsByID` dispo). **Le sim CORROBORE — l'arbitre du choix de spé est le top-20 réel (B7).**
*Parité validée* : `wowsimgen` reproduit `warlocksim` (warlock aff 280 513 vs 280 558, écart 0,016 %).

## Invariants (épine dorsale qualité — intégrés templates + gates)
Voir `templates/CONTENT_RECIPE.md`. Les durs : **A1** cause méca tracée event-par-event (jamais
théorisée, 100 % ou « NON CONCLUSIF ») ; **A3/A5** cross-check classification (wowhead+count) ; **A8**
pas de tautologie ; **A9** valider les 2 côtés ; **B2** exhaustif/zéro cap silencieux ; **B7** top-20
arbitre ; **C** ton positif, zéro flatterie, micro-gestion = gain par-coup, pas de section inventée,
français, pas d'EP-sur-gear ; **E** pas de prepull-detector, pas de méthodo dans le livrable,
`sources`/`caveats` privés.

## Les 3 gates (anti-lazy)
1. **Complétude** (avant analyse) : `coverage.json` + invariants de balance (`found==extracted==
   analyzed==rendered`, 14 boss==14 cartes). 2. **Profondeur adversariale** (avant build) : provenance
   par chiffre + rubrique par section + critique loop-until-dry. 3. **Re-dérivation** (avant deploy) :
   `verify.py` (panel recalcule, schéma de preuve forcé, **canary claims**) + `wow-cr-verifier`
   (advisory, NO-GO si BLOCKER). Aucun déploiement avec un BLOCKER.

## Déploiement (hors-scope du repo)
Le pipeline produit `pages/index.html` — un site statique autonome. **L'hébergement est à toi**
(copie le fichier où tu veux : S3, nginx, GitHub Pages, partage local…). La page porte `noindex`
par défaut ; un CR joueur reste une donnée sensible — ne la publie pas sans l'accord du joueur concerné.

## Étendre à une nouvelle classe
1. `registry/classes/<class>.json` (sourcer IDs ≥2 autorités). 2. `find_player.py --class <Class>`
   pour un test. 3. `run.py` backbone. 4. contenu (templates). 5. `build_cr` + `verify`. 6. héberger (hors-scope).
Aucun script à modifier — seul le registre s'ajoute.

## Statut de validation
- ✅ Backbone déterministe (scout → … → ledger) class-agnostic, **validé bout-en-bout sur un
  chasseur HM SoO** (14/14 boss, benchmark top-20, deux gates GO).
- ✅ `wowsimgen` + `sim_driver` : sim générique 34 specs validé (parité warlock + 3 specs chasseur).
- ✅ Registre warlock + hunter (BM/MM/SV, IDs sourcés ≥2 autorités). ✅ Renderer généralisé.
- ⏳ 9 classes restantes à porter (registre seul — cf `docs/PORTING.md`).
```
