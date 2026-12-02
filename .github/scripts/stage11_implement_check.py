#!/usr/bin/env python3
"""Factory stage 11 — implement-check: the guard for the implement stage,
running inverted-allow.

The denied set is the protected set — the requirements dir and the plan
dir; the allow set re-allows exactly the current issue's plan file and
pycache at any depth; everything else is admitted (the tests the
implementation has the job to implement are never reverted); no other plan
file is allowed; the requirements dir stays off-limits. A requirement
edited during implementation is reverted in place by the guard's pi repair
call — it does not re-run the stage or loop back to the plan stage. All
four checks share one implementation (the shared guard).
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from cwlib import guard
from cwlib import stage
from cwlib import state

STAGE = "implement-check"


def body(resolved):
    ctx = {
        "kind": "implement-check",
        "identity": STAGE,
        "baseline": state.read("STAGE_TIP_IMPLEMENT", "HEAD"),
        "requirements_dir": resolved["requirements-dir"].rstrip("/"),
        "plan_dir": resolved["plan-dir"].rstrip("/"),
        "issue_number": state.read("ISSUE_NUMBER", ""),
        "model": resolved["llm-model"],
        "cwd": os.environ.get("GITHUB_WORKSPACE", "."),
        "allowed_text": ("everything except the requirements dir and the plan "
                         "dir — with exactly the current issue's plan file and "
                         "pycache re-allowed at any depth"),
        "stage_task": "implement the plan as code, tests, arc42 docs and README, "
                      "working the plan one step at a time (or in a single "
                      "iteration below the fastmode threshold) and marking each "
                      "step done in the issue's plan file",
        "baseline_diff_file": state.read("BASELINE_DIFF_FILE", ""),
    }
    try:
        guard.check(ctx["kind"], ctx, cap=int(resolved["max-loops"] or 100))
    except guard.GuardFailure as e:
        stage.finish(STAGE, "failed",
                     "the implement stage kept leaking into the protected set "
                     "after the capped repair loop — violations: %s"
                     % ", ".join(e.violations))
        raise
    stage.finish(STAGE, "complete")


def main():
    try:
        stage.run_stage(STAGE, body)
    except stage.StageFailure as e:
        print("implement-check stage failed: %s" % e)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
