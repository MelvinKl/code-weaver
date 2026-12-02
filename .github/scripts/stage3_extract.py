#!/usr/bin/env python3
"""Factory stage 3 — requirement-extraction: derive the delta requirements
from the target project itself (arc42 markdown files + git diff +
docs/README) and write them as Gherkin.

The oracle reaches the extractor as its directory, not a file list: pi
decides for itself which oracle files the delta touches. The stage runs the
bounded generation loop: a failed validation feeds the parser's verdict back
into the next attempt; an empty model response does not consume the loop
budget (the retry tolerance is itself bounded); a pi call cut off at its
time cap is retried, not treated as a broken environment — the partial
output is committed and judged like any other iteration.
"""
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from cwlib import gherkinx
from cwlib import guard
from cwlib import logx
from cwlib import pi
from cwlib import prompts
from cwlib import state
from cwlib import stage
from cwlib import usage

STAGE = "extract"


def oracle_present(resolved):
    return os.path.isdir(os.path.join(resolved["requirements-dir"]))


def build_prompt(resolved, repair_feedback=""):
    """Assemble the extraction call: the instructions name the requirements
    directory as the oracle's location; the instructions list no requirement
    file by name; every @-file argument of the call is a file that exists —
    a directory is never an @-argument."""
    req_dir = resolved["requirements-dir"].rstrip("/")
    issue_number = state.read("ISSUE_NUMBER", "")
    issue_title = state.read("ISSUE_TITLE", "")
    issue_body = state.read("ISSUE_BODY", "")
    doc_dir = resolved["doc-dir"].rstrip("/")

    at_files = []
    readme = os.path.join("README.md")
    if os.path.isfile(readme):
        at_files.append(readme)
    diff_file = state.read("BASELINE_DIFF_FILE")
    if diff_file and os.path.isfile(diff_file):
        at_files.append(diff_file)

    source_note = ""
    if not oracle_present(resolved):
        source_note = (
            "This is a first-time run on a project with no requirements "
            "directory: derive the FULL requirement set from the project's "
            "current code, documentation and tests. A source the project does "
            "not have is skipped rather than failing the extraction, and the "
            "requirements you write create the requirements directory.")

    body_text = issue_body.strip() or "(the issue body is empty)"
    return prompts.render("extract", {
        "ISSUE_NUMBER": issue_number,
        "ISSUE_TITLE": issue_title,
        "ISSUE_BODY": body_text,
        "REQUIREMENTS_DIR": req_dir + "/",
        "DOC_DIR": doc_dir + "/",
        "REPAIR_FEEDBACK": repair_feedback or source_note,
    }), tuple(at_files)


def validate(resolved):
    """Check the oracle against the official Gherkin parser: every changed
    file is valid, parseable Gherkin; a failed validation returns the
    parser's complaint, fed back into the next attempt."""
    files = gherkinx.list_oracle()
    _features, errors, skipped = gherkinx.parse_features(files)
    if skipped:
        return None, True  # the oracle is skipped-not-failed where the parser port is absent
    if not errors:
        return None, False
    lines = ["the official Gherkin parser rejected the generated files:"]
    for (f, line, msg) in errors:
        lines.append("  %s (line %d): %s" % (f, line, msg))
    lines.append(
        "Repair the files against those exact errors: every line of a feature "
        "file is a Gherkin keyword line or blank — no markdown, no prose, no "
        "scratchpad text is present.")
    return "\n".join(lines), False


def write_result(resolved, result, iteration):
    """Judge one iteration's output. Returns (problems, no_delta)."""
    req_dir = resolved["requirements-dir"].rstrip("/")
    changed = guard.collect_changes(state.read("STAGE_TIP_%s" % STAGE.upper(), "HEAD"),
                                    {"requirements_dir": req_dir, "plan_dir": "",
                                     "issue_number": ""})
    req_changed = [f for f in changed if f.startswith(req_dir + "/")]
    if not result.output.strip() and not req_changed:
        # the model returned no output and changed no file — the caller
        # retries the same iteration without counting against the cap
        return None, None
    if "NO DELTA" in result.output:
        return None, True
    problems = []
    if not req_changed:
        problems.append("the model produced no requirement files — the delta "
                        "did not land under %s/" % req_dir)
    feedback, skipped = validate(resolved)
    if not skipped and feedback:
        problems.append(feedback)
    return (problems or None), False


def body(resolved):
    # a bug-labelled run skips the extraction stage
    if state.read("IS_BUG") == "true":
        stage.finish(STAGE, "skipped", "bug-labelled issue — the extraction stage is skipped")
        return

    baseline = state.record_stage_tip(STAGE)
    cap = int(resolved["max-loops"] or 100)
    EMPTY_TOLERANCE = 2

    iteration = 0
    feedback = ""
    while True:
        if cap != 0 and iteration >= cap:
            raise stage.StageFailure(
                "the extraction loop reached its cap of %d iterations and the "
                "delta is still unvalidated" % cap)
        iteration += 1
        prompt, at_files = build_prompt(resolved, repair_feedback=feedback)
        logx.stage_log(STAGE, "extraction iteration %d — calling pi (the "
                               "instructions name the oracle directory; pi picks "
                               "the relevant files; %d @-file argument(s))"
                       % (iteration, len(at_files)))
        empty_retries = 0
        while True:
            result = pi.call(prompt, at_files=at_files, stage=STAGE,
                             identity=STAGE, cwd=os.environ.get("GITHUB_WORKSPACE"))
            usage.record(STAGE, iteration, result.usage, resolved["llm-model"])
            if result.timed_out:
                logx.stage_log(STAGE, "the pi call was cut off at its time cap "
                                      "(exit 124) — the stage does not fail on the "
                                      "grounds of a broken environment; the partial "
                                      "output is committed and judged like any other "
                                      "iteration; the loop retries the model within "
                                      "its bounded budget")
                problems, no_delta = write_result(resolved, result, iteration)
                if problems is None and no_delta is None:
                    # the cap cut the call off before it delivered anything:
                    # the same iteration is retried within the bounded budget
                    continue
                # the partial output is judged like any other iteration: a
                # clean partial completes the loop, a failed validation feeds
                # its complaint into the next iteration
                break
            if result.exit_code != 0:
                if not result.output.strip():
                    # a dropped stream, not a broken environment: retry the
                    # iteration, consuming the budget only where the failure
                    # produced output; the empty-response tolerance is bounded
                    empty_retries += 1
                    if empty_retries > EMPTY_TOLERANCE:
                        raise stage.StageFailure(
                            "model kept returning empty output — the bounded "
                            "retry tolerance (%d) is exhausted" % EMPTY_TOLERANCE
                            + (" — pi stderr: %s" % result.stderr.strip()[:500]
                               if result.stderr.strip() else ""))
                    logx.stage_log(STAGE, "empty model response changed no file — "
                                           "the same iteration is retried without "
                                           "counting against the cap (tolerance "
                                           "bounded at %d)" % EMPTY_TOLERANCE)
                    continue
                raise stage.StageFailure(
                    "the pi call failed (exit %d) with output: %s"
                    % (result.exit_code, result.output[:300]))
            problems, no_delta = write_result(resolved, result, iteration)
            if problems is None and no_delta is None:
                # empty output and no file change: the same iteration is
                # retried without counting against the cap
                empty_retries += 1
                if empty_retries > EMPTY_TOLERANCE:
                    raise stage.StageFailure(
                        "model kept returning empty output — the bounded "
                        "retry tolerance (%d) is exhausted" % EMPTY_TOLERANCE
                        + (" — pi stderr: %s" % result.stderr.strip()[:500]
                           if result.stderr.strip() else ""))
                logx.stage_log(STAGE, "empty model response — the same iteration "
                                       "is retried without counting against the cap "
                                       "(tolerance bounded at %d)" % EMPTY_TOLERANCE)
                continue
            break
        if no_delta:
            # an empty issue body does not produce invented requirements
            state.write("NO_DELTA", "true")
            logx.stage_log(STAGE, "no delta requirements — the factory reports "
                                   "and stops cleanly")
            stage.finish(STAGE, "complete", "no delta requirements")
            return
        if problems:
            # a failed validation feeds the parser's verdict back into the
            # next attempt; the model repairs the file against that exact error
            feedback = "\n\n## The parser's verdict from the previous attempt\n\n%s\n" % problems[0] if len(problems) == 1 else \
                       "\n\n## The parser's verdict from the previous attempt\n\n%s\n" % "\n".join(problems)
            logx.stage_log(STAGE, "iteration %d left problems — the next prompt "
                                   "carries the parser's complaint" % iteration)
            continue
        break

    # the delta landed: idempotent, in place — re-running extraction on
    # unchanged input updates the same requirement file in place (named after
    # the topic the delta covers); no duplicate requirement files fork
    from cwlib import gitx
    if gitx.commit_if_dirty(os.environ.get("GITHUB_WORKSPACE"),
                            "code-weaver: extraction for issue %s" % state.read("ISSUE_NUMBER", ""),
                            identity=STAGE):
        branch = state.read("AI_BRANCH", "")
        if branch:
            gitx.push(os.environ.get("GITHUB_WORKSPACE"), "origin", branch, identity=STAGE)
    else:
        logx.stage_log(STAGE, "no working-tree changes to commit — the extraction commit is skipped")
    changed = guard.collect_changes(baseline, {"requirements_dir": resolved["requirements-dir"],
                                               "plan_dir": "", "issue_number": ""})
    req_changed = [f for f in changed if f.startswith(resolved["requirements-dir"].rstrip("/") + "/")]
    state.write("EXTRACT_CHANGED", "\n".join(req_changed))
    stage.finish(STAGE, "complete")


def main():
    try:
        stage.run_stage(STAGE, body)
    except stage.StageFailure as e:
        # the failure is recorded beside the run's state: the outcome rides
        # the artefact chain to the report job like every other stage status
        stage.finish(STAGE, "failed", str(e))
        print("extract stage failed: %s" % e)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
