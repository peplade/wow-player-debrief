#!/usr/bin/env python3
"""run.py — orchestrateur one-command du pipeline Player-CR (class-agnostic).

   python3 run.py --player Sedakah --realm norushen --region eu --class hunter [--reports A,B]
                  [--from scout] [--to ledger] [--only sim] [--skip-wcl]

Étages (le DAG canonique, cf docs/PIPELINE.md + WORKFLOW.md) :
  DONNÉE (WCL)      : scout → extract → top20 → percentiles
  ANALYSE (db→dig)  : analyze → analyze2 → analyze3 → analyze4 → segment
                      → opener → snapshot_check → snapshot_validate → timeline → ledger
  SIM (corroborant) : sim_driver
  --- ici : génération du CONTENU (dossiers/sections/phases_v2/page_copy) par agents IA
            (templates/, orchestrés par Claude — voir docs/PIPELINE.md §Contenu) ---
  RENDU             : build_cr
  GATE              : verify  (re-dérivation + canaries ; NO-GO si BLOCKER)

Invariant 0 : tout étage qui échoue STOPPE le pipeline (exit≠0). Idempotent (cache wcl_raw +
be.done) → relancer reprend où ça s'est arrêté. Le contenu IA n'est pas dans run.py (étape Claude)."""
import os, sys, subprocess, argparse, time

ENG = os.path.dirname(os.path.abspath(__file__))

# (nom, script, catégorie) — l'ordre EST le DAG
STAGES = [
    ("scout",             "scout.py",             "wcl"),
    ("extract",           "extract.py",           "wcl"),
    ("top20",             "top20.py",             "wcl"),
    ("percentiles",       "percentiles.py",       "wcl"),
    ("analyze",           "analyze.py",           "analysis"),
    ("analyze2",          "analyze2.py",          "analysis"),
    ("analyze3",          "analyze3.py",          "analysis"),
    ("analyze4",          "analyze4.py",          "analysis"),
    ("segment",           "segment.py",           "analysis"),
    ("opener",            "opener.py",            "analysis"),
    ("snapshot_check",    "snapshot_check.py",    "analysis"),
    ("snapshot_validate", "snapshot_validate.py", "analysis"),
    ("archetype",         "archetype.py",         "analysis"),
    ("timeline",          "timeline.py",          "analysis"),
    ("ledger",            "ledger.py",            "analysis"),
    ("sim_driver",        "sim_driver.py",        "sim"),
    ("build_cr",          "build_cr.py",          "render"),
    ("verify",            "verify.py",            "gate"),
]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--player", required=True)
    ap.add_argument("--realm", default="")
    ap.add_argument("--region", default="eu")
    ap.add_argument("--class", dest="cls", required=True)
    ap.add_argument("--raid", default="soo")
    ap.add_argument("--workdir", default="")
    ap.add_argument("--reports", default="", help="codes WCL explicites (sinon découverte)")
    ap.add_argument("--days", default="", help="fenêtre de découverte (scout)")
    ap.add_argument("--from", dest="frm", default="", help="démarrer à cet étage")
    ap.add_argument("--to", default="", help="arrêter après cet étage")
    ap.add_argument("--only", default="", help="lancer uniquement ces étages (csv)")
    ap.add_argument("--skip-wcl", action="store_true", help="sauter les étages WCL (données déjà en base)")
    a = ap.parse_args()

    common = ["--player", a.player, "--realm", a.realm, "--region", a.region,
              "--class", a.cls, "--raid", a.raid]
    if a.workdir:
        common += ["--workdir", a.workdir]

    only = set(s.strip() for s in a.only.split(",") if s.strip())
    names = [s[0] for s in STAGES]
    i0 = names.index(a.frm) if a.frm in names else 0
    i1 = names.index(a.to) + 1 if a.to in names else len(STAGES)

    run = []
    for idx, (name, script, cat) in enumerate(STAGES):
        if only:
            if name in only:
                run.append((name, script, cat))
            continue
        if idx < i0 or idx >= i1:
            continue
        if a.skip_wcl and cat == "wcl":
            continue
        run.append((name, script, cat))

    print(f"== Player-CR : {a.player} ({a.cls}) — {len(run)} étages ==", flush=True)
    for name, script, cat in run:
        path = os.path.join(ENG, script)
        if not os.path.exists(path):
            print(f"[{name}] ABSENT ({script}) — étage non encore livré, skip", flush=True)
            continue
        argv = [sys.executable, path] + common
        if name == "scout":
            if a.reports:
                argv += ["--reports", a.reports]
            if a.days:
                argv += ["--days", a.days]
        t0 = time.time()
        print(f"\n>>> [{name}] {cat} …", flush=True)
        r = subprocess.run(argv)
        dt = time.time() - t0
        # convention Invariant 0 : exit 2 = SHORTFALL loggé (données incomplètes par limite WCL,
        # PAS un cap silencieux) → non-bloquant, on continue. exit 1/autre = vraie erreur → STOP.
        if r.returncode == 2:
            print(f"~~~ [{name}] SHORTFALL (exit 2, {dt:.0f}s) — incomplétude loggée, NON-BLOQUANT, on continue", flush=True)
        elif r.returncode != 0:
            print(f"!!! [{name}] exit {r.returncode} après {dt:.0f}s — STOP (Invariant 0)", flush=True)
            sys.exit(r.returncode)
        else:
            print(f"<<< [{name}] OK ({dt:.0f}s)", flush=True)

    print("\n== terminé ==", flush=True)
    print("Note : la génération du CONTENU (dossiers/sections/phases_v2/page_copy) est l'étape IA "
          "(templates/, orchestrée par Claude) — à faire AVANT build_cr/verify si pas encore produite.", flush=True)


if __name__ == "__main__":
    main()
