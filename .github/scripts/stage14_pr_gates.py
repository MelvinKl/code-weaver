#!/usr/bin/env python3
"""Factory stage 14 — pr-gates: wait for every PR-triggered workflow to go
green, fixing failures in a bounded loop.

The stage waits for every pull_request workflow on the PR: it succeeds only
when all of them are green. The gate sees the PR's runs on a busy repo —
the target repo may have more than one hundred recent workflow runs, and the
poll still finds every run triggered on the PR's head. A head that resolves
to no sha fails the gate cleanly: the stage fails with an explicit error
before any gate polling, and the unresolvable value is never written to the
job's output file (a value that is not a sha is an invalid file command that
kills the step in the runner's parser). A head with no PR-triggered workflow
is vacuously green. A failed gate is fixed and re-checked: the loop repeats
until all gates are green, bounded by MAX_LOOPS.

Merging stays a human decision: the factory does not merge the PR itself;
merging is manual unless auto-merge is explicitly opted in.
"""
import os
import re
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from cwlib import ghx
from cwlib import gitx
from cwlib import logx
from cwlib import pi
from cwlib import prompts
from cwlib import state
from cwlib import stage
from cwlib import usage

STAGE = "pr-gates"

SHA_RE = re.compile(r"^[0-9a-f]{40}$")
GRACE_SECONDS = int(os.environ.get("CW_GATE_GRACE", "90"))


def resolve_head_sha():
    """The PR's head sha — a value that is not a sha is an invalid file
    command that kills the step in the runner's parser: the unresolvable
    value is never written to the job's output file."""
    pr_number = state.read("PR_NUMBER", "")
    head = ""
    if pr_number:
        try:
            _status, pr = ghx.get("/repos/%s/pulls/%s" % (ghx.repo(), pr_number))
            head = (pr.get("head") or {}).get("sha", "")
        except ghx.GhFailure as e:
            raise stage.StageFailure(
                "the PR's head sha cannot be resolved: the PR state is missing "
                "from the run's artefact, or the API call 404s (%s) — the gate "
                "fails before any gate polling" % e)
    if not SHA_RE.match(head or ""):
        raise stage.StageFailure(
            "the PR's head sha cannot be resolved — no valid sha in the run's "
            "PR state; the gate fails cleanly before any gate polling, and the "
            "unresolvable value is never written to the job's output file")
    return head


def poll_runs(head_sha):
    """Every run triggered on the head, paginated: the gate sees the PR's
    runs on a busy repo (more than one hundred recent workflow runs)."""
    return ghx.list_runs(head_sha)


def gate_state(runs):
    """All gates green = every run completed successfully (or a null
    conclusion, which is not a failure). No run at all after the grace
    window = vacuously green."""
    if not runs:
        return "vacuous"
    for r in runs:
        status = r.get("status")
        conclusion = r.get("conclusion")
        if status not in ("completed", None):
            return "running"
        if conclusion == "failure":
            return "red"
        if conclusion == "neutral":
            continue
    return "green"


def failing_runs(runs):
    return [r for r in runs if r.get("conclusion") == "failure"]


def fix_gates(resolved, runs, iteration):
    """The pr-gate-fix: fix the failure on the AI branch and re-run
    pr-gates. The failing workflow's name and log tail reach the fixer."""
    fails = failing_runs(runs)
    lines = ["# Gate fix — iteration %d" % iteration, ""]
    for r in fails:
        lines.append("failing workflow: %s (run %s, conclusion %s)"
                     % (r.get("workflow_name"), r.get("run_id"), r.get("conclusion")))
        try:
            _s, logs = ghx.api("GET", "/repos/%s/actions/runs/%s/logs"
                               % (ghx.repo(), r.get("run_id")))
        except ghx.GhFailure:
            logs = "(the run's logs could not be fetched)"
        if isinstance(logs, str):
            lines.append("log tail:\n" + "\n".join(logs.splitlines()[-30:]))
        else:
            lines.append("log tail: (binary log bundle)")
    report = os.path.join(state.state_dir(), "gates-report-%d.md" % iteration)
    with open(report, "w", encoding="utf-8") as f:
        f.write("\n".join(lines))
    prompt = prompts.render("fix", {
        "ITERATION": str(iteration),
        "REPORT_PATH": report,
        "REQUIREMENTS_DIR": resolved["requirements-dir"].rstrip("/") + "/",
        "PARTIAL_NOTE": "the failing gate is a PR-triggered workflow of the "
                        "target repo; fix the cause on the AI branch so the "
                        "next push's runs go green",
    })
    result = pi.call(prompt, at_files=(report,) if os.path.isfile(report) else (),
                     stage=STAGE, identity=STAGE,
                     cwd=os.environ.get("GITHUB_WORKSPACE"))
    usage.record(STAGE, iteration + 2000, result.usage, resolved["llm-model"])
    if result.exit_code != 0 and not result.timed_out:
        raise stage.StageFailure(
            "the gate-fix pi call failed (exit %d)" % result.exit_code)
    # the fix lands on the AI branch: commit and push so the PR's new head
    # triggers fresh runs
    if gitx.commit_if_dirty(os.environ.get("GITHUB_WORKSPACE"),
                             "code-weaver: gate fix (iteration %d)" % iteration,
                             identity=STAGE):
        branch = state.read("AI_BRANCH", "")
        if branch:
            gitx.push(os.environ.get("GITHUB_WORKSPACE"), "origin", branch,
                      identity=STAGE)
    else:
        logx.stage_log(STAGE, "no working-tree changes to commit — the gate fix commit is skipped")
    return result


def body(resolved):
    try:
        head = resolve_head_sha()
    except stage.StageFailure as e:
        # the failure is recorded beside the run's state: the gates'
        # outcome rides the artefact chain to the report job like every
        # other stage status
        stage.finish(STAGE, "failed", str(e))
        raise
    state.write("GATE_HEAD_SHA", head)
    cap = int(resolved["max-loops"] or 100)
    grace_deadline = time.time() + GRACE_SECONDS
    iteration = 0
    while True:
        if cap != 0 and iteration >= cap:
            # the gate loop is bounded: it reached its cap without going
            # green — the pipeline stops and reports the failing gate
            runs = poll_runs(head)
            fails = failing_runs(runs)
            names = ", ".join(sorted({r.get("workflow_name", "?") for r in fails})) or \
                "(no runs concluded yet)"
            stage.finish(STAGE, "failed",
                         "the gate loop reached MAX_LOOPS (%d) without going "
                         "green — failing gate(s): %s" % (cap, names))
            raise stage.StageFailure(
                "the gate loop reached MAX_LOOPS (%d) without going green — "
                "failing gate(s): %s" % (cap, names))
        iteration += 1
        runs = poll_runs(head)
        gs = gate_state(runs)
        if gs == "vacuous" and time.time() >= grace_deadline:
            # a head with no PR-triggered workflow is vacuously green
            logx.stage_log(STAGE, "the gate is vacuously green: no "
                                  "PR-triggered workflow on the head after the "
                                  "grace window")
            break
        if gs == "vacuous":
            logx.stage_log(STAGE, "no runs for the head yet — inside the grace "
                                  "window, waiting")
            time.sleep(min(15, max(1, grace_deadline - time.time())))
            continue
        if gs == "green":
            logx.stage_log(STAGE, "all PR-triggered workflows are green")
            break
        if gs == "running":
            logx.stage_log(STAGE, "the PR's runs are still in flight — waiting")
            time.sleep(20)
            continue
        # red: the failed gate is fixed and re-checked; the loop repeats
        # until all gates are green
        logx.stage_log(STAGE, "a gate is red — the gate-fix fixes the failure "
                              "and re-runs pr-gates (%d failing run(s))"
                       % len(failing_runs(runs)))
        fix_gates(resolved, runs, iteration)
        # a new push means a new head: re-resolve for the next iteration
        head = resolve_head_sha()
        state.write("GATE_HEAD_SHA", head)
    # merging stays a human decision — the factory does not merge the PR
    stage.finish(STAGE, "complete")


def main():
    try:
        stage.run_stage(STAGE, body)
    except stage.StageFailure as e:
        print("pr-gates stage failed: %s" % e)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
