# Couche CONTENU — recette reproductible (étape IA du pipeline Player-CR)

Le backbone déterministe (`run.py`) produit les **faits** (digests chiffrés : foundation, behavior,
phases, opener, ledger, sim_summary, percentiles, top20/oracle, timeline). La couche CONTENU
transforme ces faits en **prose d'analyse** (dossiers par-boss + sections + phases_v2 + page_copy),
via des agents IA **fan-out** (un par boss / par section), orchestrés par Claude.

> Ce n'est PAS un script (la synthèse est de l'IA). C'est un protocole : templates + invariants +
> contrôle qualité. La reproductibilité vient de : (1) mêmes digests en entrée, (2) mêmes templates,
> (3) mêmes gates de vérification en sortie. Le fond (chiffres, mécaniques) est déterministe et
> re-vérifiable ; seule la formulation varie.

## Ce que la couche produit (les digests lus par build_cr)
- `dossier_<slug>.json` × 14 (un par boss) — template `dossier_prompt.md`
- `section_<x>.json` (spec, gear, stats/haste, ouvertures, [pets], survie, fuites) — `section_prompt.md`
- `phases_v2.json` — assembleur (standing + cartes phase + leaks[3] + strengths + narratifs)
- `page_copy.json` — intros éditoriales par section (externalisées du renderer)

## Fan-out (Claude orchestre via l'outil Agent)
1. **14 dossiers en parallèle** : 1 agent par boss, reçoit `dossier_prompt.md` rempli avec
   (a) les digests filtrés sur ce boss, (b) les mécaniques du boss (`soo_encounter_spec.md`),
   (c) l'APL ground-truth de la spé jouée. Chaque agent effort MAX, briefé exhaustif.
2. **N sections en parallèle** : 1 agent par section active (registre `section_modules` de la spé
   principale × primitives présentes). Reçoit `section_prompt.md` + le sous-ensemble de digests pertinent.
3. **phases_v2 + page_copy** : assemblés depuis phases.json/timeline.json/ledger.json + les sorties.
4. **Re-dérivation des headlines par Claude lui-même** (invariant B6 : ne pas faire confiance au
   sous-agent sur le chiffre-phare — le recalculer du brut).

## Mapping digest → section (quel fait nourrit quoi)
| Section        | Digests sources                                              | Module conditionnel |
|----------------|-------------------------------------------------------------|---------------------|
| Synthèse/hero  | sim_summary, percentiles, foundation, radar (behavior)       | universel |
| Standing 14    | phases_v2.standing (← foundation + percentiles + top20)      | universel |
| Phase-par-phase| phases_v2.bosses + timeline + phases.json                    | universel |
| Fuites         | ledger.json (verdicts) + phases_v2.leaks                     | universel |
| Ouvertures     | opener.json                                                  | universel |
| Pets           | jp_petdmg (extract) + foundation                            | `has_pets` |
| Survie         | jp_death + defensives (registre) + ledger survie             | universel (levier #1) |
| Gear           | sim_summary (EP, trinkets), gear_sim                         | universel |
| Stats/Hâte     | sim_summary (poids EP, breakpoints), behavior               | selon ressource/snapshot |
| Spec           | top20 oracle (tp_specdist) + sim_summary (DPS/spec)          | si ≥2 specs viables |
| Paliers        | percentiles.json                                            | universel |
| Dossiers       | tous (par boss)                                             | universel |

## Invariants OBLIGATOIRES (intégrés aux templates, vérifiés au gate)
- **A1 cause méca = event-par-event** : toute cause d'un stack/proc/mort tracée sur les events
  (`jp_aura`, deep_*), jamais théorisée. 100 % des occurrences ou « NON CONCLUSIF ».
- **A3/A5 cross-check** : classification de mécanique = wowhead `spell=<id>` + comptage log, AVANT d'écrire.
- **A8 pas de tautologie** ; **A9 valider les 2 côtés** d'une comparaison (réel vs sim validé).
- **B2 Invariant 0** : exhaustif (14/14, 20/20) ou `N/total — NON CONCLUSIF` ; zéro cap silencieux.
- **B7 le top-20 réel est l'arbitre** du choix de spé (le sim corrobore, ne tranche pas).
- **C ton positif** (jamais « ce que tu joues mal »), zéro flatterie (positif = chiffre), français,
  pas de section inventée (data log only), micro-gestion = gain PAR-COUP déterministe (pas moyenne),
  pas d'EP-sur-gear, jamais inscrire la correction d'une erreur de l'IA.
- **E anti-patterns** : pas de détecteur prepull ; pas de méthodo dans les titres/corps ;
  `sources`/`caveats` JAMAIS rendus (privés).

## Gate de sortie (avant build_cr / deploy)
`verify.py` (re-dérivation + canaries) puis l'agent `wow-cr-verifier` (advisory, NO-GO si BLOCKER).
Voir docs/PIPELINE.md §Vérification.
