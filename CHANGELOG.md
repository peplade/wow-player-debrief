# Changelog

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
