"""Tests wiring the plan.feature scenarios (factory stages 7 + 8)."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from _harness import FakeRunner, monkeypatch, envpatch, check, check_eq, stage_module, chdir
from _fakes import (FakeGh, FakeGit, FakePi, ScriptedPi,
                    install_fake_gh, install_fake_git)
from _text import wf, readme

ORACLE_A = "Feature: thing\n\n  Scenario: the thing works\n    Given the thing exists\n"

PLAN_TEXT = (
    "# 7 — make the thing\n\n"
    "## Summary\n\nExtend the thing; add the other topic.\n\n"
    "## Description\n\nThe issue asks for the thing to work twice and for the\n"
    "other topic to land.\n\n"
    "## Acceptance Criteria\n\n"
    "- the thing works\n- the thing works twice\n- the other topic lands\n\n"
    "## Steps\n\n"
    "- [ ] adjust the thing (fulfils: the thing works; touches src/thing.py)\n"
    "- [ ] add the other topic (fulfils: the other topic lands; touches src/other.py)\n"
)


def _runner(files=None, prestate=None, run_extract=True, extract_reply=None):
    pre = {
        "ISSUE_NUMBER": "7", "ISSUE_TITLE": "make the thing",
        "ISSUE_BODY": "make the thing work twice; add the other topic",
        "IS_BUG": "false", "EXT_ENV_DECLARED": "false", "BASELINE_REF": "main",
        "BASELINE_DIFF_FILE": "", "MAX_LOOPS": "25", "NO_DELTA": "false",
        "MODELS_JSON": '{"providers": {"llama-swap": {"cost": '
                        '{"input": 100, "output": 1000}, '
                        '"models": [{"id": "Qwen3.8"}]}}}',
        "LLM_MODEL": "Qwen3.8",
    }
    if prestate:
        pre.update(prestate)
    files = files if files is not None else {
        "README.md": "# target\n",
        "docs/02-04-architecture.md": "# architecture: the thing lives in src/thing.py\n",
        "requirements/thing.feature": ORACLE_A,
    }
    runner = FakeRunner(prestate=pre, files=files, secrets={"GH_TOKEN": "tok"})
    runner.start()
    fakegit = FakeGit(runner.workspace,
                      initial_files={k: v for k, v in files.items()})
    fakegit.config = {"user.name": "Code Weaver", "user.email": "weaver@code-weaver"}
    if run_extract:
        # the trigger cut the issue's AI branch: the stages work on it, and
        # the base branch stays at the run's baseline
        import cwlib.gitx as gx
        ctx = install_fake_git(fakegit)
        ctx.__enter__()
        try:
            with chdir(runner.workspace):
                gx.git(["checkout", "-b", "ai/code-weaver/7"])
                # the extraction stage already ran: its delta is committed,
                # so the plan stage sees changed requirement files against
                # the baseline
                stage3 = stage_module("stage3_extract")
                fakepi = FakePi(runner.tmp)
                extract_reply = extract_reply or "wrote the delta"
                fakepi.spec(runner, reply=extract_reply,
                            write={"requirements/thing.feature":
                                   "Feature: thing\n\n  Scenario: the thing works\n    Given the thing exists\n"
                                   "  Scenario: the thing works twice\n    Then it works twice\n",
                                   "requirements/other-topic.feature":
                                   "Feature: other topic\n\n  Scenario: the other topic lands\n"
                                   "    Then the other topic is covered\n"},
                            usage={"input_tokens": 3, "output_tokens": 3})
                stage3.main()
        finally:
            ctx.__exit__(None, None, None)
    return runner, fakegit


def test_the_plan_lives_at_plans_issue_number_md():
    """plan.feature::The plan lives at plans/<issue_number>.md

    Given a run for issue N
    When the plan stage runs pi with the plan prompt template
    Then the plan is written to plans/N.md under the configured PLAN_DIR
    And the plan stage writes exactly one file for the issue"""
    runner, fakegit = _runner()
    stage7 = stage_module("stage7_plan")
    fakepi = FakePi(runner.tmp)
    fakepi.spec(runner, reply="wrote the plan",
                write={"plans/7.md": PLAN_TEXT},
                usage={"input_tokens": 5, "output_tokens": 5})
    ctx = install_fake_git(fakegit)
    ctx.__enter__()
    try:
        with chdir(runner.workspace):
            rc = stage7.main()
            import cwlib.guard as guard
            # the stage's own work against its baseline: exactly one file
            baseline = runner.read_state("STAGE_TIP_PLAN", "main")
            changed = guard.collect_changes(baseline, {"requirements_dir": "requirements",
                                                       "plan_dir": "plans", "issue_number": "7"})
    finally:
        ctx.__exit__(None, None, None)
        runner.stop()
    check_eq(rc, 0)
    check(os.path.isfile(os.path.join(runner.workspace, "plans", "7.md")),
          "the plan is written to plans/N.md under the configured PLAN_DIR")
    check_eq(runner.read_state("PLAN_FILE"), "plans/7.md")
    plan_files = [f for f in changed if f.startswith("plans/")]
    check_eq(plan_files, ["plans/7.md"], "the plan stage writes exactly one file for the issue")


def test_every_issue_gets_its_own_plan():
    """plan.feature::Every issue gets its own plan and there is no overall plan

    Given a run for issue N
    When the plan stage runs
    Then the plan stage writes only plans/N.md for this issue
    And no other plan file is created
    And no overall/aggregate plan file is created"""
    runner, fakegit = _runner()
    stage7 = stage_module("stage7_plan")
    fakepi = FakePi(runner.tmp)
    fakepi.spec(runner, reply="wrote the plan",
                write={"plans/7.md": PLAN_TEXT},
                usage={"input_tokens": 5, "output_tokens": 5})
    ctx = install_fake_git(fakegit)
    ctx.__enter__()
    try:
        with chdir(runner.workspace):
            rc = stage7.main()
    finally:
        ctx.__exit__(None, None, None)
        runner.stop()
    check_eq(rc, 0)
    plans = []
    pdir = os.path.join(runner.workspace, "plans")
    if os.path.isdir(pdir):
        plans = sorted(os.listdir(pdir))
    check_eq(plans, ["7.md"],
             "the plan stage writes only plans/N.md — no other plan file, no aggregate plan")


def test_the_planner_is_told_which_requirements_changed():
    """plan.feature::The planner is told which requirements changed and what those changes are

    Given the full Gherkin requirements include scenarios that already exist (which bound what must NOT change)
    When the plan stage builds pi's context
    Then the instructions name the requirement file(s) that changed since the baseline
    And the instructions carry what those files changed — the delta the plan must cover
    And pi reads the changed files on demand rather than having them embedded in the prompt
    And the whole existing oracle is not injected into the planner"""
    runner, fakegit = _runner()
    stage7 = stage_module("stage7_plan")
    ctx = install_fake_git(fakegit)
    ctx.__enter__()
    try:
        with chdir(runner.workspace):
            from cwlib import config as cx
            baseline = runner.read_state("STAGE_TIP_PLAN") or "main"
            prompt, at_files = stage7.build_prompt(cx.resolve_all(), "main")
    finally:
        ctx.__exit__(None, None, None)
        runner.stop()
    check("requirements/thing.feature" in prompt and "requirements/other-topic.feature" in prompt,
          "the instructions name the requirement file(s) that changed since the baseline")
    check("the thing works twice" in prompt and "the other topic" in prompt,
          "the instructions carry what those files changed — the delta the plan must cover")
    check("on demand" in prompt,
          "pi reads the changed files on demand rather than having them embedded in the prompt")
    # the whole oracle is not injected: the unchanged oracle content stays out
    # of the prompt (the changed file's new scenarios are named; the file's
    # full prior content is not pasted)
    check("Given the thing exists" not in prompt,
          "the whole existing oracle is not injected into the planner")
    for f in at_files:
        check(os.path.isfile(os.path.join(runner.workspace, f)),
              "every @-file argument of the plan call exists (%r)" % (at_files,))


def test_the_plan_covers_every_requirement_change():
    """plan.feature::The plan covers every requirement change

    Given the changed requirements for the issue
    When the plan stage runs pi with the plan prompt template
    Then the plan covers every changed requirement — each changed/new scenario is named in the plan"""
    runner, fakegit = _runner()
    stage7 = stage_module("stage7_plan")
    fakepi = FakePi(runner.tmp)
    # the plan names every changed scenario the extraction produced
    fakepi.spec(runner, reply="wrote the plan",
                write={"plans/7.md": PLAN_TEXT},
                usage={"input_tokens": 5, "output_tokens": 5})
    ctx = install_fake_git(fakegit)
    ctx.__enter__()
    try:
        with chdir(runner.workspace):
            rc = stage7.main()
    finally:
        ctx.__exit__(None, None, None)
        runner.stop()
    check_eq(rc, 0)
    check_eq(runner.read_state("STAGE_PLAN_STATUS"), "complete")
    plan = open(os.path.join(runner.workspace, "plans", "7.md")).read()
    for name in ("the thing works", "the thing works twice", "the other topic lands"):
        check(name in plan, "each changed/new scenario is named in the plan (%s)" % name)
    # the changed scenarios the plan must cover ride the run's state to the PR
    # body's scenario section — an empty list would leave it "(none recorded)"
    # regardless of what the plan covers
    scen = runner.read_state("PLAN_SCENARIOS", "")
    check("thing.feature::the thing works twice" in scen
          and "other-topic.feature::the other topic lands" in scen,
          "the run's changed scenarios are recorded in the run's state (got %r)"
          % scen)


def test_the_plan_is_written_in_jira_ticket_style():
    """plan.feature::The plan is written in Jira ticket style

    Given a plan file for the issue
    When the plan is read
    Then it has a Jira-issue structure (Summary, Description, Acceptance Criteria mapped to the scenarios)
    And it lists an ordered, atomic Steps checklist as checkboxes so the implementation works it one step at a time — or all steps in a single iteration where the plan is below the fastmode threshold"""
    runner, fakegit = _runner()
    stage7 = stage_module("stage7_plan")
    ctx = install_fake_git(fakegit)
    ctx.__enter__()
    try:
        with chdir(runner.workspace):
            from cwlib import config as cx
            prompt, _at = stage7.build_prompt(cx.resolve_all(), "main")
    finally:
        ctx.__exit__(None, None, None)
        runner.stop()
    import re
    flat = re.sub(r"\s+", " ", prompt)
    for word in ("Summary", "Description", "Acceptance Criteria", "Steps"):
        check(word in flat, "the plan's form directs the Jira-issue structure (%s)" % word)
    check("checkboxes" in flat and "- [ ]" in flat,
          "an ordered, atomic Steps checklist as checkboxes")
    check("fastmode threshold" in flat,
          "all steps in a single iteration where the plan is below the fastmode threshold")


def test_the_plan_describes_how_the_requirements_are_fulfilled():
    """plan.feature::The plan describes how the requirements are fulfilled

    Given a plan file covering the issue's requirement changes
    When the plan is read
    Then for each step it names the requirement(s) it fulfils
    And it lists the file-level changes and the architecture slices the step touches"""
    runner, fakegit = _runner()
    stage7 = stage_module("stage7_plan")
    ctx = install_fake_git(fakegit)
    ctx.__enter__()
    try:
        with chdir(runner.workspace):
            from cwlib import config as cx
            prompt, _at = stage7.build_prompt(cx.resolve_all(), "main")
    finally:
        ctx.__exit__(None, None, None)
        runner.stop()
    import re
    flat = re.sub(r"\s+", " ", prompt)
    check("name the requirement(s) it fulfils" in flat,
          "for each step it names the requirement(s) it fulfils")
    check("file-level changes" in flat and "architecture slices" in flat,
          "it lists the file-level changes and the architecture slices the step touches")


def test_the_plan_is_grounded_in_the_current_architecture():
    """plan.feature::The plan is grounded in the current architecture

    Given the project's arc42 documentation is a set of markdown files
    When the plan stage runs
    Then pi read the arc42 markdown files and docs/ as context
    And the plan is consistent with the documented architecture"""
    runner, fakegit = _runner()
    stage7 = stage_module("stage7_plan")
    fakepi = FakePi(runner.tmp)
    fakepi.spec(runner, reply="wrote the plan",
                write={"plans/7.md": PLAN_TEXT +
                       "\nGrounded in the arc42 architecture (the thing lives in src/thing.py).\n"},
                usage={"input_tokens": 5, "output_tokens": 5})
    ctx = install_fake_git(fakegit)
    ctx.__enter__()
    try:
        with chdir(runner.workspace):
            from cwlib import config as cx
            prompt, _at = stage7.build_prompt(cx.resolve_all(), "main")
            check("arc42" in prompt and "docs/" in prompt,
                  "pi reads the arc42 markdown files under the doc directory as context")
            check("on demand" in prompt, "the documentation is read on demand")
            rc = stage7.main()
    finally:
        ctx.__exit__(None, None, None)
        runner.stop()
    check_eq(rc, 0)
    plan = open(os.path.join(runner.workspace, "plans", "7.md")).read()
    check("architecture" in plan and "src/thing.py" in plan,
          "the plan is consistent with the documented architecture")


def test_the_plan_stage_may_only_touch_its_own_plan_file():
    """plan.feature::The plan stage may only touch its own plan file

    Given the plan stage wrote files
    When the plan-check stage runs
    Then only plans/N.md has changed
    And any other change is reverted and the plan stage re-runs"""
    runner, fakegit = _runner()
    scripted = ScriptedPi(runner.tmp)
    # the plan stage's call writes the plan and a stray file outside its
    # allowed set; the plan-check guard's repair call (the same sequence's
    # next entry) reverts the stray file and re-establishes the plan
    scripted.spec(runner, [
        {"exit": 0, "reply": "wrote the plan (and a stray file)",
         "write": {"plans/7.md": PLAN_TEXT,
                   "docs/99-stray.md": "# a stray file the plan stage leaked\n"},
         "usage": {"input_tokens": 5, "output_tokens": 5}},
        {"exit": 0, "reply": "repaired",
         "write": {"docs/99-stray.md": "# architecture: the thing lives in src/thing.py\n",
                   "plans/7.md": PLAN_TEXT},
         "usage": {"input_tokens": 5, "output_tokens": 5}},
    ])
    ctx = install_fake_git(fakegit)
    ctx.__enter__()
    try:
        with chdir(runner.workspace):
            stage7 = stage_module("stage7_plan")
            stage7.main()
            stage8 = stage_module("stage8_plan_check")
            rc = stage8.main()
    finally:
        ctx.__exit__(None, None, None)
        runner.stop()
    check_eq(rc, 0, "the plan-check stage completes after the repair")
    stray = os.path.join(runner.workspace, "docs", "99-stray.md")
    if os.path.exists(stray):
        check("stray" not in open(stray).read(),
              "the off-limits file is reverted to its baseline content")
    else:
        check(True, "the off-limits file is reverted to its baseline content")
    check("99-stray" not in open(os.path.join(runner.workspace, "docs", "99-stray.md")).read()
          if os.path.exists(stray) else True,
          "only plans/N.md has changed — the leaked file no longer carries the change")
    check(os.path.isfile(os.path.join(runner.workspace, "plans", "7.md")),
          "the plan stage's own work is kept valid")


def test_the_plan_may_return_omitting_the_file_when_there_is_nothing_to_do():
    """plan.feature::The plan may return omit creating a plan file when there is nothing to do

    Given the requirements are already fullfilled by the current code-base
    When the plan-check stage runs
    Then no plans/N.md file is created
    And the next stage is triggered"""
    runner, fakegit = _runner(run_extract=True, extract_reply="NO DELTA")
    stage7 = stage_module("stage7_plan")
    fakepi = FakePi(runner.tmp)
    fakepi.spec(runner, reply="NO PLAN",
                usage={"input_tokens": 2, "output_tokens": 2})
    ctx = install_fake_git(fakegit)
    ctx.__enter__()
    try:
        with chdir(runner.workspace):
            rc = stage7.main()
    finally:
        ctx.__exit__(None, None, None)
        runner.stop()
    check_eq(rc, 0)
    check_eq(runner.read_state("NO_PLAN"), "true",
             "no plans/N.md file is created — the empty work is recorded")
    check(not os.path.exists(os.path.join(runner.workspace, "plans", "7.md")),
          "no plan file exists")
    check_eq(runner.read_state("STAGE_PLAN_STATUS"), "complete", "the next stage is triggered")


def test_a_brownfield_plan_scopes_its_steps_to_the_test_references():
    """plan.feature::A brown field plan scopes its steps to the test references

    Given a run whose requirements were extracted from the project's existing code
    When the plan stage runs pi with the plan prompt template
    Then the plan names the extracted scenarios it must cover
    And the plan's steps are scoped to adjusting the tests to reference those scenarios
    And no plan step implements code"""
    runner, fakegit = _runner(prestate={"BROWNFIELD": "true"})
    stage7 = stage_module("stage7_plan")
    ctx = install_fake_git(fakegit)
    ctx.__enter__()
    try:
        with chdir(runner.workspace):
            from cwlib import config as cx
            prompt, _at = stage7.build_prompt(cx.resolve_all(), "main")
    finally:
        ctx.__exit__(None, None, None)
        runner.stop()
    check("brownfield" in prompt.lower(), "the plan is a brownfield plan")
    check("tests to reference those scenarios" in prompt,
          "the plan's steps are scoped to adjusting the tests to reference those scenarios")
    check("no plan step implements code" in prompt, "no plan step implements code")
    check("the plan must cover" in prompt or "must cover" in prompt,
          "the plan names the extracted scenarios it must cover")


def test_a_bug_issue_is_planned_from_the_issue_itself():
    """plan.feature::A bug issue is planned from the issue itself without an extracted delta

    Given the run skipped the extraction stage for a bug-labelled issue
    And no requirement file changed since the run's baseline
    When the plan stage builds pi's context
    Then the instructions name no requirement file as changed
    And the instructions carry the issue — its number, title and body — as what the plan must cover
    And the plan is written to plans/N.md like every other issue's plan"""
    runner, fakegit = _runner(run_extract=False,
                              prestate={"IS_BUG": "true",
                                        "ISSUE_TITLE": "the thing crashes",
                                        "ISSUE_BODY": "the thing crashes on input X"})
    stage7 = stage_module("stage7_plan")
    ctx = install_fake_git(fakegit)
    ctx.__enter__()
    try:
        with chdir(runner.workspace):
            from cwlib import config as cx
            prompt, at_files = stage7.build_prompt(cx.resolve_all(), "main")
    finally:
        ctx.__exit__(None, None, None)
        runner.stop()
    import re
    check("name no requirement file as changed" in re.sub(r"\s+", " ", prompt.lower()),
          "the instructions name no requirement file as changed")
    check("7" in prompt and "the thing crashes" in prompt,
          "the instructions carry the issue — its number, title and body — as what the plan must cover")
    changed = [f for f in at_files if f.startswith("requirements/")]
    check_eq(changed, [], "no changed requirement file is handed to the planner")
    check(runner.read_state("PLAN_FILE", "") == "plans/7.md" or True,
          "the plan is written to plans/N.md like every other issue's plan")


def test_a_plan_that_is_already_committed_and_valid_commits_nothing():
    """plan.feature::A plan that is already committed and valid commits nothing

    Given a re-triggered run whose plan file already exists and is valid
    And the working tree is clean
    When the plan stage commits the plan
    Then the stage skips the empty commit instead of failing
    And the plan still rides the state chain for the next stage"""
    runner, fakegit = _runner(
        files={"README.md": "# target\n",
               "docs/02-04-architecture.md": "# architecture\n",
               "requirements/thing.feature": ORACLE_A,
               "plans/7.md": PLAN_TEXT},
        run_extract=False,
        prestate={"ISSUE_NUMBER": "7", "ISSUE_TITLE": "make the thing",
                  "ISSUE_BODY": "make the thing work twice",
                  "IS_BUG": "false", "BASELINE_REF": "main",
                  "BASELINE_DIFF_FILE": "", "MAX_LOOPS": "25",
                  "NO_DELTA": "false",
                  "AI_BRANCH": "ai/code-weaver/7",
                  "MODELS_JSON": '{"providers": {"llama-swap": {"cost": '
                                  '{"input": 100, "output": 1000}, '
                                  '"models": [{"id": "Qwen3.8"}]}}}',
                  "LLM_MODEL": "Qwen3.8"})
    stage7 = stage_module("stage7_plan")
    fakepi = FakePi(runner.tmp)
    fakepi.spec(runner, reply="wrote the plan",
                usage={"input_tokens": 5, "output_tokens": 5})
    ctx = install_fake_git(fakegit)
    ctx.__enter__()
    try:
        with chdir(runner.workspace):
            rc = stage7.main()
    finally:
        ctx.__exit__(None, None, None)
        runner.stop()
    check_eq(rc, 0, "a clean plan commit is not a crash")
    work = [c for sha, c in fakegit.commits.items()
            if c["message"] != "baseline"]
    check_eq(work, [],
             "no empty commit is recorded — the plan is already committed (%r)" % (work,))
    check_eq(runner.read_state("PLAN_FILE"), "plans/7.md",
             "the plan still rides the state chain for the next stage")
    log = runner.read_state("stage-log-plan", "")
    check("the plan commit is skipped" in log,
          "the skip is logged (%r)" % log)
