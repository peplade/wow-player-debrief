# wow-player-debrief

A [Claude Code](https://claude.com/claude-code) skill that turns one or more
WarcraftLogs report codes for a **single player** into a **deep, evidence-based
theorycraft debrief** for World of Warcraft — MoP Classic: per-boss dossiers,
phase-by-phase behaviour, a top-20 same-spec benchmark, spec / gear / stats /
opener / survival / leak sections, and an optional sim corroboration — rendered
as a self-contained static page you can host anywhere.

It is the **player-focused sibling** of
[wow-raid-debrief](https://github.com/peplade/wow-raid-debrief) (which debriefs a
whole raid *night*). Same philosophy, same anti-slop discipline — pointed at one
character across a whole tier instead.

Built and proven end-to-end on a real Heroic Siege of Orgrimmar character.

## Philosophy: raw events, not aggregates

A player report that says *"your uptime was 94%, use your cooldowns"* is trivia
nobody can act on. This skill is built on one rule, inherited from its sibling:

> **Nothing is written that cannot be sourced to a precise event (pull,
> timestamp) or re-derived from the raw log.** Aggregates only rank where to dig.

Concretely, that buys you:

- **Mechanics proven by event correlation**, never theorised from a tooltip.
  A buff/debuff stack, a proc, a resource gain is traced application-by-application
  in the log — or it is declared **NON CONCLUSIF**, never asserted.
- **Benchmarks vs the top-20 of the same spec, same boss, same raid size**,
  computed with the *same formulas on both sides* — and the top-20 cohort, not a
  simulator, is what **arbitrates the spec choice** (the sim only corroborates).
- A **positive, constructive tone**: a debrief tells a player where the real
  levers are with a number attached, never "here's what you play badly", and
  never empty flattery (a compliment is a measured fact or it is cut).
- An **adversarial double gate** before anything is called done: a deterministic
  re-derivation pass (`verify.py`, with canary claims) **and** an independent
  adversarial reviewer agent (`wow-cr-verifier`). A hallucinated number or a
  mechanic-contradicting suggestion is a BLOCKER.

## What you get

For a player + a set of WCL reports covering a tier:

- **A single static page** (`pages/index.html`) — identity, hero summary,
  a per-spec radar, and the sections below. `noindex` by default.
- **14 per-boss dossiers** — what happened for *this* player on each encounter,
  phase by phase, with the headline lever derived from the raw log.
- **Analysis sections** (conditioned by spec): spec choice (top-20 arbitrated),
  gear, stats / haste breakpoints, openers, survival, and **leaks** (GCD holes,
  filler, resource overcap, execute, pet uptime — derived from the raw log for
  the player's class).
- **Top-20 benchmark** per boss — the player's standing against the real
  same-spec cohort, with percentile bands.
- **Optional sim corroboration** — if you wire the Go simulator (see below),
  per-spec DPS and stat weights computed on the player's *actual* gear.

## Class-agnostic by design

All class-specific knowledge (spell IDs, DoTs, snapshot windows, signature
casts, sim config) lives in **one file per class**:
`registry/classes/<class>.json`. Every pipeline script reads the registry — no
spell ID or spec name is hardcoded in the engine. **Porting a class is one
file**, not a code change.

| Status | Classes |
|---|---|
| ✅ shipped | warlock, hunter |
| ⏳ to port (registry only) | the 9 others |

MoP Classic is **11 classes / 34 specs**; the engine already simulates all 34
(the sim picks the spec via protojson, no Go switch). Porting the remaining
classes is pure data entry against the schema — **PRs very welcome** (see
`docs/PORTING.md`).

## How it works (hybrid pipeline)

1. **Deterministic** — `run.py` drives: WCL extraction → SQLite → JSON *digests
   of facts* (every number re-verifiable). Idempotent (responses cached), quota-aware.
2. **AI content** — templated Claude agents turn those facts into per-boss
   dossiers and sections, with the invariants baked into the templates
   (`templates/CONTENT_RECIPE.md`).
3. **Verification** — `verify.py` re-derives the headline numbers and trips on
   canaries; the `wow-cr-verifier` agent adversarially re-checks every claim
   against its source. No deploy with a BLOCKER.

Full architecture and the stage DAG: `docs/PIPELINE.md`.

## Requirements

- [Claude Code](https://claude.com/claude-code) (the skill orchestrates;
  the scripts also run standalone as plain CLIs).
- Python 3.9+ (**stdlib only — zero pip installs**).
- A free WarcraftLogs API client (2 minutes, below).
- **Optional:** Go ≥ 1.25 + a [wowsims/mop](https://github.com/wowsims/mop)
  checkout, only if you want the sim corroboration. The pipeline runs fine
  without it — the sim step skips cleanly. See `docs/SIM_SETUP.md`.

## Getting WCL credentials

1. Log in at <https://www.warcraftlogs.com> and open
   <https://www.warcraftlogs.com/api/clients/>.
2. **Create Client** — name it anything, redirect URL `https://localhost`,
   leave "Public" unchecked.
3. Copy the **client ID** and **client secret**.
4. `cp .env.example .env` and fill both values. `.env` is gitignored — never
   commit it. The client-credentials flow reads public logs only.

## Install

```bash
git clone https://github.com/peplade/wow-player-debrief ~/.claude/skills/wow-player-debrief
cd ~/.claude/skills/wow-player-debrief
cp .env.example .env          # then fill in your WCL client id/secret
# register the bundled verification agent (the gate runs as a subagent):
mkdir -p ~/.claude/agents && cp agents/wow-cr-verifier.md ~/.claude/agents/
# then in Claude Code:
#   /wow-player-debrief  (or just ask: "fais le CR theorycraft de <joueur> sur SoO")
```

Updating: `git -C ~/.claude/skills/wow-player-debrief pull`.

## Usage

In Claude Code, give it a player and let the skill run:

> Génère le CR theorycraft de **Sedakah** (royaume `norushen`, EU), classe
> `hunter`, raid Siege of Orgrimmar.

Or drive the deterministic backbone directly:

```bash
cd ~/.claude/skills/wow-player-debrief/engine
python3 run.py --player <Name> --realm <slug> --region eu --class <class> [--reports A,B,C]
```

The skill discovers the player's recent SoO reports (or takes explicit
`--reports`), extracts (~quota-aware), benchmarks against the top-20, builds the
digests, then writes the content, renders the page and runs both gates into a
per-run workdir:

```
workdirs/<player>-<class>/
  raid.db              sqlite (cached API responses + extracted events)
  coverage.json        the 14-boss manifest
  digests/             computed facts (JSON) + the AI-written dossiers/sections
  pages/index.html     THE DELIVERABLE — static page, host anywhere
  cr-verification.md   the adversarial reviewer's findings + verdict
```

Scripts are plain CLIs and work without Claude too — read the header of any
`engine/*.py`.

## A note on privacy

A player debrief is **about a real person's performance**. The output is
`noindex` by default and stays a local file until *you* host it. Don't publish
someone's debrief without their agreement. Your `.env` credentials and the
per-run `workdirs/` (raw log data) are gitignored and never leave your machine.

## FAQ

**Does the sim have to be set up?**
No. The simulator only *corroborates* — the top-20 cohort arbitrates the spec
choice. Without the Go binary, the sim step skips cleanly and every other
section still renders. Wire it later with `docs/SIM_SETUP.md` if you want
DPS/stat-weight corroboration on the player's exact gear.

**Why python stdlib only?**
So "install" is literally `git clone` + credentials. No venv, no pip, no node.

**What language is the output?**
The bundled templates and renderer produce a **French** debrief (the tool was
built for a French roster). The architecture is language-agnostic — labels live
in the renderer and editorial copy in `page_copy.json`; translate those to port
the output language.

**Does it work for retail / other Classic eras?**
The API client targets `classic.warcraftlogs.com` and the bundled registry is
MoP. The architecture is era-agnostic — the registry and the WCL endpoint are
the only era-coupled parts.

**Is my data sent anywhere?**
Only to the WarcraftLogs API (the logs you query). Everything else is local.

## License

[MIT](LICENSE).
