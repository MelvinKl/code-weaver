#!/usr/bin/env python3
"""Factory stage 6 — update-check: the guard for the update stage.

All four checks share one implementation (the shared guard): this check
collects the working-tree changes against the baseline recorded before the
update stage ran, compares them against the per-stage allowed set — the
update-check allows only the requirements dir — and repairs a violation with
a pi call. A clean re-check lets the pipeline proceed to the plan stage
without re-running the update stage.
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from cwlib import guard
from cwlib import stage
from cwlib import state

STAGE = "update-check"


def body(resolved):
    req_dir = resolved["requirements-dir"].rstrip("/")
    ctx = {
        "kind": "update-check",
        "identity": STAGE,
        "baseline": state.read("STAGE_TIP_UPDATE", "HEAD"),
        "requirements_dir": req_dir,
        "plan_dir": resolved["plan-dir"].rstrip("/"),
        "issue_number": state.read("ISSUE_NUMBER", ""),
        "model": resolved["llm-model"],
        "cwd": os.environ.get("GITHUB_WORKSPACE", "."),
        "allowed_text": "only files under %s/" % req_dir,
        "stage_task": "update all requirements to the newest version unless a "
                      "Gherkin requirement prohibits it",
        "baseline_diff_file": state.read("BASELINE_DIFF_FILE", ""),
    }
    try:
        guard.check(ctx["kind"], ctx, cap=int(resolved["max-loops"] or 100))
    except guard.GuardFailure as e:
        stage.finish(STAGE, "failed",
                     "guard repairs are capped: the same off-limits file keeps "
                     "leaking — violations: %s" % ", ".join(e.violations))
        raise
    stage.finish(STAGE, "complete")


def main():
    try:
        stage.run_stage(STAGE, body)
    except stage.StageFailure as e:
        print("update-check stage failed: %s" % e)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
