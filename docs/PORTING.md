# Porter une nouvelle classe (= 1 fichier)

Toute la connaissance class-spécifique vit dans **un seul fichier** :
`registry/classes/<class>.json`. Le moteur (`engine/*.py`) ne contient **aucun**
spell-ID ni nom de spé en dur — il lit le registre. Porter une classe est donc
de la **saisie de données contre un schéma**, jamais une modif de code.

Contrat champ-par-champ : **`registry/SCHEMA.md`** (à lire d'abord). Ce guide
décrit la *méthode* ; le schéma décrit la *forme*.

## Principe anti-hallucination (non négociable)

**Chaque spell-ID est sourcé sur ≥ 2 autorités, sinon laissé `null`.** Jamais un
ID « de mémoire ». Les autorités MoP Classic, par ordre de confiance :

1. **wowsims/mop** (n°1) — `sim/<class>/*.go` (`core.ActionID{SpellID: …}`) et
   `ui/<class>/<spec>/{presets.ts, apls/*.apl.json}` (talents/glyphs/options/race
   canon + spellIDs d'APL). C'est un moteur indépendant → corroboration forte.
2. **SimC** (branche `mop`) — `engine/class_modules/sc_<class>.cpp` +
   `profiles/Tier16{N,H}/…` (référence theorycraft canonique).
3. **Hekili** (MoP) — `MistsOfPandaria/Priorities/<Class><Spec>.simc`
   (action lists au format SimC, couverture large).

Un ID présent chez wowsims **et** SimC (ou Hekili) → fiable. Présent nulle part
de sourçable → `null` (le moteur dégrade proprement), jamais inventé.

## Étapes

1. **Slug & squelette.** Crée `registry/classes/<class>.json` (slug minuscule, ex
   `mage`). Copie la structure d'un fichier existant (`hunter.json` = le plus
   complet, 3 specs DPS) et vide les valeurs.

2. **Bloc classe** : `class`, `wcl_class_name` (le `className` WCL exact, ex
   `Mage`), `ep_primary_stat`, `has_pets`, `potions_in_combat`, `lust_ids`,
   `defensives`. Clés-commentaire `_*` autorisées (le moteur les ignore).

3. **Par spé** (`specs.<spec>`) :
   - `wcl_spec_name`, `role`, `resource`.
   - `sig` — 3-4 casts **distinctifs** de la spé (sert à inférer la spé : le
     specID WCL vaut 0 en MoP). Choisis des sorts qu'une seule spé lance.
   - `dots` — `{id: {name, dur_ms, snapshots, snapshot_core?}}` (DoT entretenus).
   - `keycast` — boutons de rotation suivis (`{id: nom court}`).
   - `snap_hint` + `snapshot_cd` — buff(s) de snapshot type Dark Soul (ou `null`).
   - `execute` — `{id, hp_pct}` de la phase d'exécution (ou `null`).
   - `section_modules` — les sections à générer pour cette spé (cf liste dans
     SCHEMA : `spec/gear/haste/ouvertures/pets/survie/fuites/snapshot_dot/
     resource_overcap/procs`). Conditionne le contenu.
   - `radar_axes`, `ground_truth` (pointeurs APL SimC/Hekili/wowsims, doc seule).
   - **Bloc `sim`** (le seul qui pilote le simulateur générique) :
     - `class_enum` — l'enum proto `Class` (ex `ClassMage`). Voir
       `proto/common.proto` de wowsims/mop.
     - `spec_key` — **la clé du `oneof` de spec en protojson**, en
       lowerCamelCase (ex `fireMage`, `beastMasteryHunter`). Voir le `oneof` de
       `PlayerOptions` dans `proto/api.proto` (le champ `arcane_mage` → clé
       protojson `arcaneMage`). C'est ce qui fait que `wowsimgen` simule
       n'importe quelle spé **sans switch Go**.
     - `wowsims_spec_dir` — `<class>/<spec>` (ex `mage/fire`), pour trouver
       `ui/<dir>/apls`.
     - `class_options` (les options proto de la spé en JSON), `race`,
       `default_talents` (string de chiffres, ex `211221`), `glyphs`,
       `apl_default` (nom du fichier APL **sans** extension), `apl_multi`,
       `ep_ref_stat`, `stats_to_weigh`, `consumables`, `distance`, `iterations`.
   - `wh_ids` (optionnel) — allowlist d'IDs Wowhead pour les liens cliquables ;
     `null` si non fourni (le rendu dégrade).

4. **Sanity** :
   ```bash
   python3 -c "import json; json.load(open('registry/classes/<class>.json'))"   # JSON valide
   cd engine && python3 prcr.py --player Test --realm x --class <class>          # registre se charge
   ```
   La 2ᵉ commande imprime les specs, le nombre de signatures, les IDs lust/snap,
   le raid — sans creds. Si ça plante, le registre est mal formé.

5. **Trouver un cobaye public** pour le run de bout-en-bout :
   ```bash
   python3 find_player.py --class <ClassName> --boss "Iron Juggernaut" --diff 4
   ```

6. **Run complet** : `run.py` (backbone) → contenu (templates) → `build_cr` →
   `verify.py` → `wow-cr-verifier`. (Cf `SKILL.md`.)

7. *(optionnel)* **Parité sim** : si tu as câblé le sim (`docs/SIM_SETUP.md`),
   compare le DPS `wowsimgen` au sim de référence wowsims pour la spé — un écart
   < 0,1 % valide le bloc `sim`.

## Couverture cible

MoP Classic = **11 classes / 34 specs**. Le moteur simule déjà les 34 (la spé
est posée par protojson, pas par du code). Fait : warlock, hunter. **Les PR de
nouvelles classes sont les bienvenues** — un fichier, sourcé proprement.
