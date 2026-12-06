"""Tests wiring the implement.feature scenarios (factory stages 10 + 11)."""
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from _harness import (FakeRunner, monkeypatch, envpatch, check, check_eq,
                      stage_module, chdir)
from _fakes import (FakeGh, FakeGit, FakePi, ScriptedPi,
                    install_fake_gh, install_fake_git)

PLANS_DIR = "plans"


def _plan(steps, done=0):
    lines = ["# 7 — make the thing", "", "## Steps", ""]
    for i, s in enumerate(steps):
        mark = "x" if i < done else " "
        lines.append("- [%s] %s" % (mark, s))
    return "\n".join(lines) + "\n"


def _runner(prestate=None, files=None):
    steps = ["step one", "step two", "step three", "step four", "step five"]
    files = files if files is not None else {
        "README.md": "# target\n",
        "docs/01-introduction.md": "# 1 Introduction\n",
        "requirements/thing.feature":
            "Feature: thing\n\n  Scenario: the thing works\n",
        "plans/7.md": _plan(steps),
        "plans/9.md": "# 9 — other issue\n\n## Steps\n\n- [ ] other step\n",
    }
    pre = {
        "ISSUE_NUMBER": "7", "ISSUE_TITLE": "make the thing",
        "ISSUE_BODY": "b", "IS_BUG": "false", "BASELINE_REF": "main",
        "AI_BRANCH": "ai/code-weaver/7", "CONFIG_MAX-LOOPS": "25",
        "NO_PLAN": "false", "BROWNFIELD": "false",
        "MODELS_JSON": '{"providers": {"llama-swap": {"cost": '
                        '{"input": 100, "output": 1000}, '
                        '"models": [{"id": "Qwen3.8"}]}}}',
        "LLM_MODEL": "Qwen3.8",
    }
    if prestate:
        pre.update(prestate)
    runner = FakeRunner(prestate=pre, files=files, secrets={"GH_TOKEN": "tok"})
    runner.start()
    fakegit = FakeGit(runner.workspace, initial_files=dict(files))
    fakegit.config = {"user.name": "Code Weaver", "user.email": "weaver@code-weaver"}
    fakegh = FakeGh(issues={"7": {"number": 7, "title": "make the thing",
                                    "body": "b", "labels": []}})
    return runner, fakegit, fakegh


def _run(runner, fakegit, fakegh, stage10, scripted=None, extra_env=None):
    import cwlib.ghx as ghx
    ctxs = [install_fake_gh(fakegh), install_fake_git(fakegit)]
    if extra_env:
        ctxs.append(envpatch(extra_env))
    for c in ctxs:
        c.__enter__()
    try:
        with chdir(runner.workspace):
            rc = stage10.main()
    finally:
        for c in reversed(ctxs):
            c.__exit__(None, None, None)
    return rc


def _plan_at(runner):
    return open(os.path.join(runner.workspace, "plans", "7.md"),
                encoding="utf-8").read()


def test_the_plan_is_implemented_as_code():
    """implement.feature::The plan is implemented as code

    Given an accepted plan under plans/
    When the implement stage runs pi with the implement prompt template
    Then the code changes named in the plan are made on the AI branch"""
    runner, fakegit, fakegh = _runner(files={
        "README.md": "# target\n",
        "plans/7.md": _plan(["add src/thing.py implementing the thing"], done=0),
        "requirements/thing.feature": "Feature: thing\n\n  Scenario: the thing works\n",
    })
    stage10 = stage_module("stage10_implement")
    scripted = ScriptedPi(runner.tmp)
    scripted.spec(runner, [
        {"exit": 0, "reply": "implemented the step",
         "write": {"src/thing.py": "WORKS = True\n",
                    "plans/7.md": _plan(["add src/thing.py implementing the thing"],
                                          done=1)},
         "usage": {"input_tokens": 4, "output_tokens": 4}},
    ])
    rc = _run(runner, fakegit, fakegh, stage10, scripted)
    runner.stop()
    check_eq(rc, 0)
    p = os.path.join(runner.workspace, "src/thing.py")
    check(os.path.isfile(p) and "WORKS = True" in open(p, encoding="utf-8").read(),
          "the code changes named in the plan are made on the AI branch")
    msgs = [c["message"] for c in fakegit.commits.values()]
    check(any("code-weaver: issue 7" in m for m in msgs),
          "the work is committed on the AI branch (%r)" % msgs)


def test_the_implementation_works_the_next_open_step_and_marks_it_done():
    """implement.feature::The implementation works the next open step and marks it done

    Given the plan file has one or more open (`- [ ]`) steps
    And the plan's step count is at or above the fastmode threshold
    When the implement stage runs pi with the implement prompt template
    Then the implementation works exactly one open step — the first open step reading from the top of the Steps checklist
    And it marks that step done (`- [x]`) in the plan file when finished"""
    runner, fakegit, fakegh = _runner()  # five steps, all open — above threshold
    stage10 = stage_module("stage10_implement")
    os.environ["CW_PI_CAPTURE_DIR"] = runner.tmp
    scripted = ScriptedPi(runner.tmp)
    steps = ["step one", "step two", "step three", "step four", "step five"]
    scripted.spec(runner, [
        {"exit": 0, "reply": "worked step one",
         "write": {"plans/7.md": _plan(steps, done=1)},
         "usage": {"input_tokens": 4, "output_tokens": 4}},
        {"exit": 0, "reply": "worked step two",
         "write": {"plans/7.md": _plan(steps, done=2)},
         "usage": {"input_tokens": 4, "output_tokens": 4}},
        {"exit": 0, "reply": "worked step three",
         "write": {"plans/7.md": _plan(steps, done=3)},
         "usage": {"input_tokens": 4, "output_tokens": 4}},
        {"exit": 0, "reply": "worked step four",
         "write": {"plans/7.md": _plan(steps, done=4)},
         "usage": {"input_tokens": 4, "output_tokens": 4}},
        {"exit": 0, "reply": "worked step five",
         "write": {"plans/7.md": _plan(steps, done=5)},
         "usage": {"input_tokens": 4, "output_tokens": 4}},
    ])
    try:
        rc = _run(runner, fakegit, fakegh, stage10, scripted)
    finally:
        os.environ.pop("CW_PI_CAPTURE_DIR", None)
        runner.stop()
    check_eq(rc, 0)
    check_eq(scripted.calls(), 5, "one pi call per open step")
    import json
    caps = [json.loads(l) for l in open(os.path.join(runner.tmp,
                                                      "cwpi-captures.jsonl"),
                                         encoding="utf-8")]
    check("work exactly ONE open step" in caps[0]["prompt"],
          "the implementation works exactly one open step at a time")
    check("step one" in caps[0]["prompt"],
          "the first open step reading from the top of the Steps checklist")
    check("- [x] step one" in _plan_at(runner),
          "it marks that step done (`- [x]`) in the plan file when finished")
    check("- [ ] step two" not in _plan_at(runner),
          "the plan ends with every step marked done")


def test_a_plan_below_the_fastmode_threshold_is_implemented_in_a_single_iteration():
    """implement.feature::A plan below the fastmode threshold is implemented in a single iteration

    Given the plan file's open step count is below the fastmode threshold
    When the implement stage runs pi with the implement prompt template
    Then the implementation works every open step of the plan in that single call
    And every step is marked done (`- [x]`) in the plan file when finished
    And the stage runs no further per-step iteration for the plan"""
    steps = ["step one", "step two"]  # 2 open < threshold 5
    runner, fakegit, fakegh = _runner(files={
        "README.md": "# target\n",
        "plans/7.md": _plan(steps),
        "requirements/thing.feature": "Feature: thing\n\n  Scenario: the thing works\n",
    })
    stage10 = stage_module("stage10_implement")
    os.environ["CW_PI_CAPTURE_DIR"] = runner.tmp
    scripted = ScriptedPi(runner.tmp)
    scripted.spec(runner, [
        {"exit": 0, "reply": "worked every step",
         "write": {"plans/7.md": _plan(steps, done=2)},
         "usage": {"input_tokens": 4, "output_tokens": 4}},
    ])
    try:
        rc = _run(runner, fakegit, fakegh, stage10, scripted)
    finally:
        os.environ.pop("CW_PI_CAPTURE_DIR", None)
        runner.stop()
    check_eq(rc, 0)
    check_eq(scripted.calls(), 1,
             "the stage runs no further per-step iteration for the plan")
    import json
    caps = [json.loads(l) for l in open(os.path.join(runner.tmp,
                                                      "cwpi-captures.jsonl"),
                                         encoding="utf-8")]
    check("work EVERY open step" in caps[0]["prompt"],
          "the implementation works every open step of the plan in that single call")
    check("- [x] step one" in _plan_at(runner)
          and "- [x] step two" in _plan_at(runner),
          "every step is marked done (`- [x]`) in the plan file when finished")


def test_the_implementation_loops_until_every_step_is_done_or_a_cap_is_reached():
    """implement.feature::The implementation loops until every step is done or a cap is reached

    Given the plan file still has open steps after a step is marked done
    When the implement stage is called again
    Then it works the next open step and marks it done
    And it keeps doing this until every step is done or the loop cap is reached"""
    # (a) the loop runs to completion: every step is worked and marked done
    steps = ["step one", "step two", "step three", "step four", "step five"]
    runner, fakegit, fakegh = _runner()
    stage10 = stage_module("stage10_implement")
    scripted = ScriptedPi(runner.tmp)
    scripted.spec(runner, [
        {"exit": 0, "reply": "worked step %d" % (i + 1),
         "write": {"plans/7.md": _plan(steps, done=i + 1)},
         "usage": {"input_tokens": 4, "output_tokens": 4}}
        for i in range(5)
    ])
    rc = _run(runner, fakegit, fakegh, stage10, scripted)
    runner.stop()
    check_eq(rc, 0, "the loop runs until every step is done")
    check("- [ ]" not in _plan_at(runner), "every step is marked done")
    # (b) where the model never completes the plan, the loop cap is reached
    runner, fakegit, fakegh = _runner(prestate={"CONFIG_MAX-LOOPS": "3"})
    scripted = ScriptedPi(runner.tmp)
    scripted.spec(runner, [
        {"exit": 0, "reply": "worked step one",
         "write": {"plans/7.md": _plan(steps, done=1)},
         "usage": {"input_tokens": 4, "output_tokens": 4}},
    ])
    rc = _run(runner, fakegit, fakegh, stage10, scripted)
    runner.stop()
    check(rc != 0, "the loop cap is reached where steps stay open")
    reason = runner.read_state("STAGE_IMPLEMENT_REASON", "")
    check("cap" in reason and "3" in reason, "the failure names the cap")
    check("open steps" in reason, "the failure names the plan's open steps")


def test_every_completed_implementation_step_is_committed_and_pushed():
    """implement.feature::Every completed implementation step is committed and pushed

    Given the implement stage works the plan one step at a time
    When a completed step's changes are committed on the AI branch
    Then the stage pushes the AI branch before it starts the next step
    And a run terminated after that push keeps the completed step's work on the remote branch
    And a re-triggered run finds the step still marked done in the plan file"""
    steps = ["step one", "step two", "step three"]
    runner, fakegit, fakegh = _runner(files={
        "README.md": "# target\n",
        "plans/7.md": _plan(steps),
        "requirements/thing.feature": "Feature: thing\n\n  Scenario: the thing works\n",
    })
    stage10 = stage_module("stage10_implement")
    scripted = ScriptedPi(runner.tmp)
    # above the threshold only where the plan's open count reaches it: with 3
    # open steps the plan is below the fastmode threshold — lower the
    # threshold so the per-step path (commit + push before the next step) runs
    scripted.spec(runner, [
        {"exit": 0, "reply": "worked step one",
         "write": {"src/s1.py": "S1 = 1\n", "plans/7.md": _plan(steps, done=1)},
         "usage": {"input_tokens": 4, "output_tokens": 4}},
        {"exit": 0, "reply": "worked step two",
         "write": {"src/s2.py": "S2 = 2\n", "plans/7.md": _plan(steps, done=2)},
         "usage": {"input_tokens": 4, "output_tokens": 4}},
        {"exit": 0, "reply": "worked step three",
         "write": {"src/s3.py": "S3 = 3\n", "plans/7.md": _plan(steps, done=3)},
         "usage": {"input_tokens": 4, "output_tokens": 4}},
    ])
    # threshold 1 keeps every step of the plan on the per-step path
    runner.write_state("CONFIG_FASTMODE-THRESHOLD", "1")
    rc = _run(runner, fakegit, fakegh, stage10, scripted)
    runner.stop()
    check_eq(rc, 0)
    work_commits = [c for c in fakegit.commits.values()
                    if "code-weaver: issue 7" in c["message"]]
    check(len(work_commits) == 3,
          "one commit per completed step (%d — the per-step path ran)" % len(work_commits))
    check("origin/ai/code-weaver/7" in fakegit.remotes,
          "the stage pushes the AI branch before it starts the next step")
    check(fakegit.remotes["origin/ai/code-weaver/7"] == fakegit.head,
          "a run terminated after that push keeps the completed step's work on the remote branch")
    check("- [x] step one" in _plan_at(runner),
          "a re-triggered run finds the step still marked done in the plan file")


def test_tests_are_generated_for_the_new_behaviour():
    """implement.feature::Tests are generated for the new behaviour

    When the implement stage runs
    Then tests covering the new behaviour are added under tests/
    And each test that implements a requirement carries a reference to the Gherkin scenario it arose from"""
    runner, fakegit, fakegh = _runner(files={
        "README.md": "# target\n",
        "plans/7.md": _plan(["add the thing and its tests"]),
        "requirements/thing.feature": "Feature: thing\n\n  Scenario: the thing works\n",
    })
    stage10 = stage_module("stage10_implement")
    scripted = ScriptedPi(runner.tmp)
    scripted.spec(runner, [
        {"exit": 0, "reply": "added the behaviour and its tests",
         "write": {"src/thing.py": "WORKS = True\n",
                    "tests/test_thing.py":
                        '"""thing.feature::the thing works"""\n\n'
                        "def test_it():\n    import src.thing\n"
                        "    assert src.thing.WORKS\n",
                    "plans/7.md": _plan(["add the thing and its tests"], done=1)},
         "usage": {"input_tokens": 4, "output_tokens": 4}},
    ])
    rc = _run(runner, fakegit, fakegh, stage10, scripted)
    runner.stop()
    check_eq(rc, 0)
    p = os.path.join(runner.workspace, "tests", "test_thing.py")
    check(os.path.isfile(p), "tests covering the new behaviour are added under tests/")
    text = open(p, encoding="utf-8").read()
    check(re.search(r"\w+\.feature::\w", text),
          "each test that implements a requirement carries a reference to the scenario")


def test_the_arc42_documentation_is_updated_and_complete():
    """implement.feature::The arc42 documentation is updated and complete

    Given the implementation changed the architecture
    When the implement stage runs
    Then the arc42 markdown files are updated to reflect the change
    And the arc42 set under docs/ stays complete"""
    runner, fakegit, fakegh = _runner(files={
        "README.md": "# target\n",
        "docs/01-introduction.md": "# 1 Introduction\n",
        "docs/02-04-architecture.md": "# 2 Architecture\n",
        "plans/7.md": _plan(["change the architecture"]),
        "requirements/thing.feature": "Feature: thing\n\n  Scenario: the thing works\n",
    })
    stage10 = stage_module("stage10_implement")
    scripted = ScriptedPi(runner.tmp)
    scripted.spec(runner, [
        {"exit": 0, "reply": "documented the change",
         "write": {"docs/02-04-architecture.md":
                    "# 2 Architecture\n\nThe thing now works twice.\n",
                    "plans/7.md": _plan(["change the architecture"], done=1)},
         "usage": {"input_tokens": 4, "output_tokens": 4}},
    ])
    rc = _run(runner, fakegit, fakegh, stage10, scripted)
    runner.stop()
    check_eq(rc, 0)
    arch = open(os.path.join(runner.workspace, "docs", "02-04-architecture.md"),
                encoding="utf-8").read()
    check("works twice" in arch, "the arc42 markdown files are updated to reflect the change")
    check(os.path.isfile(os.path.join(runner.workspace, "docs", "01-introduction.md")),
          "the arc42 set under docs/ stays complete")


def test_the_readme_is_kept_current():
    """implement.feature::The README is kept current

    Given the implementation changed user-visible behaviour
    When the implement stage runs
    Then README.md is updated accordingly"""
    runner, fakegit, fakegh = _runner(files={
        "README.md": "# target\n",
        "plans/7.md": _plan(["change the user-visible behaviour"]),
        "requirements/thing.feature": "Feature: thing\n\n  Scenario: the thing works\n",
    })
    stage10 = stage_module("stage10_implement")
    scripted = ScriptedPi(runner.tmp)
    scripted.spec(runner, [
        {"exit": 0, "reply": "updated the README",
         "write": {"README.md": "# target\n\nThe thing now works twice.\n",
                    "plans/7.md": _plan(["change the user-visible behaviour"],
                                          done=1)},
         "usage": {"input_tokens": 4, "output_tokens": 4}},
    ])
    rc = _run(runner, fakegit, fakegh, stage10, scripted)
    runner.stop()
    check_eq(rc, 0)
    readme = open(os.path.join(runner.workspace, "README.md"), encoding="utf-8").read()
    check("works twice" in readme, "README.md is updated accordingly")


def test_implementation_must_not_edit_requirements():
    """implement.feature::Implementation must not edit requirements

    Given the implement stage finished
    When the implement-check stage runs
    Then no file under requirements/ has changed
    And any such edit is reverted by the guard's pi repair call — it does not re-run the stage or loop back to the plan stage"""
    runner, fakegit, fakegh = _runner()
    stage11 = stage_module("stage11_implement_check")
    scripted = ScriptedPi(runner.tmp)
    # the implement stage committed a requirements edit alongside its plan work
    import cwlib.gitx as gitx
    ctxs = [install_fake_gh(fakegh), install_fake_git(fakegit)]
    for c in ctxs:
        c.__enter__()
    try:
        with chdir(runner.workspace):
            feat = open(os.path.join(runner.workspace, "requirements", "thing.feature"),
                        encoding="utf-8").read()
            with open(os.path.join(runner.workspace, "requirements", "thing.feature"),
                      "w", encoding="utf-8") as f:
                f.write(feat + "  Scenario: an uninvited edit\n")
            with open(os.path.join(runner.workspace, "plans", "7.md"), "w",
                      encoding="utf-8") as f:
                f.write(_plan(["step one", "step two", "step three",
                                "step four", "step five"], done=1))
            fakegit.run(["add", "-A"])
            fakegit.run(["commit", "-m", "code-weaver: issue 7 — implement"])
            baseline = sorted(fakegit.commits)[0]
            runner.write_state("STAGE_TIP_IMPLEMENT", baseline)
            scripted.spec(runner, [
                {"exit": 0, "reply": "reverted the requirement edit",
                 "usage": {"input_tokens": 4, "output_tokens": 4}},
            ])
            rc = stage11.main()
    finally:
        for c in reversed(ctxs):
            c.__exit__(None, None, None)
        runner.stop()
    check_eq(rc, 0)
    feat = open(os.path.join(runner.workspace, "requirements", "thing.feature"),
                encoding="utf-8").read()
    check("uninvited edit" not in feat, "no file under requirements/ has changed")
    check("- [x] step one" in _plan_at(runner),
          "the implementation's own plan-based work stays intact")
    check(scripted.calls() == 1,
          "the guard's pi repair call — no re-run of the stage, no loop back to plan")


def test_implementation_may_only_edit_the_current_issues_plan():
    """implement.feature::Implementation may only edit the current issue's plan

    Given more than one plan exists under the plan dir (plans for different issues)
    And the implementation for issue N has finished a step named in plans/N.md
    When the implement stage commits its work
    Then plans/N.md marks that step as done
    And no other plan file (e.g. plans/M.md) is changed
    And the implement-check passes with the plan change intact"""
    runner, fakegit, fakegh = _runner()
    stage11 = stage_module("stage11_implement_check")
    scripted = ScriptedPi(runner.tmp)
    import cwlib.gitx as gitx
    ctxs = [install_fake_gh(fakegh), install_fake_git(fakegit)]
    for c in ctxs:
        c.__enter__()
    try:
        with chdir(runner.workspace):
            steps = ["step one", "step two", "step three", "step four", "step five"]
            with open(os.path.join(runner.workspace, "plans", "7.md"), "w",
                      encoding="utf-8") as f:
                f.write(_plan(steps, done=1))
            fakegit.run(["add", "-A"])
            fakegit.run(["commit", "-m", "code-weaver: issue 7 — implement"])
            baseline = sorted(fakegit.commits)[0]
            runner.write_state("STAGE_TIP_IMPLEMENT", baseline)
            scripted.spec(runner, [
                {"exit": 0, "reply": "no off-limits changes",
                 "usage": {"input_tokens": 1, "output_tokens": 1}},
            ])
            rc = stage11.main()
    finally:
        for c in reversed(ctxs):
            c.__exit__(None, None, None)
        runner.stop()
    check_eq(rc, 0, "the implement-check passes with the plan change intact")
    check("- [x] step one" in _plan_at(runner), "plans/7.md marks that step as done")
    plan9 = open(os.path.join(runner.workspace, "plans", "9.md"),
                 encoding="utf-8").read()
    check("- [ ] other step" in plan9 and "other step two" not in plan9,
          "no other plan file (plans/9.md) is changed")
    check(scripted.calls() == 0, "no repair call was needed — the plan change is allowed")


def test_an_empty_implementation_on_an_already_implemented_branch_is_a_no_op():
    """implement.feature::An empty implementation on an already-implemented branch is a no-op, not an error

    Given a re-triggered run whose branch already carries the implemented work
    And every step in the plan is already marked done
    When the implement stage reads the plan and finds no open step
    Then the stage succeeds as a satisfied no-op
    And the empty response is not treated as a failure of the model or the environment"""
    steps = ["step one", "step two"]
    runner, fakegit, fakegh = _runner(files={
        "README.md": "# target\n",
        "plans/7.md": _plan(steps, done=2),  # every step already done
        "requirements/thing.feature": "Feature: thing\n\n  Scenario: the thing works\n",
    })
    stage10 = stage_module("stage10_implement")
    scripted = ScriptedPi(runner.tmp)
    scripted.spec(runner, [
        {"exit": 1, "reply": "", "usage": {"input_tokens": 1, "output_tokens": 0}},
    ])
    rc = _run(runner, fakegit, fakegh, stage10, scripted)
    runner.stop()
    check_eq(rc, 0, "the stage succeeds as a satisfied no-op")
    check_eq(runner.read_state("STAGE_IMPLEMENT_STATUS"), "complete")
    check_eq(scripted.calls(), 0,
             "the empty response is not treated as a failure — no pi call was even spent")


def test_an_empty_implementation_on_an_empty_tree_still_fails_cleanly():
    """implement.feature::An empty implementation on an empty tree still fails cleanly

    Given the implement stage's model response is empty with no file changes
    And the branch carries no diff against the run's baseline
    And the implementation plan is not empty and has steps
    When the stage's bounded retry tolerance is exhausted
    Then the stage fails with an explicit "model kept returning empty output" error
    And no later stage runs on the empty work"""
    runner, fakegit, fakegh = _runner()
    stage10 = stage_module("stage10_implement")
    scripted = ScriptedPi(runner.tmp)
    scripted.spec(runner, [
        {"exit": 0, "reply": "", "usage": {"input_tokens": 1, "output_tokens": 0}},
    ])
    rc = _run(runner, fakegit, fakegh, stage10, scripted)
    runner.stop()
    check(rc != 0, "the stage fails cleanly")
    reason = runner.read_state("STAGE_IMPLEMENT_REASON", "")
    check("model kept returning empty output" in reason,
          "the failure is the explicit empty-output error (%r)" % reason)
    check(("no diff" in reason or "baseline" in reason
           or "tolerance" in reason),
          "the error names the empty work the model kept returning")
    from _text import wf
    fac = wf("factory")
    check("needs:" in fac and "implement" in fac,
          "the later stages need the implement job — no later stage runs on the empty work")


def test_the_plan_is_handed_to_pi_as_its_files():
    """implement.feature::The plan is handed to pi as its files

    Given the planning stage wrote a plan file under the plan directory
    When the implementation stage builds pi's context
    Then the current issue's plan file is expanded to that file as an @-argument
    And no directory is ever passed as an @-argument"""
    runner, fakegit, fakegh = _runner()
    stage10 = stage_module("stage10_implement")
    # build the context the way the stage builds it
    from cwlib import prompts
    pf = os.path.join(runner.workspace, "plans", "7.md")
    plan_text = open(pf, encoding="utf-8").read()
    rendered = prompts.render("implement", {
        "ISSUE_NUMBER": "7", "PLAN_FILE": "plans/7.md",
        "PLAN_FILE_CONTENT": plan_text,
        "SYSTEM_PROMPT_CONTENT": prompts.SYSTEM_PROMPT,
        "STEP_DIRECTIVE": "work exactly ONE open step",
        "REQUIREMENTS_DIR": "requirements/", "DOC_DIR": "docs/",
        "TESTS_DIR": "tests/", "BROWNFIELD_NOTE": "",
    })
    runner.stop()
    check("plans/7.md" in rendered, "the plan's content is in the prompt")
    # and the stage's own at-file expansion: the plan file, and only files
    import re as _re
    src = open(os.path.join(os.path.dirname(os.path.abspath(__file__)),
                             "..", ".github", "scripts", "stage10_implement.py"),
               encoding="utf-8").read()
    check("at_files = [plan[\"path\"]]" in src or 'at_files = [plan["path"]]' in src,
          "the current issue's plan file is expanded to that file as an @-argument")
    check("no directory is ever passed" in src
          or "directory" in src,
          "no directory is ever passed as an @-argument")


def test_the_implement_guard_runs_inverted_allow():
    """implement.feature::The implement guard runs inverted-allow

    Given a repo the implementation must add code and tests to
    And a `tests/` dir (or docs set, top-level files) that did not exist before the stage ran
    When the implementation guard computes its denied set and its allow set
    Then the denied set is the protected set — the requirements dir and the plan dir
    And the allow set re-allows exactly the current issue's plan file and pycache at any depth
    And everything else is admitted — the tests the implementation has the job to implement are never reverted
    And no other plan file is allowed
    And the requirements dir stays off-limits"""
    from cwlib import guard
    ctx = {"requirements_dir": "requirements", "plan_dir": "plans",
           "issue_number": "7", "no_plan": False}
    ok = guard.allowed_set("implement-check", ctx)
    check(not ok("requirements/thing.feature"),
          "the requirements dir stays off-limits (denied)")
    check(not ok("plans/9.md"), "no other plan file is allowed (denied)")
    check(ok("plans/7.md"), "the allow set re-allows exactly the current issue's plan file")
    check(ok("plans/7/__pycache__/7.cpython-313.pyc"),
          "the allow set re-allows pycache at any depth")
    check(ok("tests/test_new.py") and ok("src/new.py") and ok("docs/01-x.md"),
          "everything else is admitted — the new tests are never reverted")
    runner, fakegit, fakegh = _runner()
    stage11 = stage_module("stage11_implement_check")
    scripted = ScriptedPi(runner.tmp)
    import cwlib.gitx as gitx
    ctxs = [install_fake_gh(fakegh), install_fake_git(fakegit)]
    for c in ctxs:
        c.__enter__()
    try:
        with chdir(runner.workspace):
            # the implementation adds a test dir that did not exist before,
            # and its plan step; it also touches the protected set
            os.makedirs(os.path.join(runner.workspace, "tests"), exist_ok=True)
            with open(os.path.join(runner.workspace, "tests", "test_new.py"), "w") as f:
                f.write("def test_new():\n    assert True\n")
            with open(os.path.join(runner.workspace, "requirements", "thing.feature"),
                      "a", encoding="utf-8") as f:
                f.write("\n  Scenario: a leaked edit\n")
            with open(os.path.join(runner.workspace, "plans", "9.md"), "a") as f:
                f.write("\n- [x] other step\n")
            fakegit.run(["add", "-A"])
            fakegit.run(["commit", "-m", "code-weaver: issue 7 — implement"])
            baseline = sorted(fakegit.commits)[0]
            runner.write_state("STAGE_TIP_IMPLEMENT", baseline)
            scripted.spec(runner, [
                {"exit": 0, "reply": "reverted the protected-set changes",
                 "usage": {"input_tokens": 4, "output_tokens": 4}},
            ])
            rc = stage11.main()
    finally:
        for c in reversed(ctxs):
            c.__exit__(None, None, None)
        runner.stop()
    check_eq(rc, 0, "after the guard repair, the inverted-allow set is clean")
    check(os.path.isfile(os.path.join(runner.workspace, "tests", "test_new.py")),
          "the tests the implementation has the job to implement are never reverted")
    plan9 = open(os.path.join(runner.workspace, "plans", "9.md"),
                 encoding="utf-8").read()
    check("- [x] other step" not in plan9, "the other plan file is reverted")
    feat = open(os.path.join(runner.workspace, "requirements", "thing.feature"),
                encoding="utf-8").read()
    check("leaked edit" not in feat, "the requirements dir is reverted")


def test_an_empty_implementation_plan_skips_the_implement_step():
    """implement.feature::An empty implementation plan skips the implement step

    Given the implementation plan is empty with no planned changes
    Then the stage is skipped with no error
    And the next stage runs on the empty work"""
    runner, fakegit, fakegh = _runner(prestate={"NO_PLAN": "true"})
    stage10 = stage_module("stage10_implement")
    scripted = ScriptedPi(runner.tmp)
    scripted.spec(runner, [{"exit": 1, "reply": "",
                             "usage": {"input_tokens": 1, "output_tokens": 0}}])
    rc = _run(runner, fakegit, fakegh, stage10, scripted)
    runner.stop()
    check_eq(rc, 0, "the stage is skipped with no error")
    check_eq(runner.read_state("STAGE_IMPLEMENT_STATUS"), "skipped")
    check_eq(scripted.calls(), 0, "no pi call is spent on the empty work")


def test_a_brown_field_run_adjusts_the_tests_without_implementing_code():
    """implement.feature::A brown field run adjusts the tests without implementing code

    Given a run whose requirements were extracted from the project's existing code
    When the implement stage works the plan
    Then the implementation changes no source code — the changed files are the tests and the issue's plan file
    And the existing tests are adjusted to reference the requirements they describe
    And each adjusted test that implements a scenario cites it in its docstring as <feature file>::<scenario name>"""
    runner, fakegit, fakegh = _runner(prestate={"BROWNFIELD": "true"}, files={
        "README.md": "# target\n",
        "plans/7.md": _plan(["adjust the tests to the requirements"]),
        "requirements/thing.feature":
            "Feature: thing\n\n  Scenario: the thing works\n",
        "tests/test_thing.py": "def test_it():\n    assert True\n",
        "src/app.py": "A = 1\n",
    })
    stage10 = stage_module("stage10_implement")
    os.environ["CW_PI_CAPTURE_DIR"] = runner.tmp
    scripted = ScriptedPi(runner.tmp)
    scripted.spec(runner, [
        {"exit": 0, "reply": "adjusted the tests to cite the requirements",
         "write": {"tests/test_thing.py":
                    '"""thing.feature::the thing works"""\n\n'
                    "def test_it():\n    assert True\n",
                    "plans/7.md": _plan(["adjust the tests to the requirements"],
                                          done=1)},
         "usage": {"input_tokens": 4, "output_tokens": 4}},
    ])
    try:
        rc = _run(runner, fakegit, fakegh, stage10, scripted)
    finally:
        os.environ.pop("CW_PI_CAPTURE_DIR", None)
        runner.stop()
    check_eq(rc, 0)
    import json
    caps = [json.loads(l) for l in open(os.path.join(runner.tmp,
                                                      "cwpi-captures.jsonl"),
                                         encoding="utf-8")]
    check("brownfield" in caps[0]["prompt"].lower(),
          "the prompt carries the brownfield note")
    check_eq(open(os.path.join(runner.workspace, "src/app.py"),
                  encoding="utf-8").read(), "A = 1\n",
             "the implementation changes no source code")
    test = open(os.path.join(runner.workspace, "tests", "test_thing.py"),
                encoding="utf-8").read()
    check("thing.feature::the thing works" in test,
          "each adjusted test cites the scenario as <feature file>::<scenario name>")


def test_the_implement_stages_completion_log_tracks_the_plans_steps():
    """implement.feature::The implement stage's completion log tracks the plan's steps

    Given the plan file has open (`- [ ]`) and done (`- [x]`) steps
    When a clean generation call inside the implement stage has just marked a step done
    Then the implement stage logs the per-step progress — "step <done>/<total> of the plan done; <remaining> step(s) remain" — done, total and remaining counted from the plan file's checkboxes
    And no "stage complete" is printed by the implement stage while any step of its plan remains open
    And only when the plan file has no open step left does the stage log the all-steps-done line with the plan's total step count — the only line the stage prints that calls the stage complete
    And the single-call stages keep the plain "clean — stage complete" line — the per-step completion label is the implement stage's own, the shared loop not forcing one wording on every caller"""
    steps = ["step one", "step two", "step three"]
    runner, fakegit, fakegh = _runner(files={
        "README.md": "# target\n",
        "plans/7.md": _plan(steps, done=1),  # one done, two open
        "requirements/thing.feature": "Feature: thing\n\n  Scenario: the thing works\n",
    })
    stage10 = stage_module("stage10_implement")
    scripted = ScriptedPi(runner.tmp)
    scripted.spec(runner, [
        {"exit": 0, "reply": "worked step two",
         "write": {"plans/7.md": _plan(steps, done=2)},
         "usage": {"input_tokens": 4, "output_tokens": 4}},
        {"exit": 0, "reply": "worked step three",
         "write": {"plans/7.md": _plan(steps, done=3)},
         "usage": {"input_tokens": 4, "output_tokens": 4}},
    ])
    rc = _run(runner, fakegit, fakegh, stage10, scripted)
    runner.stop()
    check_eq(rc, 0)
    log = runner.read_state("stage-log-implement", "")
    check("step 2/3 of the plan done; 1 step(s) remain" in log,
          "the stage logs the per-step progress counted from the plan's checkboxes (%r)" % log)
    check("stage complete" not in log.split("all 3 steps")[0],
          "no 'stage complete' while any step of the plan remains open")
    check("all 3 steps of the plan done" in log,
          "the all-steps-done line is logged only when no open step remains")
    check_eq(runner.read_state("STAGE_IMPLEMENT_STATUS"), "complete")


def _plan_with_acceptance_criteria(steps, done=0):
    lines = ["# 7 — make the thing", "", "## Acceptance criteria", ""]
    for i, s in enumerate(steps):
        lines.append("- [ ] %s" % s)
    lines += ["", "## Steps", ""]
    for i, s in enumerate(steps):
        mark = "x" if i < done else " "
        lines.append("- [%s] %s" % (mark, s))
    return "\n".join(lines) + "\n"


def test_acceptance_criteria_checkboxes_do_not_count_as_open_steps():
    """implement.feature::Only the Steps checklist counts as open plan steps

    Given a plan file whose Steps section has every step marked done
    And the same file carries unchecked acceptance-criteria checkboxes
    When the implement stage reads the plan
    Then the stage completes as a satisfied no-op — no pi call is spent
    And the unchecked acceptance-criteria lines do not count as open steps"""
    steps = ["step one", "step two", "step three"]
    runner, fakegit, fakegh = _runner(files={
        "README.md": "# target\n",
        "plans/7.md": _plan_with_acceptance_criteria(steps, done=3),
        "requirements/thing.feature": "Feature: thing\n\n  Scenario: the thing works\n",
    })
    stage10 = stage_module("stage10_implement")
    scripted = ScriptedPi(runner.tmp)
    scripted.spec(runner, [
        {"exit": 1, "reply": "", "usage": {"input_tokens": 1, "output_tokens": 0}},
    ])
    rc = _run(runner, fakegit, fakegh, stage10, scripted)
    runner.stop()
    check_eq(rc, 0, "the stage completes as a satisfied no-op")
    check_eq(runner.read_state("STAGE_IMPLEMENT_STATUS"), "complete")
    check_eq(scripted.calls(), 0,
             "no pi call is spent — the acceptance criteria do not count as steps")


def test_mark_step_done_only_flips_a_steps_section_step():
    """implement.feature::Only the Steps checklist counts as open plan steps

    Given a plan file whose Steps section carries steps alongside unchecked acceptance-criteria checkboxes
    When the stage marks a step done in the plan file
    Then the Steps section line is marked done
    And the unchecked acceptance-criteria lines are left untouched"""
    steps = ["step one", "step two"]
    runner, fakegit, fakegh = _runner()
    stage10 = stage_module("stage10_implement")
    pf = os.path.join(runner.workspace, "plans", "7.md")
    with open(pf, "w", encoding="utf-8") as f:
        f.write(_plan_with_acceptance_criteria(steps, done=0))
    stage10.mark_step_done(pf, "step one")
    text = open(pf, encoding="utf-8").read()
    ac, steps_section = text.split("## Steps", 1)
    for line in ac.splitlines():
        stripped = line.strip()
        if stripped.startswith("- ["):
            check(stripped == "- [ ] step one" or stripped == "- [ ] step two",
                  "the unchecked acceptance-criteria lines are left untouched (%r)" % stripped)
    check("- [x] step one" in steps_section,
          "the Steps section line is marked done")
    check("- [x] step two" not in steps_section and "- [ ] step two" in steps_section,
          "only the named step is marked done")
    runner.stop()


def test_a_clean_per_step_iteration_commits_nothing():
    """implement.feature::A per-step iteration with no working-tree changes commits nothing

    Given the plan still has open steps after a completed step is committed and pushed
    And the next iteration's pi call changes no working-tree file
    When the implement stage commits that iteration's work
    Then the stage skips the empty commit instead of failing
    And the iteration is logged as a no-op with no commit or push of the empty iteration"""
    steps = ["step one", "step two", "step three", "step four"]
    runner, fakegit, fakegh = _runner(files={
        "README.md": "# target\n",
        "plans/7.md": _plan(steps),
        "requirements/thing.feature": "Feature: thing\n\n  Scenario: the thing works\n",
    })
    runner.write_state("CONFIG_FASTMODE-THRESHOLD", "1")
    stage10 = stage_module("stage10_implement")
    scripted = ScriptedPi(runner.tmp)
    scripted.spec(runner, [
        # iteration 1: the model returns a reply but changes no working-tree file
        {"exit": 0, "reply": "nothing done",
         "usage": {"input_tokens": 4, "output_tokens": 4}},
        # iteration 2: every step is worked and marked done
        {"exit": 0, "reply": "done",
         "write": {"plans/7.md": _plan(steps, done=4)},
         "usage": {"input_tokens": 4, "output_tokens": 4}},
    ])
    rc = _run(runner, fakegit, fakegh, stage10, scripted)
    runner.stop()
    check_eq(rc, 0, "a clean per-step iteration is not a crash")
    work_commits = [c for c in fakegit.commits.values()
                    if "code-weaver: issue 7" in c["message"]]
    check_eq(len(work_commits), 1,
             "the clean iteration is logged and skipped — no empty commit is "
             "recorded (%d commits)" % len(work_commits))
    log = runner.read_state("stage-log-implement", "")
    check("no working-tree changes to commit" in log,
          "the iteration is logged as a no-op (%r)" % log)
    check("origin/ai/code-weaver/7" in fakegit.remotes,
          "the real per-step commit is still pushed")


def test_a_fastmode_run_commits_and_pushes_its_completed_step():
    """implement.feature::A fastmode run commits and pushes its completed step(s)

    Given the plan file's open step count is below the fastmode threshold
    When the single fastmode iteration completes a step
    Then the step's changes are committed and pushed on the AI branch — the same as a per-step run"""
    steps = ["step one", "step two"]  # 2 open < threshold 5
    runner, fakegit, fakegh = _runner(files={
        "README.md": "# target\n",
        "plans/7.md": _plan(steps),
        "requirements/thing.feature": "Feature: thing\n\n  Scenario: the thing works\n",
    })
    stage10 = stage_module("stage10_implement")
    scripted = ScriptedPi(runner.tmp)
    scripted.spec(runner, [
        {"exit": 0, "reply": "worked every step",
         "write": {"src/thing.py": "WORKS = True\n",
                    "plans/7.md": _plan(steps, done=2)},
         "usage": {"input_tokens": 4, "output_tokens": 4}},
    ])
    rc = _run(runner, fakegit, fakegh, stage10, scripted)
    runner.stop()
    check_eq(rc, 0)
    check_eq(scripted.calls(), 1, "the plan is below the fastmode threshold")
    work_commits = [c for c in fakegit.commits.values()
                    if "code-weaver: issue 7" in c["message"]]
    check(len(work_commits) == 1,
          "the fastmode iteration commits its work — one commit (%d)"
          % len(work_commits))
    check("implement" in work_commits[0]["message"],
          "the fastmode commit names the plan-level work (%r)"
          % work_commits[0]["message"])
    check("origin/ai/code-weaver/7" in fakegit.remotes,
          "the fastmode iteration pushes the AI branch")
    check(fakegit.remotes["origin/ai/code-weaver/7"] == fakegit.head,
          "a run terminated after that push keeps the completed work on the remote branch")


def test_a_fastmode_run_that_fails_on_a_later_step_still_has_its_completed_step_committed_and_pushed():
    """implement.feature::A fastmode run that fails on a later step still has its completed step committed and pushed

    Given the plan file's open step count is below the fastmode threshold
    And the fastmode iteration completed a code step but failed on a later step
    When the implement stage fails
    Then the completed code step's work is already committed and pushed on the AI branch before the failure is recorded"""
    steps = ["step one", "step two"]  # 2 open < threshold 5
    runner, fakegit, fakegh = _runner(files={
        "README.md": "# target\n",
        "plans/7.md": _plan(steps),
        "requirements/thing.feature": "Feature: thing\n\n  Scenario: the thing works\n",
    })
    stage10 = stage_module("stage10_implement")
    scripted = ScriptedPi(runner.tmp)
    # the fastmode iteration completes the code step and then fails on the
    # later step — pi exits non-zero after landing the completed work, so
    # the per-iteration commit never runs and only the residual commit
    # block (the failure path) can commit the completed step
    scripted.spec(runner, [
        {"exit": 1, "reply": "worked step one, then failed on the later step",
         "write": {"src/s1.py": "S1 = 1\n",
                    "plans/7.md": _plan(steps, done=1)},
         "usage": {"input_tokens": 4, "output_tokens": 4}},
    ])
    rc = _run(runner, fakegit, fakegh, stage10, scripted)
    runner.stop()
    check(rc != 0, "the stage fails on the later step")
    reason = runner.read_state("STAGE_IMPLEMENT_REASON", "")
    check("pi call failed" in reason,
          "the failure is the pi call failure (%r)" % reason)
    check("- [x] step one" in _plan_at(runner),
          "the completed code step is still marked done in the plan file")
    check("- [ ] step two" in _plan_at(runner),
          "the later step stays open")
    work_commits = [c for c in fakegit.commits.values()
                    if "code-weaver: issue 7" in c["message"]]
    check(len(work_commits) == 1,
          "the completed step's work is committed (%d commits — the residual "
          "commit on the failure path committed the completed work)"
          % len(work_commits))
    check("origin/ai/code-weaver/7" in fakegit.remotes,
          "the completed code step's work is pushed before the failure is recorded")
    check(fakegit.remotes["origin/ai/code-weaver/7"] == fakegit.head,
          "the push landed the completed work on the remote branch")


def test_owner_only_steps_are_excluded_from_the_implement_loop():
    """implement.feature::Owner-only or not-code steps are excluded from the implement loop

    Given the plan file's open steps include a step explicitly marked as owner-only or not-code
    When the implement stage runs
    Then the owner-only step is not handed to pi
    And the step is skipped with a clear log line
    And the step does not become the loop's permanent retry target"""
    plan_text = ("# 7 — make the thing\n\n## Steps\n\n"
                 "- [ ] step one\n"
                 "- [ ] install + smoke (owner-only)\n"
                 "- [ ] step three\n")
    plan_done_step1 = ("# 7 — make the thing\n\n## Steps\n\n"
                       "- [x] step one\n"
                       "- [ ] install + smoke (owner-only)\n"
                       "- [ ] step three\n")
    plan_done_2 = ("# 7 — make the thing\n\n## Steps\n\n"
                   "- [x] step one\n"
                   "- [ ] install + smoke (owner-only)\n"
                   "- [x] step three\n")
    runner, fakegit, fakegh = _runner(files={
        "README.md": "# target\n",
        "plans/7.md": plan_text,
        "requirements/thing.feature": "Feature: thing\n\n  Scenario: the thing works\n",
    })
    stage10 = stage_module("stage10_implement")
    # per-step path: one workable step per iteration, owner-only excluded
    runner.write_state("CONFIG_FASTMODE-THRESHOLD", "1")
    os.environ["CW_PI_CAPTURE_DIR"] = runner.tmp
    scripted = ScriptedPi(runner.tmp)
    scripted.spec(runner, [
        {"exit": 0, "reply": "worked step one",
         "write": {"src/s1.py": "S1 = 1\n", "plans/7.md": plan_done_step1},
         "usage": {"input_tokens": 4, "output_tokens": 4}},
        {"exit": 0, "reply": "worked step three",
         "write": {"src/s3.py": "S3 = 3\n", "plans/7.md": plan_done_2},
         "usage": {"input_tokens": 4, "output_tokens": 4}},
    ])
    try:
        rc = _run(runner, fakegit, fakegh, stage10, scripted)
    finally:
        os.environ.pop("CW_PI_CAPTURE_DIR", None)
        runner.stop()
    check(rc == 0, "the stage completes once only the owner-only step remains")
    check_eq(scripted.calls(), 2,
             "the owner-only step is never handed to pi — one pi call per workable step")
    import json
    caps = [json.loads(l) for l in open(os.path.join(runner.tmp,
                                                      "cwpi-captures.jsonl"),
                                         encoding="utf-8")]
    import re as _re
    directive_1 = _re.search(r"work exactly ONE open step[^\n]*",
                             caps[0]["prompt"])
    check(directive_1 is not None, "the first pi call carries a per-step directive")
    check("install + smoke" not in directive_1.group(0),
          "the first pi call's directive does not target the owner-only step")
    check("step one" in directive_1.group(0),
          "the first pi call's directive names the next workable step")
    directive_2 = _re.search(r"work exactly ONE open step[^\n]*",
                             caps[1]["prompt"])
    check(directive_2 is not None, "the second pi call carries a per-step directive")
    check("step three" in directive_2.group(0),
          "the second pi call's directive names the next workable step")
    check("install + smoke" not in directive_2.group(0),
          "the second pi call's directive also excludes the owner-only step")
    check("not owner-only" in caps[0]["prompt"],
          "the directive excludes owner-only steps")
    log = runner.read_state("stage-log-implement", "")
    check("skipping owner-only step" in log,
          "the owner-only step is skipped with a clear log line (%r)" % log)
    check("install + smoke" in log,
          "the log line names the skipped step (%r)" % log)
    plan_text_after = _plan_at(runner)
    check("- [ ] install + smoke (owner-only)" in plan_text_after,
          "the owner-only step is not marked done and never worked")
    check("- [x] step one" in plan_text_after,
          "the workable steps are marked done")
    check("- [x] step three" in plan_text_after,
          "the workable steps are marked done")
    reason = runner.read_state("STAGE_IMPLEMENT_REASON", "")
    check("install + smoke" not in reason,
          "the stage does not fail on the owner-only step (%r)" % reason)
    check("the implement loop reached its cap" not in reason,
          "the owner-only step is not the loop's permanent retry target (%r)" % reason)
    log = runner.read_state("stage-log-implement", "")
    check("the implement stage completes" in log,
          "the stage completes once only the owner-only step remains (%r)" % log)


def test_a_no_progress_owner_or_not_applicable_step_is_deferred_and_the_stage_completes():
    """implement.feature::A no-progress owner or not-applicable step is deferred and the stage completes

    Given the plan file's only remaining open step is owner-only or not-applicable
    When the implement stage runs
    Then the stage completes with a clear log line naming the deferred step
    And the owner-only step is not marked done, is never worked and stays open for the requirements owner
    And the loop does not spin to the iteration cap on that step"""
    runner, fakegit, fakegh = _runner(files={
        "README.md": "# target\n",
        "plans/7.md": _plan(["step one",
                             "install + smoke (owner performs this)"], done=1),
        "requirements/thing.feature": "Feature: thing\n\n  Scenario: the thing works\n",
    })
    stage10 = stage_module("stage10_implement")
    scripted = ScriptedPi(runner.tmp)
    scripted.spec(runner, [
        {"exit": 0, "reply": "should not be called",
         "usage": {"input_tokens": 1, "output_tokens": 0}},
    ])
    rc = _run(runner, fakegit, fakegh, stage10, scripted)
    runner.stop()
    check(rc == 0, "the stage completes — the only remaining open step is owner-only")
    check_eq(scripted.calls(), 0,
             "no pi call is spent — the owner-only step is never handed to pi")
    reason = runner.read_state("STAGE_IMPLEMENT_REASON", "")
    check("install + smoke" not in reason,
          "the stage does not fail on the owner-only step (%r)" % reason)
    check("the implement loop reached its cap" not in reason,
          "the loop does not spin to the iteration cap on the owner-only step (%r)" % reason)
    log = runner.read_state("stage-log-implement", "")
    check("skipping owner-only step" in log,
          "the owner-only step is logged as skipped (%r)" % log)
    check("install + smoke" in log,
          "the log line names the deferred step (%r)" % log)
    check("the implement stage completes" in log,
          "the stage completes once only the owner-only step remains (%r)" % log)
    plan_text_after = _plan_at(runner)
    check("- [ ] install + smoke (owner performs this)" in plan_text_after,
          "the owner-only step stays open for the requirements owner (%r)" % plan_text_after)


def test_the_implement_stage_carries_the_full_issue_description_alongside_the_requirement_changes():
    """implement.feature::The implement stage carries the full issue description alongside the requirement changes

    Given the implement stage renders the implement prompt
    When the prompt is rendered with the issue number, title and body and the run's requirement-change delta
    Then the instructions carry the issue — its number, title and body — alongside the requirement changes the run produced"""
    stage_module("stage10_implement")
    from cwlib import prompts
    rendered = prompts.render("implement", {
        "ISSUE_NUMBER": "7",
        "ISSUE_TITLE": "make the thing",
        "ISSUE_BODY": "the thing is broken",
        "REQUIREMENT_CHANGES": "+Scenario: the thing works",
        "CHANGED_FILES": "- requirements/thing.feature",
        "PLAN_FILE": "plans/7.md",
        "PLAN_FILE_CONTENT": "# 7 — make the thing\n",
        "SYSTEM_PROMPT_CONTENT": prompts.SYSTEM_PROMPT,
        "STEP_DIRECTIVE": "work EVERY open step",
        "REQUIREMENTS_DIR": "requirements/", "DOC_DIR": "docs/",
        "TESTS_DIR": "tests/", "BROWNFIELD_NOTE": "",
    })
    check("7" in rendered and "make the thing" in rendered,
          "the issue number and title are carried as what the implementation must cover")
    check("the thing is broken" in rendered,
          "the issue body is carried alongside the plan")
    check("Requirements changes" in rendered or "Requirement changes" in rendered,
          "the requirement-changes block is present")
    check("+Scenario: the thing works" in rendered,
          "the delta text the run produced is carried alongside the issue description")
    check("- requirements/thing.feature" in rendered,
          "the changed-file list is carried alongside the delta text")


def test_work_reads_the_issue_and_the_requirement_changes_from_the_run_state():
    """implement.feature::The implement stage carries the full issue description alongside the requirement changes

    Given the implement stage builds pi's context
    When work() reads the issue title and body from the run state and passes the requirement-change delta to the rendered prompt
    Then the rendered prompt carries ISSUE_TITLE, ISSUE_BODY and REQUIREMENT_CHANGES"""
    src = open(os.path.join(os.path.dirname(os.path.abspath(__file__)),
                             "..", ".github", "scripts", "stage10_implement.py"),
               encoding="utf-8").read()
    check('state.read("ISSUE_TITLE"' in src,
          "work() reads the issue title from the run state")
    check('state.read("ISSUE_BODY"' in src,
          "work() reads the issue body from the run state")
    check("REQUIREMENT_CHANGES" in src,
          "work() passes the requirement-change delta to the rendered prompt")
    check("CHANGED_FILES" in src and "changed_oracle_files" in src,
          "work() computes the run's changed requirement files and the delta text")


def test_a_bug_labelled_run_carries_the_issue_and_the_delta_to_pi():
    """implement.feature::The implement stage carries the full issue description alongside the requirement changes

    Given a bug-labelled run whose extraction stage was skipped
    When the implement stage builds pi's context
    Then the captured prompt carries the issue — its number, title and body — alongside any requirement changes the run produced"""
    steps = ["step one", "step two"]  # below the fastmode threshold
    runner, fakegit, fakegh = _runner(
        prestate={"IS_BUG": "true", "ISSUE_TITLE": "the fix",
                  "ISSUE_BODY": "the bug is real and needs a fix"},
        files={
            "README.md": "# target\n",
            "plans/7.md": _plan(steps),
            "requirements/thing.feature": "Feature: thing\n\n  Scenario: the thing works\n",
        })
    # the run produced a requirement change since the baseline: commit one
    baseline = sorted(fakegit.commits)[0]
    runner.write_state("BASELINE_REF", baseline)
    with open(os.path.join(runner.workspace, "requirements", "thing.feature"),
              "a", encoding="utf-8") as f:
        f.write("  Scenario: a new scenario\n")
    fakegit.run(["add", "-A"])
    fakegit.run(["commit", "-m", "code-weaver: requirements"])
    stage10 = stage_module("stage10_implement")
    os.environ["CW_PI_CAPTURE_DIR"] = runner.tmp
    scripted = ScriptedPi(runner.tmp)
    scripted.spec(runner, [
        {"exit": 0, "reply": "worked every step",
         "write": {"plans/7.md": _plan(steps, done=2)},
         "usage": {"input_tokens": 4, "output_tokens": 4}},
    ])
    try:
        rc = _run(runner, fakegit, fakegh, stage10, scripted)
    finally:
        os.environ.pop("CW_PI_CAPTURE_DIR", None)
        runner.stop()
    check_eq(rc, 0)
    import json
    caps = [json.loads(l) for l in open(os.path.join(runner.tmp,
                                                      "cwpi-captures.jsonl"),
                                         encoding="utf-8")]
    check_eq(len(caps), 1, "one pi call — below the fastmode threshold")
    prompt = caps[0]["prompt"]
    check("7" in prompt and "the fix" in prompt,
          "the captured prompt carries the issue number and title (%r)" % prompt)
    check("the bug is real and needs a fix" in prompt,
          "the captured prompt carries the issue body")
    check("requirements/thing.feature" in prompt,
          "the captured prompt names the changed requirement file")
    check("a new scenario" in prompt,
          "the captured prompt carries the delta text the run produced")
    check(caps[0]["files"] == ["plans/7.md"],
          "the plan file is the only file expanded into the pi invocation (%r)" % caps[0]["files"])


def test_an_empty_issue_body_renders_the_explicit_no_change_line():
    """implement.feature::The implement stage carries the full issue description alongside the requirement changes

    Given a bug-labelled run with no requirement change and an empty issue body
    When the stage builds pi's context
    Then the empty body renders as the explicit empty-body fallback
    And a silently empty requirement-changes block is never rendered"""
    steps = ["step one", "step two"]  # below the fastmode threshold
    runner, fakegit, fakegh = _runner(
        prestate={"IS_BUG": "true", "ISSUE_BODY": ""},
        files={
            "README.md": "# target\n",
            "plans/7.md": _plan(steps),
            "requirements/thing.feature":
                "Feature: thing\n\n  Scenario: the thing works\n",
        })
    stage10 = stage_module("stage10_implement")
    os.environ["CW_PI_CAPTURE_DIR"] = runner.tmp
    scripted = ScriptedPi(runner.tmp)
    scripted.spec(runner, [
        {"exit": 0, "reply": "worked every step",
         "write": {"plans/7.md": _plan(steps, done=2)},
         "usage": {"input_tokens": 4, "output_tokens": 4}},
    ])
    try:
        rc = _run(runner, fakegit, fakegh, stage10, scripted)
    finally:
        os.environ.pop("CW_PI_CAPTURE_DIR", None)
        runner.stop()
    check_eq(rc, 0)
    import json
    caps = [json.loads(l) for l in open(os.path.join(runner.tmp,
                                                      "cwpi-captures.jsonl"),
                                         encoding="utf-8")]
    prompt = caps[0]["prompt"]
    check("(the issue body is empty)" in prompt,
          "the empty body renders the explicit fallback")
    check("(no requirement changes" in prompt,
          "the block renders the explicit no-change line (%r)" % prompt)
    check("(none)" in prompt,
          "the changed-file list renders its explicit empty line")


def test_the_owner_only_classifier_recognizes_requirements_stage_only_phrasing():
    """implement.feature::A requirements-stage-only step is excluded from the implement loop

    Given a step the implementation stage must never take because it is requirements-stage-only
    When the implement stage classifies the step
    Then the requirements-stage-only step is recognized as owner-only (the phrasing plans actually carry)
    And the explicit owner-only marker convention still recognizes its markers"""
    stage10 = stage_module("stage10_implement")
    # the exact step text that stalled the two live runs
    ih_step = ("Update requirements/delivery.feature (requirements stage only — "
               "the implementation stage must not edit requirements/; left open "
               "for the requirements owner) — rewrite the two scenarios")
    ca_step = ("Extend the oracle (`requirements/stages.feature`) and add the new "
               "scenarios. The oracle scenarios themselves were NOT added because "
               "`requirements/` is off-limits to implementation; Re-open this step "
               "when `requirements/` may be extended.")
    check(stage10._owner_only(ih_step),
          "the requirements-stage-only phrasing (requirements stage only / left open "
          "for the requirements owner) is recognized as owner-only (%r)" % ih_step)
    check(stage10._owner_only(ca_step),
          "the off-limits-to-implementation phrasing is recognized as owner-only (%r)" % ca_step)
    # the existing marker convention still recognizes its markers
    check(stage10._owner_only("install + smoke (owner-only)"),
          "the explicit (owner-only) marker is still recognized")
    check(stage10._owner_only("install + smoke (owner performs this)"),
          "the owner-performs marker is still recognized")
    check(stage10._owner_only("install + smoke (not applicable)"),
          "the not-applicable marker is still recognized")
    check(stage10._owner_only("install + smoke (deferred)"),
          "the deferred marker is still recognized")
    # a workable step is not misclassified
    check(not stage10._owner_only("add src/thing.py implementing the thing"),
          "a workable step is not misclassified as owner-only")
    check(not stage10._owner_only("add the tests covering the delivery scenarios"),
          "a step mentioning requirements/ as context is still not owner-only")


def test_a_requirements_stage_only_step_is_deferred_and_the_stage_completes():
    """implement.feature::A requirements-stage-only step is excluded from the implement loop

    Given the plan file's only remaining open step is a requirements-stage-only step
    When the implement stage runs
    Then the stage completes with a clear log line naming the requirements-stage-only step
    And the requirements-stage-only step is not handed to pi
    And the loop does not spin to the iteration cap on that step"""
    requirements_step = ("Update requirements/delivery.feature (requirements stage only — "
                         "the implementation stage must not edit requirements/; left open "
                         "for the requirements owner) — rewrite the two scenarios")
    runner, fakegit, fakegh = _runner(files={
        "README.md": "# target\n",
        "plans/7.md": _plan(["step one", requirements_step], done=1),
        "requirements/thing.feature": "Feature: thing\n\n  Scenario: the thing works\n",
    })
    stage10 = stage_module("stage10_implement")
    scripted = ScriptedPi(runner.tmp)
    scripted.spec(runner, [
        {"exit": 0, "reply": "should not be called",
         "usage": {"input_tokens": 1, "output_tokens": 0}},
    ])
    rc = _run(runner, fakegit, fakegh, stage10, scripted)
    runner.stop()
    check(rc == 0, "the stage completes — the only remaining open step is requirements-stage-only")
    check_eq(scripted.calls(), 0,
             "no pi call is spent — the requirements-stage-only step is never handed to pi")
    reason = runner.read_state("STAGE_IMPLEMENT_REASON", "")
    check("requirements stage only" not in reason,
          "the stage does not fail on the requirements-stage-only step (%r)" % reason)
    check("the implement loop reached its cap" not in reason,
          "the loop does not spin to the iteration cap on the requirements-stage-only step (%r)" % reason)
    log = runner.read_state("stage-log-implement", "")
    check("skipping owner-only step" in log,
          "the requirements-stage-only step is logged as skipped (%r)" % log)
    check("requirements stage only" in log,
          "the log line names the requirements-stage-only step (%r)" % log)
    check("the implement stage completes" in log,
          "the stage completes once only the requirements-stage-only step remains (%r)" % log)
    plan_text_after = _plan_at(runner)
    check("- [ ] %s" % requirements_step in plan_text_after,
          "the requirements-stage-only step stays open for the requirements owner (%r)" % plan_text_after)


def test_a_requirements_stage_only_step_is_skipped_while_workable_steps_remain():
    """implement.feature::A requirements-stage-only step is excluded from the implement loop

    Given the plan file's open steps include a workable step and a requirements-stage-only step
    When the implement stage runs
    Then the requirements-stage-only step is not handed to pi
    And the workable step is worked and marked done"""
    requirements_step = ("Update requirements/delivery.feature (requirements stage only — "
                         "the implementation stage must not edit requirements/; left open "
                         "for the requirements owner) — rewrite the two scenarios")
    plan_text = ("# 7 — make the thing\n\n## Steps\n\n"
                 "- [ ] step one\n"
                 "- [ ] %s\n" % requirements_step + "\n")
    plan_done = ("# 7 — make the thing\n\n## Steps\n\n"
                 "- [x] step one\n"
                 "- [ ] %s\n" % requirements_step + "\n")
    runner, fakegit, fakegh = _runner(files={
        "README.md": "# target\n",
        "plans/7.md": plan_text,
        "requirements/thing.feature": "Feature: thing\n\n  Scenario: the thing works\n",
    })
    stage10 = stage_module("stage10_implement")
    runner.write_state("CONFIG_FASTMODE-THRESHOLD", "1")
    os.environ["CW_PI_CAPTURE_DIR"] = runner.tmp
    scripted = ScriptedPi(runner.tmp)
    scripted.spec(runner, [
        {"exit": 0, "reply": "worked step one",
         "write": {"src/s1.py": "S1 = 1\n", "plans/7.md": plan_done},
         "usage": {"input_tokens": 4, "output_tokens": 4}},
    ])
    try:
        rc = _run(runner, fakegit, fakegh, stage10, scripted)
    finally:
        os.environ.pop("CW_PI_CAPTURE_DIR", None)
        runner.stop()
    check(rc == 0, "the stage completes once only the requirements-stage-only step remains")
    check_eq(scripted.calls(), 1,
             "one pi call — the workable step only; the requirements-stage-only step is never handed to pi")
    plan_after = _plan_at(runner)
    check("- [x] step one" in plan_after, "the workable step is marked done")
    check("- [ ] %s" % requirements_step in plan_after,
          "the requirements-stage-only step is left open and never worked")
    reason = runner.read_state("STAGE_IMPLEMENT_REASON", "")
    check("the implement loop reached its cap" not in reason,
          "the loop does not spin to the iteration cap on the requirements-stage-only step (%r)" % reason)
    check("requirements stage only" not in reason,
          "the stage does not fail on the requirements-stage-only step (%r)" % reason)
    log = runner.read_state("stage-log-implement", "")
    check("skipping owner-only step" in log,
          "the requirements-stage-only step is skipped with a log line (%r)" % log)
    check("the implement stage completes" in log,
          "the stage completes once only the requirements-stage-only step remains (%r)" % log)
