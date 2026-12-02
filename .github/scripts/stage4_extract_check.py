#!/usr/bin/env python3
"""Factory stage 4 — requirement-check: the guard for the extraction stage.

All four checks share one implementation (the shared guard): this check
collects the working-tree changes against the baseline recorded before the
extraction stage ran, compares them against the per-stage allowed set — the
requirement-check allows only the requirements dir — and repairs a violation
with a pi call. A clean re-check lets the pipeline proceed to the update
stage and then to the plan stage without re-running the extraction stage.
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from cwlib import guard
from cwlib import state
from cwlib import stage

STAGE = "extract-check"


def body(resolved):
    req_dir = resolved["requirements-dir"].rstrip("/")
    ctx = {
        "kind": "requirement-check",
        "identity": STAGE,
        "baseline": state.read("STAGE_TIP_EXTRACT", "HEAD"),
        "requirements_dir": req_dir,
        "plan_dir": resolved["plan-dir"].rstrip("/"),
        "issue_number": state.read("ISSUE_NUMBER", ""),
        "model": resolved["llm-model"],
        "cwd": os.environ.get("GITHUB_WORKSPACE", "."),
        "allowed_text": "only files under %s/" % req_dir,
        "stage_task": "derive the delta requirements for the issue and write "
                      "them as Gherkin feature files under the requirements "
                      "directory, extending the topic's existing file in place",
        "baseline_diff_file": state.read("BASELINE_DIFF_FILE", ""),
    }
    try:
        changed = guard.check(ctx["kind"], ctx, cap=int(resolved["max-loops"] or 100))
    except guard.GuardFailure as e:
        stage.finish(STAGE, "failed",
                     "guard repairs are capped: the same off-limits file keeps "
                     "leaking after %s repair iteration(s) — violations: %s"
                     % (ctx.get("cap", "?"), ", ".join(e.violations)))
        raise
    stage.finish(STAGE, "complete")


def main():
    try:
        stage.run_stage(STAGE, body)
    except stage.StageFailure as e:
        print("extract-check stage failed: %s" % e)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
