# Changelog

## [0.2.0] — 2026-06-26

Hardening release from a **second proof run** (a hybrid BM/SV, multi-difficulty,
mid-core hunter): the first draft was rejected for laziness/slop/wrong theorycraft
(12 distinct issues), reworked in depth, then took **8 adversarial verifier passes**
to converge to GO. Every fix below is durable and benefits every future debrief.

### Renderer — privacy & data layer (`build_cr.py`)
- **`sources`/`caveats`/`verifie` are never rendered** anymore (`PRIVATE_KEYS`
  skipped in `render_dict`/`render_leak`/`render_dossier`) — they leaked internal
  provenance/table-names into the player-facing page, contradicting the module's
  own docstring. Methodology strings also pulled out of the render (`digests`→
  `données`, `oracle`→`pool du top-20`, internal "guardrails" footer removed).
- **Radar is computed, not abandoned**: 5 universal axes — Sustain ST,
  Standing WCL (mean percentile), Opener (open30 ratio), Engagement (downtime vs
  cohort), **Survival (deaths/kill — surfaces the #1 weakness)**. The old
  `uptime_ratio:<DoT>` / `cd_align_ratio` / `active_time_ratio` axes were not
  computable from the generic digests → an empty radar; replaced.
- **Archetype + average-targets columns are computed** (no more `?`): new
  `engine/archetype.py` stage (wired into `run.py`) derives per-boss archetype
  (single-target / cleave / AoE), `mean_tgt`, and death counts from the player's
  cleave-damage share.
- **Per-boss DPS curves now overlay burst cooldowns + potions** (`timeline.py`
  marks the spec's `snap_hint` CDs as vlines), the activity column is **spec-aware**
  (DoT uptime where the spec maintains DoTs, else **buttons/min cadence** — a BM
  hunter has no maintained DoT, so 0% uptime was useless), and per-phase **drivers
  render as structured markdown blocks** instead of one crammed line.

### Gates — portability fixes (`verify.py`, `verify_phases.py`)
- Cohort-balance check counts `tp_kill` by **(boss, diff)**, not by the player's
  per-boss spec (a hybrid plays SV on some bosses while the cohort is the
  main-spec top-20 → false BLOCKER).
- Field-percentile check compares against **all covered bosses**, not an HM-only
  subset (assumed single-difficulty; a mixed HM/NM player tripped it).
- Phase cohort-median re-derivation resolves the **card's** phase_id via
  `_card_pid`, not the segment index — fixes a false MISMATCH on **cyclic-phase**
  bosses (Garrosh: phase_id sequence 1,2,3,2,3,4).

### Content methodology — hardened invariants (templates)
- **Depth contract**: every finding = traced cause + per-cast cost + a concrete
  actionable **solution**; no surface description, no crammed "SMS" prose, structured.
- **Effort**: the content fan-out must run via the **Workflow tool**
  (`model:'opus', effort:'max'`) — the Agent tool exposes no `effort` parameter.
- Six hard-won traps, now documented in `CONTENT_RECIPE.md` and enforced by the
  verifier: (I) **invented mechanic magnitudes** / fabricated difficulty-scaling
  attributed to Wowhead — cite the tooltip, anchor on exact `jp_death` overkills;
  (J) **gear/gem/enchant/trinket/tier claims must be counted across ALL
  CombatantInfo**, not a best-kill snapshot (gear evolves; the lever is usually
  consistency, not loot; raw beats the brief); (K) **executive summary must match
  the detailed section**; (L) **cross-section label consistency** (a wrong gem
  label propagates everywhere except where independently re-verified); (M) **potion
  / pre-pot** is invisible in casts → never inferred, NON CONCLUSIF; (N) **survival
  advice validated per mechanic** (Deterrence = −30%, not immunity; ground→move,
  debuff→dispel, raid-wide→mitigation; Feign Death ≠ mitigation).
- An internal-vocabulary **scrub** (table-name token → French phrase) is documented
  for narrative fields the renderer cannot strip.

### Verifier — `agents/wow-cr-verifier.md`
- New "hard-won traps (I–N)" section codifying the magnitude / gear-across-all-kills
  / summary-vs-detail / cross-section-label / potion / survival-validity checks, with
  the concrete grep-able criteria. The verifier must **write its full report to
  `cr-verification.md`** (an inline-only return truncated and lost a BLOCKER).

### Proven
- Second end-to-end run: a hybrid BM/SV hunter over mixed HM/NM Siege of Orgrimmar
  (14/14 bosses), both gates GO after the rework + 8 verifier passes.

## [0.1.0] — 2026-06-26

First public release. The **player-focused sibling** of
[wow-raid-debrief](https://github.com/peplade/wow-raid-debrief): turns one or
more WarcraftLogs report codes for a single character into a deep theorycraft
debrief, class-agnostic, MoP Classic.

### Engine — deterministic, class-agnostic
- One-command backbone `run.py` (the stage DAG): `scout → extract → top20 →
  percentiles → analyze×4 → segment → opener → snapshot → timeline → ledger →
  sim_driver`. Idempotent (`wcl_raw` cache + done markers), quota-aware. Stage
  exit 2 = shortfall (logged, non-blocking) vs exit 1 = real error (stops).
- `prcr.py` common library: every script reads the registry — **zero hardcoded
  spell IDs or spec names** in the engine.
- `wcl.py` + `schema.sql` vendored. **Python stdlib only, zero pip.**

### Registry — port a class = one file
- Shipped: **warlock** (Affliction/Demonology/Destruction), **hunter**
  (Beast Mastery/Marksmanship/Survival) — every ID sourced from ≥ 2 authorities
  (wowsims Go, SimC, Hekili).
- `registry/SCHEMA.md` contract + `docs/PORTING.md` guide. Target: 34 specs.

### Content — templated AI layer
- `templates/CONTENT_RECIPE.md` + `dossier_prompt.md` + `section_prompt.md`
  with the invariants baked in (event-sourcing, top-20 arbitration, positive
  tone, no-slop, French output).

### Sim — optional, corroborating
- `sim/wowsimgen/main.go`: a generic Go simulator that runs any of the 34 specs
  via protojson (no Go switch), on the player's real gear. Corroborates only —
  the top-20 cohort arbitrates the spec choice (B7). Skips cleanly if the binary
  is absent. Wire it with `docs/SIM_SETUP.md`.

### Gates — adversarial double check
- `verify.py`: deterministic re-derivation of headline numbers + canary claims
  (NO-GO on any mismatch).
- `agents/wow-cr-verifier.md`: an independent adversarial reviewer agent
  (BLOCKER / FIX / OPEN-QUESTION / MISS / OK + GO/NO-GO), advisory.

### Proven
- End-to-end on a real Heroic Siege of Orgrimmar hunter (14/14 bosses,
  top-20 benchmark, both gates GO).
