#!/usr/bin/env python3
"""Factory stage 8 — plan-check: the guard for the plan stage.

The plan stage may only touch its own plan file: the guard allows exactly
plans/<issue>.md — any other change is reverted by the guard's repair
mechanism. All four checks share one implementation (the shared guard).
Where the plan stage returned without creating a plan file (nothing to do),
the guard allows no file at all.
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from cwlib import guard
from cwlib import stage
from cwlib import state

STAGE = "plan-check"


def body(resolved):
    plan_dir = resolved["plan-dir"].rstrip("/")
    issue_number = state.read("ISSUE_NUMBER", "")
    ctx = {
        "kind": "plan-check",
        "identity": STAGE,
        "baseline": state.read("STAGE_TIP_PLAN", "HEAD"),
        "requirements_dir": resolved["requirements-dir"].rstrip("/"),
        "plan_dir": plan_dir,
        "issue_number": issue_number,
        "no_plan": state.read("NO_PLAN") == "true",
        "model": resolved["llm-model"],
        "cwd": os.environ.get("GITHUB_WORKSPACE", "."),
        "allowed_text": ("only %s/%s.md (the issue's own plan file)"
                         % (plan_dir, issue_number)
                         if state.read("NO_PLAN") != "true"
                         else "no file (the plan stage returned without "
                              "creating a plan file)"),
        "stage_task": "write the Jira-ticket-style plan for the issue to "
                      "plans/<issue_number>.md — exactly one file",
        "baseline_diff_file": state.read("BASELINE_DIFF_FILE", ""),
    }
    try:
        guard.check(ctx["kind"], ctx, cap=int(resolved["max-loops"] or 100))
    except guard.GuardFailure as e:
        stage.finish(STAGE, "failed",
                     "guard repairs are capped: the plan stage kept leaking "
                     "changes outside its own plan file — violations: %s"
                     % ", ".join(e.violations))
        raise
    stage.finish(STAGE, "complete")


def main():
    try:
        stage.run_stage(STAGE, body)
    except stage.StageFailure as e:
        print("plan-check stage failed: %s" % e)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
