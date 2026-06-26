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

## Fan-out (Claude orchestre via le Workflow — agents Opus effort:max)
1. **14 dossiers en parallèle** : 1 agent par boss, reçoit `dossier_prompt.md` rempli avec
   (a) les digests filtrés sur ce boss, (b) les mécaniques du boss (`soo_encounter_spec.md`),
   (c) l'APL ground-truth de la spé jouée. Chaque agent lancé en **Opus 4.8 `effort:max` via le
   Workflow** (`agent(p,{model:'opus',effort:'max'})`), briefé exhaustif.
2. **N sections en parallèle** : 1 agent par section active (registre `section_modules` de la spé
   principale × primitives présentes). Reçoit `section_prompt.md` + le sous-ensemble de digests pertinent.
3. **phases_v2 + page_copy** : assemblés depuis phases.json/timeline.json/ledger.json + les sorties.
4. **Re-dérivation des headlines par Claude lui-même** (invariant B6 : ne pas faire confiance au
   sous-agent sur le chiffre-phare — le recalculer du brut).

> **EFFORT = mécanique, pas cosmétique** : le `effort:max` doit venir de l'appel `agent()` **du
> Workflow**. L'outil **Agent** simple n'a **aucun** paramètre `effort` — écrire « effort MAX » dans le
> texte du prompt ne change rien (purement cosmétique). C'est l'appel `agent()` du Workflow qui porte
> le `effort`.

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

## Contrat de PROFONDEUR (chaque constat : cause → coût → solution)
Le v1 de la session de référence a été **rejeté pour superficialité** ; **décrire sans analyser est
INTERDIT**. CHAQUE constat doit porter les trois étages :
- **(a) CAUSE** identifiée et **tracée event-par-event** (cf. A1) — jamais théorisée.
- **(b) COÛT chiffré** : le **gain PAR-COUP déterministe** (pas une moyenne floue ; cf. C micro-gestion).
- **(c) SOLUTION concrète, actionnable** : quel bouton, quel timing, quel placement — et le gain attendu.

Un constat **sans solution = supprimé**. La **forme** compte autant que le fond : prose **développée et
structurée** (sous-titres, listes, **gras sur le levier**), JAMAIS un mur de texte tassé façon « SMS »
(les drivers par-phase sont des blocs structurés, pas une ligne unique).

## Scrub du vocabulaire interne (avant render)
Le renderer saute déjà les clés privées (`sources`/`caveats`/`verifie`, cf. E). Mais les agents
continuent d'écrire des **noms de tables bruts** (`jp_*`, `deep_*`, `tp_specdist`, `phases_v2`…) dans les
**champs NARRATIFS rendus** (`forces`, `preuve`, `ic`, `effet_sur_dps`, `body_md`). Un **script de scrub
token→phrase FR** doit donc passer **AVANT render** : il traduit ces tokens en langage joueur (p. ex.
« digests » → « données », « oracle » → « pool du top-20 ») **sans toucher** `sources`/`caveats`.
Règle : **renderer-skip + scrub = HTML à 0 vocab interne**.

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
- **I magnitude (tooltip, pas d'invention)** : citer la valeur **tooltip Wowhead** ; JAMAIS inventer le
  scaling d'une autre difficulté (p. ex. « Normal »), JAMAIS attribuer un nombre inventé à Wowhead,
  préserver la structure « **per stack** ». Ancrer les dégâts subis sur les **overkills `jp_death`
  (exacts)**. (Ex. faux rejeté : « Superheated 75k/s × 50 » / « 24 150/s en Normal » alors que Wowhead
  = **50 000 Feu/stack, jusqu'à 20**.)
- **J gear compté sur TOUS les kills** : compter CHAQUE pièce / gemme / enchant / bijou / set sur
  **tous** les CombatantInfo (`jp_combatant ⋈ jp_kill`), **pas** le seul best-kill (le gear ÉVOLUE sur N
  reports). Le levier est presque toujours la **CONSTANCE** (verrouiller chaque pull le set BiS **déjà
  possédé**), pas « va looter ». Brut > référence. (La section **gear est la plus exposée au slop** —
  l'agent y empile des affirmations confiantes mais fausses : redoubler de vérif.)
- **K résumé ≡ détail** : le **résumé / headline** doit se **réconcilier** avec la section détaillée —
  aucun chiffre de synthèse ne doit contredire le corps.
- **L labels cohérents cross-section** : les **labels gear ↔ stats** (et autres renvois inter-sections)
  doivent désigner la même chose partout — pas de bijou/stat nommé différemment d'une section à l'autre.
- **M potion / pré-pot (règle de fer)** : 2 pots/combat possibles ; le **pré-pot (−1 s) est INVISIBLE
  en cast**. INTERDIT d'écrire « pas de pré-pot / use au pull / 1 pot / double-pote déjà fait / 2 casts =
  pré-pot + combat ». Pré-pot **sans buff de timing = NON CONCLUSIF** → créditer l'usage potion, point.
- **N survie par-mécanique** : classer le **sort tueur** (`jp_death`) puis proposer le levier qui
  **contre vraiment** la méca — SOL → MOUVEMENT/repli ; DEBUFF → DISPEL ; melee frontal → dévier ;
  PBAoE → −30 % ; raid-wide → mitigation/heal. Détermination/Deterrence MoP = **−30 % toutes écoles**
  (PAS une immunité, n'annule rien) ; Feindre la mort = drop menace **≠ mitigation**. Vérifier que le
  défensif contre VRAIMENT la méca ; jamais de CD générique « au hasard ».

## Gate de sortie (avant build_cr / deploy)
`verify.py` (re-dérivation + canaries) puis l'agent `wow-cr-verifier` (advisory, NO-GO si BLOCKER).
Voir docs/PIPELINE.md §Vérification.
