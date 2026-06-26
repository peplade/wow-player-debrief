# Examples

No real player debrief is bundled here. **A debrief is a real person's data** —
publishing one without the player's consent is exactly what this tool is careful
*not* to do (see the privacy note in the top-level README). So instead of a
checked-in page, here is what a run produces and how to generate your own.

## Generate one in two minutes

Pick any **public** character (the helper finds one for you):

```bash
cd ../engine
python3 find_player.py --class Hunter --boss "Iron Juggernaut" --diff 4
# take a name@realm from the output, then:
python3 run.py --player <Name> --realm <slug> --region eu --class hunter --to sim_driver
# then drive the content + render + gates per ../SKILL.md
```

## What a run produces

```
workdirs/<player>-<class>/
├── coverage.json        the 14-boss manifest (which logs cover which boss, HM/NM)
├── raid.db              sqlite: jp_* (the player) + tp_* (top-20 cohort) + cache
├── digests/             computed FACTS (every number re-verifiable):
│   ├── foundation.json  behavior.json  phases.json  opener.json
│   ├── percentiles.json timeline.json  ledger.json  sim_summary.json
│   ├── phases_v2.json   (page driver)
│   ├── dossier_*.json   (×14 — the AI-written per-boss analysis)
│   └── section_*.json   (spec / gear / stats / opener / survival / leaks …)
├── pages/index.html     THE DELIVERABLE — a self-contained static page
└── cr-verification.md   the adversarial reviewer's findings + GO/NO-GO verdict
```

## The page, section by section

- **Hero** — identity, raid, a per-spec radar.
- **Per-boss dossiers** (×14) — what happened for this player on each encounter,
  phase by phase, with the headline lever derived from the raw log.
- **Spec** — the recommended spec, *arbitrated by the real top-20 cohort* and
  corroborated (optionally) by the sim.
- **Gear / Stats** — gear read from the player's CombatantInfo; stat priorities
  and haste breakpoints.
- **Openers / Survival / Leaks** — opener regime per boss; survival; and the
  real DPS levers (GCD holes, filler, resource overcap, execute, pet uptime),
  each with a per-cast number.
- **Top-20 benchmark** — the player's standing vs the same-spec cohort.

## The shapes

The JSON shapes the AI agents fill are documented in
[`../templates/`](../templates/) — `dossier_prompt.md`, `section_prompt.md`,
`page_copy.schema.json`. That is the contract the renderer (`build_cr.py`) reads.
