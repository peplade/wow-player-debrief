# Registre class/spec — schéma (moteur Player-CR générique)

Le registre est la **seule** donnée class-spécifique du pipeline. Tous les scripts déterministes
(`extract`, `top20`, `analyze`, `segment`, `opener`, `snapshot`, `ledger`, `sim_driver`) et le
renderer (`build_cr`) lisent ce registre ; aucun spell-ID ni nom de spé n'est codé en dur ailleurs.

Porter une classe = remplir **un** fichier `registry/classes/<class>.json`. Rien d'autre à toucher.

## Sourcing (anti-hallucination, invariant A1/A13)

Chaque ID du registre DOIT être sourcé d'une autorité, JAMAIS de mémoire :
- **wowsims-mop** `wowsims-mop/` (sim Go — oracle mécanique, grep `items_mop.go`, APL `ui/<class>/<spec>/apls/`)
- **SimC** `simc/engine/class_modules/sc_<class>.cpp` (référence canonique)
- **Hekili** `addons/Hekili/MistsOfPandaria/Priorities/<Class><Spec>.simc` (couverture max)
- **Wowhead MoP-Classic** `wowhead.com/mop-classic/spell=<id>` (vérif nom/effet)

Croiser ≥2 sources par ID. Un ID non sourçable = laissé `null` + noté, jamais inventé.

## Fichier `registry/classes/<class>.json`

```jsonc
{
  "class": "hunter",                 // slug minuscule
  "wcl_class_name": "Hunter",        // EXACT pour worldData…characterRankings(className) et characterData
  "ep_primary_stat": "agility",      // stat maître pour les poids EP (intellect|agility|strength)
  "has_pets": true,                  // active le module "pets"
  "potions_in_combat": [76089],      // potion DPS in-combat (1 seule autorisée, invariant A13) — Virmen's Bite (agi)
  "lust_ids": [2825,32182,80353,90355,160452],  // Bloodlust/Hero/TimeWarp/Ancient Hyst/Netherwinds — universels (pister sur le joueur)
  "defensives": {                    // CD défensifs persos (module survie) — id -> nom FR
    "19263": "Détermination du roi",
    "...": "..."
  },
  "specs": {
    "<spec>": {
      "wcl_spec_name": "BeastMastery",   // EXACT pour characterRankings(specName) ; cohorte oracle = sans specName
      "role": "dps",                     // dps|tank|heal — pilote les modules (rôle × primitives boss)
      "resource": "focus",               // ressource 2nde (overcap) : focus|energy|combo|chi|shards|runes|eclipse|holy_power|rage
      "sig": {                           // SIGNATURES de casts pour inférer la spé (specID=0 en MoP) — ids DISTINCTIFS
        "19574": "Bestial Wrath", "34026": "Kill Command", "...": "..."
      },
      "dots": {                          // DoT entretenus (uptime, snapshot) — id -> {name, dur_ms (base MoP), snapshots(bool)}
        "1978": {"name": "Serpent Sting", "dur_ms": 15000, "snapshots": false}
      },
      "keycast": {                       // boutons de rotation suivis (timeline, fenêtres, gaps) — id -> nom court
        "3044": "Arcane Shot", "53351": "Kill Shot", "...": "..."
      },
      "snap_hint": {                     // buffs burst/snapshot persos à pister (en plus des lust_ids/potions) — id -> nom
        "19574": "Bestial Wrath", "3045": "Rapid Fire"
      },
      "snapshot_cd": null,               // l'ID pivot du snapshot DoT (ex Dark Soul aff) si la spé snapshot, sinon null
      "execute": {"id": 53351, "hp_pct": 20},  // sort d'exécution + seuil PV, ou null
      "section_modules": [               // sections du CR à générer pour CETTE spé (rôle × ce que la spé a)
        "spec","gear","stats","ouvertures","pets","survie","fuites","resource_overcap","procs"
      ],
      "radar_axes": [                    // 5 axes du radar — métriques CALCULABLES universelles (mêmes pour toute spé, pas devinées) ; cf. note ci-dessous
        {"label":"Sustain ST","metric":"best_patchwerk_dps/ceil_st"},
        {"label":"Standing WCL","metric":"wcl_percentile_mean"},
        {"label":"Ouverture","metric":"opener_open30_ratio"},
        {"label":"Engagement","metric":"engagement_ratio"},
        {"label":"Survie","metric":"survie_score"}
      ],
      "ground_truth": {                  // chemins d'APL canoniques (validation rotation vs joueur)
        "simc": "simc/engine/class_modules/sc_hunter.cpp",
        "simc_profile": "simc/profiles/Tier16N/Hunter_Beast_Mastery_T16N.simc",
        "hekili": "addons/Hekili/MistsOfPandaria/Priorities/HunterBeastMastery.simc",
        "wowsims_apl": "wowsims-mop/ui/hunter/beast_mastery/apls/"
      },
      "sim": {                           // pilotage wowsims (cf sim_driver) — REMPLI depuis l'inventaire C
        "wowsims_spec_dir": "hunter/beast_mastery",  // ui/<dir>
        "race": "Orc",                   // race par défaut du profil sim
        "iterations": 10000,
        "default_talents": null,         // string talents si pas extrait du joueur
        "ep_stats": ["agility","critSpell?","haste","mastery"]  // stats à peser
      },
      "wh_ids": {                        // allowlist wowhead pour le linkifier (sorts/trinkets/T16 de la spé) — id -> [kind,nom,whid?]
        "53351": ["spell","Tir mortel"]
      }
    }
  }
}
```

## Axes du radar (`radar_axes`) — 5 métriques universelles **calculables**

Les `radar_axes` ne sont ni des valeurs devinées ni des labels libres : ce sont **5 métriques
dérivées, identiques pour toute spé et tout joueur**, chacune calculée par le renderer (`build_cr`)
depuis les digests génériques. Un axe dont la métrique n'est **pas calculable** depuis ces digests
produit un **radar vide** — c'est ce qui arrivait avec les anciens axes `uptime_ratio:<DoT>`,
`cd_align_ratio` et `active_time_ratio` (non dérivables de façon générique : `uptime_ratio` n'a de
sens que pour une spé à DoT, BM n'en a pas ; `cd_align` et `active_time` n'existaient pas dans les
digests). Ils sont **remplacés** par les 5 axes canoniques ci-dessous — toute spé reprend ces mêmes
métriques, **on n'invente pas d'axe spé-spécifique** :
- **Sustain ST** — `best_patchwerk_dps/ceil_st` : DPS mono-cible (sim) ÷ plafond ST.
- **Standing WCL** — `wcl_percentile_mean` : moyenne des percentiles WCL (`_wcl_percentile_mean`).
- **Ouverture** — `opener_open30_ratio` : ratio d'ouverture issu d'`opener.json` (`_opener_open30_ratio`).
- **Engagement** — `engagement_ratio` : comportement de downtime / temps actif (`_engagement_ratio`).
- **Survie** — `survie_score` : morts par kill — **surface la faiblesse n°1** (`_survie_score`).

## Données gear/équipement — comptées sur TOUS les `CombatantInfo`

Toute donnée d'équipement consommée par les modules `gear`/`stats`/`procs` (pièce, gemme, enchant,
bijou, set de tier) se compte sur **l'ensemble des `CombatantInfo`** (`jp_combatant ⋈ jp_kill`),
**jamais** sur le seul best-kill : le gear **évolue sur N reports**, et le levier est presque
toujours la **constance** (verrouiller chaque pull le set BiS déjà possédé), pas « va looter ».

## Fichier `registry/raid/soo.json`

Données de RAID (couplées au raid, pas à la classe) : ordre des 14 boss, clé EN canonique
(utilisée partout : coverage, db, digests), nom FR (rendu), pointeur encounter-spec.
`encounterID` est résolu **au runtime** (`top20.enc_id(code,fid)`), pas stocké ici.
La difficulté HM/NM est **par-joueur** (issue de `coverage.json`), pas fixée ici.

## Règle d'activation des modules (invariant F)

`section_modules` d'une spé = **(rôle) × (ce que la spé possède)** :
- universels (toujours) : `spec, gear, stats/haste, ouvertures, survie, fuites`
- `pets` ssi `has_pets` (Hunter, Demono, DK-Unholy)
- `resource_overcap` ssi `resource` overcap-able (focus/energy/runes/shards/chi/holy_power/eclipse)
- `snapshot_dot` ssi un `dots[*].snapshots == true` (Affli/Shadow/Feral/Balance)
- `procs` ssi tier/trinket à proc pertinents
- tank/heal : modules dédiés (pression défensive P3/P9 ; débit/overheal/mana P6) — hors périmètre v1 chasseur
Le boss filtre encore via les **primitives présentes** (`soo_encounter_spec.md`) : pas de section
"cleave" sur un boss mono-cible, etc.
