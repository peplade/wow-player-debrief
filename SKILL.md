---
name: wow-player-debrief
description: Generate a deep, evidence-based theorycraft debrief for a SINGLE player (per-boss dossiers + spec/gear/stats/opener/survival/leak sections + top-20 same-spec benchmark + optional sim) from one or more WarcraftLogs report codes, for WoW MoP Classic. Class-agnostic via a registry (porting a class = one JSON file). Use when the user asks for a player debrief/CR/theorycraft analysis of a character over a tier. Requires WCL API credentials and python3; the sim is optional.
---

# wow-player-debrief

You produce a theorycraft debrief a player can act on: per-boss dossiers, a
top-20 same-spec benchmark, and spec/gear/stats/opener/survival/leak sections,
rendered as one static page. **The deterministic scripts do ALL extraction and
computation**; your job is framing, prioritization, **verified interpretation**,
and writing the French content the scripts then render.

The pipeline is hybrid: deterministic facts (WCL → SQLite → JSON digests) → AI
content (you, via the templates) → an adversarial double gate. The output is
`workdirs/<player>-<class>/pages/index.html`.

## The three iron rules

1. **Nothing is written that cannot be sourced to a precise event** (pull,
   timestamp) or re-derived from the raw log. Aggregates only tell you WHERE to
   dig. A mechanic, a proc, a stack is traced application-by-application in the
   log — or declared **NON CONCLUSIF**, never theorised from a tooltip.
2. **The top-20 cohort arbitrates the spec choice, not the sim.** The real
   same-spec top-20 distribution (`tp_specdist`) decides what the player should
   play; the sim only *corroborates*. (Invariant B7.) Reforge is not exposed by
   WCL, so an un-reforged sim is corroborating, not authoritative.
3. **Constructive tone, no false blame, no slop.** A debrief shows where the
   real levers are, each with a number — never "here is what you play badly",
   never empty flattery (a compliment is a measured fact or it is cut). A
   behaviour that looks wrong must survive the trap checklist (could a mechanic
   reward it?) before it is written as a fault; if uncertain it becomes an open
   question, not an accusation.

## Pipeline overview

Each stage ends with a **binary gate** (a command or check). Do not proceed past
a failed gate; fix or escalate.

```
0 setup -> 1 registry -> 2 backbone (deterministic) -> 3 content (AI)
-> 4 render + verify gate -> 5 deliver
```

Reference docs (read when the stage starts, not before):
- `docs/PIPELINE.md` — full architecture + the stage DAG
- `registry/SCHEMA.md` — the class-registry contract (stage 1 / porting)
- `docs/PORTING.md` — port a new class (stage 1, if the class is missing)
- `templates/CONTENT_RECIPE.md` + `dossier_prompt.md` + `section_prompt.md` — the content layer (stage 3)
- `templates/page_copy.schema.json` — optional editorial intros (stage 3)
- `docs/SIM_SETUP.md` — wire the optional Go sim (stage 2, only if wanted)
- `agents/wow-cr-verifier.md` — the adversarial reviewer (stage 4)

Gather first: **player name** (exact WCL), **realm slug**, **region** (default
eu), **class** slug, **raid** (default soo). Optionally explicit `--reports`.

## Stage 0 — setup check

```bash
SKILL=~/.claude/skills/wow-player-debrief      # adjust if cloned elsewhere
python3 --version                              # need 3.9+
ls "$SKILL/.env" || echo "MISSING .env"
```
GATE: `.env` exists with `WCL_CLIENT_ID`/`WCL_CLIENT_SECRET` (or env vars set).
If missing: stop and point the user to README "Getting WCL credentials".
The sim is optional — `/tmp/wowsimgen` absent is fine (stage 2 skips it cleanly).

## Stage 1 — registry check

```bash
ls "$SKILL/registry/classes/<class>.json"
```
GATE: the class file exists. If **not**, the class is not ported yet → read
`docs/PORTING.md` and create `registry/classes/<class>.json` per
`registry/SCHEMA.md` BEFORE continuing. Source every spell ID from ≥2
authorities (wowsims Go first, then SimC, then Hekili) or leave it `null` —
**never** an ID from memory. `find_player.py --class <ClassName>` finds a public
test character. Porting is data only; no script changes.

## Stage 2 — deterministic backbone

Run **one** `run.py`, in the background. Do **not** build shell `while`/`wait`
chains — they duplicate and race the long top-20 stage.

```bash
cd "$SKILL/engine"
python3 run.py --player <Name> --realm <slug> --region eu --class <class> --to sim_driver
#   optional: --reports A,B,C   --days 21
```
This writes `workdirs/<player>-<class>/`: `coverage.json`, `raid.db`
(`jp_*` = the player, `tp_*` = the top-20 cohort), and the digests
`foundation / behavior / phases / opener / percentiles / timeline / ledger /
sim_summary` (+ `gear_sim`) and the spec oracle `tp_specdist`.

- `top20` is the long pole (deep-parses 20 tops × 14 bosses; quota auto-pauses).
  It is idempotent (cache `wcl_raw`) — a re-run resumes.
- **exit 2 = SHORTFALL** (a WCL population legitimately < 20, e.g. a rare
  spec on Garrosh) = NON-blocking, `run.py` continues. **exit 1 = real error**
  = STOP and fix empirically (analysis crashes are cheap: top-20 stays cached,
  re-run `--from <stage>`).
- Count processes with `ps -eo comm,args | awk '$1~/^python/'` — **not**
  `pgrep -f "..."`, which matches your own shell. Kill by PID. Read the bg
  output for the real exit, don't infer it.

GATE: `ls workdirs/<player>-<class>/digests/` shows
`foundation.json behavior.json phases.json opener.json percentiles.json
timeline.json ledger.json sim_summary.json` and `tp_specdist` is populated
14/14 (or N/14 logged as a shortfall, never silently capped).

## Stage 3 — content (the AI stage; effort MAX, fan out)

Read `templates/CONTENT_RECIPE.md` first; it carries the invariants. Then:

1. **phases_v2** (page driver):
   `python3 build_phases_v2.py --player <Name> --realm <slug> --class <class>`
   → `digests/phases_v2.json`. Use this, **not** `consolidate_phases.py`
   (it re-injects methodology into the titles).
2. **14 dossiers** — one agent per boss, via `templates/dossier_prompt.md`
   filled (boss EN name + slug from `registry/raid/soo.json`). Validate-then-scale:
   write 2 first, render-test, then the other 12.
3. **Sections** — one agent each, per the main spec's `section_modules` ×
   boss primitives, via `templates/section_prompt.md`:
   `spec, gear, stats, ouvertures, survie, fuites` (+ `pets` iff `has_pets`).
   - **`fuites`**: if `ledger.json` is empty (its categories are DoT/snapshot
     shaped), DERIVE the class's leaks from the raw `raid.db` — GCD holes,
     filler, resource overcap, execute, pet uptime.
   - **`spec`**: the ARBITER is `tp_specdist` (the real top-20), the sim
     corroborates (rule 2).
   Agents write into `workdirs/<player>-<class>/digests/`.
4. (optional) `page_copy.json` editorial intros — else neutral fallbacks.

**You re-derive the headline number of each dossier/section yourself from the
raw log** — do not trust a sub-agent's flagship figure. Keep the data traps
below in every agent brief.

GATE: `ls digests/dossier_*.json | wc -l` = 14, `ls digests/section_*.json`
covers the spec's modules, `phases_v2.json` present.

## Stage 4 — render + verify gate

```bash
python3 build_cr.py --player <Name> --realm <slug> --class <class>   # -> pages/index.html
python3 verify.py  --player <Name> --realm <slug> --class <class>    # GATE: must be GO (exit 0)
```
- `verify.py` NO-GO = a **real wrong number** to fix. Never loosen `--tol`,
  never mute a canary — the canary must bite. Fix the *reality* (digest or
  script), re-render, re-verify.
- Then run the **`wow-cr-verifier`** agent (subagent_type) on
  `workdirs/<player>-<class>/` (register `agents/wow-cr-verifier.md` in
  `~/.claude/agents/` first — see README Install). It writes `cr-verification.md`
  (BLOCKER / FIX / OPEN-QUESTION / MISS / OK + GO/NO-GO). Apply the FIXes
  (re-trace the true value), re-render, re-verify.

GATE: `verify.py` GO **and** `wow-cr-verifier` GO (zero BLOCKER).

## Stage 5 — deliver

The deliverable is `workdirs/<player>-<class>/pages/index.html` — a
self-contained static page. **Hosting is out of scope** (copy it wherever you
host: S3, nginx, GitHub Pages, a local share). The page is `noindex`.

A player debrief is a real person's data: **do not publish it without the
player's agreement.** Verify the real deliverable, not just an HTTP 200 — open
the page and confirm the title, the 14 dossiers, the player's real numbers and
the derived findings are present.

## Data traps (hard-won — put these in every content agent brief)

- **`deep_*` is empty for many players** → any player↔boss-mechanic interaction
  is **NON CONCLUSIF** (never theorised). `jp_aura` has the player's buffs/debuffs,
  not granular damage-taken.
- **`jp_cast` DOUBLE-counts hardcasts** → count on `jp_castn`. **`jp_dmg` is a
  time-slice** → cite **%**, not absolutes. **`jp_petdmg`** mixes in PARASITE
  pets of other players (0 dmg) → identify the real pet by DAMAGE, not by name;
  `jp_dmg` already includes the pet (pet share = pet/total).
- **`active_time` (downtime) is unreliable alone** (counts Defensive Stance /
  intargetable phases as idle) → a leak is kept only if high downtime AND
  event-traced GCD holes agree.
- **prepot = buff carryover** (orphan removebuff ~22–25 s), NOT a cast → never
  build a prepull detector (abandoned, false).
- **percentile** label: "top-20 cohort rank" ≠ "global WCL percentile"
  (`percentiles.json[boss].percentile`) — don't conflate them.

## Editorial invariants (from the templates — enforce them)

French; constructive tone; zero flattery (positive = a number); no invented
section (log data only); micro-management value = deterministic per-cast gain
(not a sim average); no EP read off gear; **no internal vocabulary** (`jp_*`,
"pipeline", "digests", `deep_*`, table names) in player prose; `sources` /
`caveats` of the digests are PRIVATE (not rendered); no tautology (isolate the
discriminating variable); validate both sides of a comparison (same formula);
100% coverage (14/14 bosses, 20/20 tops) or "N/total — NON CONCLUSIF", zero
silent cap.

## Definition of done

`verify.py` GO, `wow-cr-verifier` GO (FIXes applied), the page renders with the
player's real content, and you report the workdir path to the user. Then await
direction (another player, another class, or porting work).
