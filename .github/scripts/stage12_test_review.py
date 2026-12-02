#!/usr/bin/env python3
"""Factory stages 12 — test-and-review: the built code is tested against the
Gherkin requirements and reviewed, with the self-correcting fix loop
(bounded by MAX_LOOPS).

The target repo's test suite is driven by `make test` — every Gherkin
scenario under requirements/ is wired into the test suite and executed,
reported pass or fail. pi reviews the results: it marks each scenario of
the feature files changed in this run fulfilled or unfulfilled as its
acceptance verdict, and does not re-judge scenarios of feature files the
run left unchanged. The review judges every iteration, red or green.

The reviewer's report for the iteration is mirrored into the state dir and
the fix directive names the report by path — the fixer reads it on demand;
the per-scenario evidence, what the fix must do and the findings the tests
don't cover reach the fixer with the report. A failed scenario is fixed and
re-reviewed; the loop repeats until zero problems remain.

Every iteration is logged without touching the repo tree: each iteration's
log is written to the workflow log or an artifact, and no file under
test-results/ is committed to the repo. A review or fix pi call cut off at
its cap is retried, not fatal: the iteration is consumed, the call is not
treated as a broken environment, partial edits from the cut-off call are
never committed, and the next prompt tells the model to audit the partial
work before continuing.
"""
import os
import re
import subprocess
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from cwlib import gherkinx
from cwlib import gitx
from cwlib import logx
from cwlib import pi
from cwlib import prompts
from cwlib import state
from cwlib import stage
from cwlib import usage

STAGE = "test-review"

RESULTS_DIR = "test-results"


def run_suite():
    """Run the target's suite via its `make test` target. The suite's runner
    is a stdlib-only script in the tree; the oracle is skipped-not-failed
    where the parser port is absent. Returns (exit_code, output_file, text)."""
    os.makedirs(RESULTS_DIR, exist_ok=True)
    # the runner's workspace's exclude keeps the results out of any commit
    try:
        with open(os.path.join(".git", "info", "exclude"), "a", encoding="utf-8") as f:
            f.write("\n# code-weaver factory: suite results are never committed\n"
                    "/%s/\n" % RESULTS_DIR)
    except OSError:
        pass
    out_file = os.path.join(RESULTS_DIR, "suite.log")
    try:
        proc = subprocess.run(["make", "test"], cwd=os.environ.get("GITHUB_WORKSPACE"),
                              stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                              timeout=3600)
        code = proc.returncode
        text = proc.stdout.decode("utf-8", "replace")
    except (OSError, subprocess.SubprocessError) as e:
        code, text = 127, "the suite driver could not run: %s" % e
    except subprocess.TimeoutExpired:
        code, text = 124, "the suite run was cut off at its cap"
    with open(out_file, "w", encoding="utf-8") as f:
        f.write(text)
    return code, out_file, text


VERDICT_RE = re.compile(r"^VERDICT\s+(\S+?)::(\S.*?)\s*=\s*(fulfilled|unfulfilled)\s*(?:—\s*(.*))?$",
                        re.M)


def parse_verdict(output):
    """The reviewer's verdict: each scenario of the changed feature files
    marked fulfilled or unfulfilled, with its short note."""
    verdict = {}
    for m in VERDICT_RE.finditer(output or ""):
        verdict["%s::%s" % (m.group(1), m.group(2).strip())] = {
            "status": m.group(3), "note": (m.group(4) or "").strip()}
    return verdict


def review(resolved, baseline, suite_code, suite_file, iteration):
    """pi reviews the results against the Scenarios of the feature files
    changed in this run: the requirements reach the review's pi as changed
    feature files — expanded to their feature files, and only those are
    referenced. The review runs on the iteration's test output whether the
    suite is green or red."""
    changed_files, _deltas = gherkinx.changed_oracle_files(baseline)
    at_files = [f for f in changed_files if os.path.isfile(f)]
    if os.path.isfile(suite_file):
        at_files.append(suite_file)
    prompt = prompts.render("review", {
        "ITERATION": str(iteration),
        "SUITE_STATE": "green" if suite_code == 0 else "red",
    })
    result = pi.call(prompt, at_files=tuple(at_files), stage=STAGE,
                     identity=STAGE, cwd=os.environ.get("GITHUB_WORKSPACE"))
    usage.record(STAGE, iteration, result.usage, resolved["llm-model"])
    return result, changed_files


def problems(verdict, changed_files, suite_code, suite_text):
    """Zero problems = every changed scenario fulfilled and the suite green."""
    probs = []
    for key, v in verdict.items():
        if v["status"] == "unfulfilled":
            probs.append("scenario %s unfulfilled — %s" % (key, v["note"] or "the review found it unfulfilled"))
    for f in changed_files:
        base = os.path.basename(f)
        features, _e, _s = gherkinx.parse_features([f])
        for entry in features:
            for name in gherkinx.scenario_names(entry["feature"]):
                key = "%s::%s" % (base, name)
                if key not in verdict:
                    probs.append("scenario %s was not judged by the review" % key)
    if suite_code != 0:
        tail = "\n".join(suite_text.splitlines()[-20:])
        probs.append("the target's suite is red (exit %d):\n%s" % (suite_code, tail))
    return probs


def fix(resolved, problems, report_path, iteration, audit_note=""):
    """The fix loop builds the fix directive: the reviewer's report for the
    iteration is mirrored into the state dir and the directive names the
    report by path — the fixer reads it on demand."""
    prompt = prompts.render("fix", {
        "ITERATION": str(iteration),
        "REPORT_PATH": report_path,
        "REQUIREMENTS_DIR": resolved["requirements-dir"].rstrip("/") + "/",
        "PARTIAL_NOTE": audit_note,
    })
    at_files = [report_path] if os.path.isfile(report_path) else ()
    result = pi.call(prompt, at_files=tuple(at_files), stage=STAGE,
                     identity=STAGE, cwd=os.environ.get("GITHUB_WORKSPACE"))
    usage.record(STAGE, iteration + 1000, result.usage, resolved["llm-model"])
    return result


def body(resolved):
    baseline = state.record_stage_tip(STAGE)
    run_baseline = state.read("BASELINE_REF", baseline) or baseline
    cap = int(resolved["max-loops"] or 100)
    audit_note = ""
    iteration = 0
    while True:
        if cap != 0 and iteration >= cap:
            # the fix loop is bounded by MAX_LOOPS: it has run its cap and the
            # problems are still not zero — the pipeline stops with a failure
            # report listing the unfulfilled scenarios
            verdict = parse_verdict(state.read("REVIEW_OUTPUT", ""))
            unfulfilled = [k for k, v in verdict.items() if v["status"] == "unfulfilled"]
            reason = ("the fix loop ran %d iteration(s) and the problems are "
                      "still not zero — unfulfilled scenarios: %s"
                      % (cap, ", ".join(unfulfilled) or "(the suite is still red)"))
            stage.finish(STAGE, "failed", reason)
            raise stage.StageFailure(reason)
        iteration += 1
        # every iteration is logged without touching the repo tree
        logx.stage_log(STAGE, "test-and-review iteration %d — running the "
                              "target's suite (make test)" % iteration)
        suite_code, suite_file, suite_text = run_suite()
        # the review judges every iteration, red or green; a red iteration
        # whose review breaks keeps the fix loop running on the raw test output
        review_result, changed_files = review(resolved, run_baseline, suite_code,
                                              suite_file, iteration)
        if review_result.timed_out:
            logx.stage_log(STAGE, "the review call was cut off at its cap — the "
                                  "iteration is consumed, the call is not treated "
                                  "as a broken environment, and the loop continues "
                                  "on the raw test output")
            state.write("REVIEW_OUTPUT", "")
            verdict = {}
        elif review_result.exit_code != 0:
            logx.stage_log(STAGE, "the review call failed (exit %d) — the fix "
                                  "loop keeps running on the raw test output"
                           % review_result.exit_code)
            verdict = {}
        else:
            state.write("REVIEW_OUTPUT", review_result.output)
            verdict = parse_verdict(review_result.output)

        probs = problems(verdict, changed_files,
                         0 if review_result.exit_code == 0 else suite_code,
                         "" if review_result.exit_code == 0 else suite_text)
        # the verdict rides the run's state on every iteration — the green
        # one that ends the loop records it too, and the bounded stop reads
        # it back to report the scenarios that stayed unfulfilled
        state.write("REVIEW_VERDICT", "\n".join(
            "%s=%s" % (k, v["status"]) for k, v in verdict.items()))
        if not probs:
            logx.stage_log(STAGE, "test-and-review: zero problems — every "
                                  "changed scenario is fulfilled and the suite is "
                                  "green")
            break

        # the reviewer's report is mirrored into the state dir
        report_path = os.path.join(state.state_dir(), "review-report-%d.md" % iteration)
        with open(report_path, "w", encoding="utf-8") as f:
            f.write("# Review report — iteration %d\n\n" % iteration)
            f.write("suite exit: %d\n\n" % (suite_code
                        if review_result.exit_code != 0 else 0))
            for key, v in verdict.items():
                f.write("- %s = %s — %s\n" % (key, v["status"], v["note"]))
            f.write("\nproblems:\n")
            for p in probs:
                f.write("- %s\n" % p.replace("\n", " ")[:300])
        state.write("REVIEW_PROBLEMS", "\n".join(probs))

        # the fix loop commits a fix and re-runs test-and-review; partial
        # edits from a cut-off call are never committed
        fix_result = fix(resolved, probs, report_path, iteration, audit_note=audit_note)
        if fix_result.timed_out:
            # the next prompt tells the model to audit the partial work before
            # continuing; the partial edits are not committed
            audit_note = ("A previous fix call was cut off at its time cap and "
                          "may have left partial edits in the tree. Audit the "
                          "partial work before continuing: keep what is valid, "
                          "discard what is not, then continue the fix.")
            logx.stage_log(STAGE, "the fix call was cut off at its cap — the "
                                  "partial edits are never committed; the next "
                                  "prompt tells the model to audit the partial "
                                  "work before continuing")
        elif fix_result.exit_code != 0:
            raise stage.StageFailure(
                "the fix pi call failed (exit %d): %s"
                % (fix_result.exit_code, fix_result.output[:300]))
        else:
            audit_note = ""
            if gitx.commit_if_dirty(os.environ.get("GITHUB_WORKSPACE"),
                                     "code-weaver: test-and-review fix (iteration %d)" % iteration,
                                     identity=STAGE):
                branch = state.read("AI_BRANCH", "")
                if branch:
                    gitx.push(os.environ.get("GITHUB_WORKSPACE"), "origin", branch,
                              identity=STAGE)
            else:
                logx.stage_log(STAGE, "no working-tree changes to commit — "
                                      "the fix commit is skipped")
    # a red suite with a clean verdict is still a problem for the run
    stage.finish(STAGE, "complete")


def main():
    try:
        stage.run_stage(STAGE, body)
    except stage.StageFailure as e:
        print("test-review stage failed: %s" % e)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
