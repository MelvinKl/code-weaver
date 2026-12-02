#!/usr/bin/env python3
"""Factory stage 7 — planning: one Jira-ticket-style plan per issue, at
plans/<issue_number>.md.

The planner is told which requirement files changed and what those changes
are (the whole oracle is not handed to it); the plan covers every changed
requirement — each changed/new scenario is named in the plan — and is
grounded in the current architecture (pi reads the arc42 markdown files and
docs/ as context). The plan is written in Jira ticket style with an ordered,
atomic Steps checklist. A bug issue is planned from the issue itself without
an extracted delta. The plan may return without creating a plan file when
there is nothing to do — the next stage is triggered on the empty work.
"""
import os
import re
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

STAGE = "plan"

PLAN_TEMPLATE = """# {{ISSUE_NUMBER}} — {{ISSUE_TITLE}}

## Summary

{{SUMMARY}}

## Description

{{DESCRIPTION}}

## Acceptance Criteria

{{ACCEPTANCE}}

## Steps

{{STEPS}}
"""


def plan_file(resolved):
    return "%s/%s.md" % (resolved["plan-dir"].rstrip("/"),
                         state.read("ISSUE_NUMBER", ""))


def changed_scenarios(resolved, baseline):
    """The changed requirements for the issue: the scenario names of the
    changed feature files, and what those files changed — the delta the plan
    must cover. A bug issue with no requirement change is planned from the
    issue itself: the instructions name no requirement file as changed and
    carry the issue as what the plan must cover."""
    changed_files, deltas = gherkinx.changed_oracle_files(baseline)
    scenarios = []
    # changed_oracle_files returns repo-relative paths that already carry the
    # oracle dir — joining the configured dir again would double the prefix
    # and the parse would read no file
    features, _errors, skipped = gherkinx.parse_features(
        list(changed_files) or None)
    for entry in features:
        for name in gherkinx.scenario_names(entry["feature"]):
            scenarios.append("%s::%s" % (os.path.basename(entry["file"]), name))
    delta_text = "\n".join(d for d in deltas if d.strip())
    return changed_files, delta_text, scenarios


def build_prompt(resolved, baseline, feedback=""):
    """The instructions name the requirement file(s) that changed since the
    baseline and carry what those files changed — the delta the plan must
    cover; pi reads the changed files on demand rather than having them
    embedded in the prompt, and the whole existing oracle is not injected
    into the planner."""
    issue_number = state.read("ISSUE_NUMBER", "")
    issue_title = state.read("ISSUE_TITLE", "")
    issue_body = state.read("ISSUE_BODY", "") or "(the issue body is empty)"
    doc_dir = resolved["doc-dir"].rstrip("/")
    is_bug = state.read("IS_BUG") == "true"
    no_delta = state.read("NO_DELTA") == "true"

    changed_files, delta_text, scenarios = changed_scenarios(resolved, baseline)

    if is_bug and not changed_files:
        coverage = (
            "This is a bug-labelled issue: the run skipped the extraction "
            "stage, and no requirement file changed since the baseline. Name "
            "no requirement file as changed. The plan must cover the issue "
            "itself — its number, title and body — as what the plan must "
            "cover.")
        at_files = []
        if os.path.isfile("README.md"):
            at_files.append("README.md")
    else:
        names = "\n".join("- %s" % s for s in scenarios) or \
            "(no changed requirement files — where the requirements are " \
            "already fulfilled by the current code-base, return without " \
            "creating the plan file and reply with exactly: NO PLAN)"
        coverage = (
            "The changed requirement files and what those files changed — "
            "the delta the plan must cover:\n\n%s\n\nChanged files:\n%s"
            % (delta_text or "(no diff)", "\n".join("- " + f for f in changed_files) or "(none)"))
        at_files = [f for f in changed_files if os.path.isfile(f)]
        if os.path.isfile("README.md"):
            at_files.append("README.md")

    brownfield = ""
    if state.read("IS_BUG") == "false" and not changed_files and no_delta:
        brownfield = ""
    if state.read("BROWNFIELD") == "true":
        brownfield = (
            "This is a brownfield run whose requirements were extracted from "
            "the project's existing code. Name the extracted scenarios the "
            "plan must cover, and scope the plan's steps to adjusting the "
            "tests to reference those scenarios — no plan step implements "
            "code.")

    values = {
        "ISSUE_NUMBER": issue_number,
        "ISSUE_TITLE": issue_title,
        "ISSUE_BODY": issue_body,
        "PLAN_FILE": plan_file(resolved),
        "DOC_DIR": doc_dir + "/",
        "CHANGED_REQUIREMENTS": coverage,
        "CHANGED_FILES": "\n".join("- " + f for f in changed_files) or "(none)",
        "BROWNFIELD_NOTE": brownfield,
        "BUG_NOTE": ("\nThe issue carries the bug label: the run skipped the "
                     "extraction stage, so the plan is built from the issue "
                     "itself without an extracted delta." if is_bug else ""),
    }
    if feedback:
        values["CHANGED_REQUIREMENTS"] += "\n\n## Feedback from the previous attempt\n\n%s" % feedback
    return prompts.render("plan", values), tuple(at_files)


def validate_plan(resolved, baseline, scenarios):
    """The plan covers every requirement change — each changed/new scenario
    is named in the plan — and it has the Jira-ticket structure with an
    ordered Steps checklist."""
    problems = []
    pf = plan_file(resolved)
    if not os.path.isfile(pf):
        return problems
    text = open(pf, "r", encoding="utf-8").read()
    for heading in ("## Summary", "## Description", "## Acceptance Criteria", "## Steps"):
        if heading not in text:
            problems.append("the plan is missing %s" % heading)
    if not re.search(r"^- \[[ x]\] ", text, re.M):
        problems.append("the plan's Steps checklist has no checkbox steps — the "
                        "implementation works it one step at a time")
    for s in scenarios:
        if s.split("::", 1)[-1] not in text:
            problems.append("the plan does not name the changed scenario %s" % s)
    return problems


def body(resolved):
    baseline = state.record_stage_tip(STAGE)
    # the planner is told which requirement files changed since the run's
    # baseline (and what those changes are) — the whole oracle is not
    # handed to it
    run_baseline = state.read("BASELINE_REF", baseline) or baseline
    issue_number = state.read("ISSUE_NUMBER", "")
    cap = int(resolved["max-loops"] or 100)
    iteration = 0
    feedback = ""
    while True:
        if cap != 0 and iteration >= cap:
            raise stage.StageFailure(
                "the plan loop reached its cap of %d iterations and the plan is "
                "still unvalidated" % cap)
        iteration += 1
        prompt, at_files = build_prompt(resolved, run_baseline, feedback=feedback)
        result = pi.call(prompt, at_files=at_files, stage=STAGE,
                         identity=STAGE, cwd=os.environ.get("GITHUB_WORKSPACE"))
        usage.record(STAGE, iteration, result.usage, resolved["llm-model"])
        if result.timed_out:
            logx.stage_log(STAGE, "the pi call was cut off at its time cap "
                                  "(exit 124) — the partial output is judged "
                                  "like any other iteration; the loop retries "
                                  "within its bounded budget")
        elif result.exit_code != 0:
            if not result.output.strip():
                iteration -= 1  # the same iteration is retried without counting
                continue
            raise stage.StageFailure(
                "the plan pi call failed (exit %d)" % result.exit_code)
        pf = plan_file(resolved)
        changed_files, delta_text, scenarios = changed_scenarios(resolved, run_baseline)
        if not os.path.isfile(pf):
            nothing = ("NO PLAN" in result.output
                       or state.read("NO_DELTA") == "true"
                       or not changed_files)
            if not nothing:
                feedback = ("the plan file %s was not created, yet there is "
                             "work to plan (the changed requirements are not "
                             "already fulfilled): create it" % pf)
                logx.stage_log(STAGE, "iteration %d wrote no plan file although "
                                       "there is work to plan — the next prompt "
                                       "carries the complaint" % iteration)
                continue
            # the plan may return omitting creating a plan file when there is
            # nothing to do — the next stage is triggered
            state.write("NO_PLAN", "true")
            logx.stage_log(STAGE, "nothing to plan — the requirements are "
                                   "already fulfilled by the current code-base; "
                                   "no plan file created, the next stage is "
                                   "triggered")
            break
        problems = validate_plan(resolved, run_baseline, scenarios)
        if problems:
            feedback = "\n".join("- " + p for p in problems)
            logx.stage_log(STAGE, "iteration %d left problems — the next prompt "
                                   "carries them" % iteration)
            continue
        break

    if state.read("NO_PLAN") != "true":
        if gitx.commit_if_dirty(os.environ.get("GITHUB_WORKSPACE"),
                                "code-weaver: plan for issue %s" % issue_number,
                                identity=STAGE):
            branch = state.read("AI_BRANCH", "")
            if branch:
                gitx.push(os.environ.get("GITHUB_WORKSPACE"), "origin", branch,
                          identity=STAGE)
        else:
            logx.stage_log(STAGE, "no working-tree changes to commit — the plan commit is skipped")
        changed_files, _d, scenarios = changed_scenarios(resolved, run_baseline)
        state.write("PLAN_FILE", plan_file(resolved))
        state.write("PLAN_SCENARIOS", "\n".join(scenarios))
    stage.finish(STAGE, "complete")


def main():
    try:
        stage.run_stage(STAGE, body)
    except stage.StageFailure as e:
        print("plan stage failed: %s" % e)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
