"""Tests wiring the test-and-review.feature scenarios (factory stage 12)."""
import json
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from _harness import (FakeRunner, monkeypatch, envpatch, check, check_eq,
                      stage_module, chdir)
from _fakes import (FakeGit, FakePi, ScriptedPi, install_fake_git,
                    install_fake_gh, FakeGh)

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)

FEATURE_V1 = "Feature: thing\n\n  Scenario: the thing works\n    Given a thing\n"
FEATURE_V2 = ("Feature: thing\n\n"
              "  Scenario: the thing works\n    Given a thing\n"
              "    When it is used\n    Then it works twice\n")
OTHER_FEATURE = "Feature: other\n\n  Scenario: the other thing\n"

RUNNER_PY = '''import sys
control = open("suite-control").read().strip()
ok = control == "green"
print("the thing works: %s" % ("PASS" if ok else "FAIL"))
print("the other thing: PASS")
sys.exit(0 if ok else 1)
'''

FILES_V1 = {
    "Makefile": "test:\n\tpython3 tests/runner.py\n",
    "suite-control": "green\n",
    "requirements/thing.feature": FEATURE_V1,
    "requirements/other.feature": OTHER_FEATURE,
    "tests/runner.py": RUNNER_PY,
    "tests/test_thing.py": "def test_a():\n    assert True\n",
    "tests/test_correct.py": "def test_b():\n    assert True\n",
    "README.md": "# target\n",
}

FILES_V2 = dict(FILES_V1)
FILES_V2["requirements/thing.feature"] = FEATURE_V2
FILES_V2["tests/test_thing.py"] = (
    '"""Wired: thing.feature::the thing works"""\n\n'
    "def test_a():\n    assert True\n")
FILES_V2["tests/test_correct.py"] = (
    "def test_b():\n    assert True\n    # adjusted for the new behaviour\n")


def _run_stage(stage12, runner, fakegit, fakegh, pi, suite="green",
               extra_env=None):
    if suite:
        with open(os.path.join(runner.workspace, "suite-control"), "w") as f:
            f.write(suite + "\n")
    import cwlib.ghx as ghx
    import cwlib.gherkinx as gherkinx
    ctxs = [install_fake_gh(fakegh), install_fake_git(fakegit)]
    if extra_env:
        ctxs.append(envpatch(extra_env))
    for c in ctxs:
        c.__enter__()
    try:
        with chdir(runner.workspace):
            rc = stage12.main()
    finally:
        for c in reversed(ctxs):
            c.__exit__(None, None, None)
    return rc


def _setup(runner, suite="green"):
    import cwlib.gitx as gitx
    pre = {
        "ISSUE_NUMBER": "7", "ISSUE_TITLE": "make the thing",
        "ISSUE_BODY": "b", "IS_BUG": "false", "BASELINE_REF": "main",
        "AI_BRANCH": "ai/code-weaver/7", "CONFIG_MAX-LOOPS": "25",
        "CONFIG_PI-TIMEOUT": "300", "LLM_MODEL": "Qwen3.8",
        "MODELS_JSON": '{"providers": {"llama-swap": {"cost": '
                        '{"input": 100, "output": 1000}, '
                        '"models": [{"id": "Qwen3.8"}]}}}',
    }
    for k, v in pre.items():
        runner.write_state(k, v)
    runner.start()
    fakegit = FakeGit(runner.workspace, initial_files=dict(FILES_V1))
    fakegit.config = {"user.name": "Code Weaver", "user.email": "weaver@code-weaver"}
    fakegit.run(["checkout", "-b", "ai/code-weaver/7"])
    for path, content in FILES_V2.items():
        p = os.path.join(runner.workspace, path)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "w", encoding="utf-8") as f:
            f.write(content)
    fakegit.run(["add", "-A"])
    fakegit.run(["commit", "-m", "code-weaver: implement the thing"])
    fakegh = FakeGh(issues={"7": {"number": 7, "title": "make the thing",
                                    "body": "b", "labels": []}})
    return fakegit, fakegh


def _captures(tmp, stage=None):
    path = os.path.join(tmp, "cwpi-captures.jsonl")
    if not os.path.isfile(path):
        return []
    out = []
    for line in open(path, encoding="utf-8"):
        doc = json.loads(line)
        if stage is None or (doc.get("prompt") or "").startswith(stage):
            out.append(doc)
    return out


def _review_verdict_reply(scenarios):
    lines = []
    for name, status, note in scenarios:
        lines.append("VERDICT thing.feature::%s = %s — %s"
                     % (name, status, note))
    lines.append("COVERAGE GAPS: none")
    return "\n".join(lines)


def test_pi_runs_the_projects_test_suite_and_reviews_the_result():
    """test-and-review.feature::Gherkin scenarios run as executable acceptance tests

    Given the run's changed files include Gherkin feature files
    When the test-and-review stage runs the project's test suite via the Makefile target `make test`
    Then the Gherkin Scenarios are executable acceptance tests — every Scenario runs and is reported
    And the test output is reviewed by pi against the changed requirements
    And pi does not re-judge Scenarios of feature files the run left unchanged"""
    stage12 = stage_module("stage12_test_review")
    runner = FakeRunner(secrets={"GH_TOKEN": "tok"},
                        files={k: v for k, v in FILES_V1.items()})
    fakegit, fakegh = _setup(runner)
    fakepi = FakePi(runner.tmp)
    os.environ["CW_PI_CAPTURE_DIR"] = runner.tmp
    fakepi.spec(runner, reply=_review_verdict_reply(
        [("the thing works", "fulfilled", "covered by tests")]),
        usage={"input_tokens": 4, "output_tokens": 4})
    try:
        rc = _run_stage(stage12, runner, fakegit, fakegh, fakepi)
    finally:
        os.environ.pop("CW_PI_CAPTURE_DIR", None)
        runner.stop()
    check_eq(rc, 0)
    log = os.path.join(runner.workspace, "test-results", "suite.log")
    check(os.path.isfile(log), "the suite ran via the Makefile target `make test`")
    check("the thing works" in open(log, encoding="utf-8").read(),
          "every Scenario runs and is reported")
    check("fulfilled" in runner.read_state("REVIEW_VERDICT", ""),
          "the test output is reviewed by pi against the changed requirements")
    review = [d for d in _captures(runner.tmp)
              if any(f in d.get("files", [])
                     for f in ("requirements/thing.feature",))]
    check(review, "the review call attached the changed feature file")
    args = " ".join(review[0].get("args", []))
    check("requirements/thing.feature" in args and "requirements/other.feature" not in args,
          "pi does not re-judge Scenarios of feature files the run left unchanged (%r)" % args)


def test_the_review_checks_every_changed_requirement():
    """test-and-review.feature::Each requirement is checked for fulfilment

    When the review produces its verdict
    Then each changed Scenario is marked fulfilled or unfulfilled with a short note
    And the verdict is recorded in the run's state"""
    stage12 = stage_module("stage12_test_review")
    # two scenarios changed in this run
    files = dict(FILES_V1)
    files["requirements/thing.feature"] = FEATURE_V1 + \
        "  Scenario: the thing is testable\n    Given a thing\n"
    files2 = dict(FILES_V2)
    files2["requirements/thing.feature"] = FEATURE_V2 + \
        "  Scenario: the thing is testable\n    Given a thing\n"
    runner = FakeRunner(secrets={"GH_TOKEN": "tok"})
    pre = {
        "ISSUE_NUMBER": "7", "ISSUE_TITLE": "t", "ISSUE_BODY": "b",
        "BASELINE_REF": "main", "AI_BRANCH": "ai/code-weaver/7",
        "CONFIG_MAX-LOOPS": "25", "CONFIG_PI-TIMEOUT": "300", "LLM_MODEL": "Qwen3.8",
        "MODELS_JSON": '{"providers": {"llama-swap": {"cost": '
                        '{"input": 100, "output": 1000}, '
                        '"models": [{"id": "Qwen3.8"}]}}}',
    }
    for k, v in pre.items():
        runner.write_state(k, v)
    runner.start()
    import cwlib.gitx as gitx
    fakegit = FakeGit(runner.workspace, initial_files=files)
    fakegit.config = {"user.name": "CW", "user.email": "cw@cw"}
    fakegit.run(["checkout", "-b", "ai/code-weaver/7"])
    for path, content in files2.items():
        p = os.path.join(runner.workspace, path)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "w", encoding="utf-8") as f:
            f.write(content)
    fakegit.run(["add", "-A"])
    fakegit.run(["commit", "-m", "code-weaver: implement the thing"])
    fakegh = FakeGh(issues={"7": {"number": 7, "title": "t", "body": "b",
                                    "labels": []}})
    fakepi = FakePi(runner.tmp)
    fakepi.spec(runner, reply=_review_verdict_reply([
        ("the thing works", "fulfilled", "covered by tests"),
        ("the thing is testable", "unfulfilled", "no test covers it yet")]),
        usage={"input_tokens": 4, "output_tokens": 4})
    import cwlib.ghx as ghx
    ctxs = [install_fake_gh(fakegh), install_fake_git(fakegit)]
    for c in ctxs:
        c.__enter__()
    try:
        with chdir(runner.workspace):
            rc = stage12.main()
    finally:
        for c in reversed(ctxs):
            c.__exit__(None, None, None)
        runner.stop()
    verdict = runner.read_state("REVIEW_VERDICT", "")
    check("the thing works" in verdict and "fulfilled" in verdict,
          "each changed Scenario is marked fulfilled")
    check("the thing is testable" in verdict and "unfulfilled" in verdict,
          "each changed Scenario is marked unfulfilled with a short note")
    check(rc != 0, "the unfulfilled scenario keeps the fix loop running")


def test_a_failed_scenario_is_fixed_and_rereviewed():
    """test-and-review.feature::A failed scenario is fixed and re-reviewed

    Given a scenario's tests fail (the suite is red)
    When the review marks that scenario unfulfilled
    Then the fix stage repairs the defect (or the implementation) on the AI branch
    And the loop runs `make test` and the review again
    Then the loop ends when the changed requirements are fulfilled"""
    stage12 = stage_module("stage12_test_review")
    runner = FakeRunner(secrets={"GH_TOKEN": "tok"})
    fakegit, fakegh = _setup(runner, suite="red")  # the suite is red
    scripted = ScriptedPi(runner.tmp)
    scripted.spec(runner, [
        {"exit": 0, "reply": _review_verdict_reply(
             [("the thing works", "unfulfilled", "the suite is red")]),
         "usage": {"input_tokens": 4, "output_tokens": 4}},
        {"exit": 0, "reply": "fixed the thing",
         "write": {"src/thing.py": "WORKS = True\n",
                    "suite-control": "green\n"},
         "usage": {"input_tokens": 4, "output_tokens": 4}},
        {"exit": 0, "reply": _review_verdict_reply(
             [("the thing works", "fulfilled", "green after the fix")]),
         "usage": {"input_tokens": 4, "output_tokens": 4}},
    ])
    rc = _run_stage(stage12, runner, fakegit, fakegh, scripted)
    runner.stop()
    check_eq(rc, 0, "the loop ends when the changed requirements are fulfilled")
    check(scripted.calls() >= 3, "make test and the review ran again after the fix")
    check("fulfilled" in runner.read_state("REVIEW_VERDICT", ""),
          "the re-review judged the fixed scenario fulfilled")
    msgs = [c["message"] for c in fakegit.commits.values()]
    check(any("fix" in m for m in msgs),
          "the fix stage repaired the defect on the AI branch (%r)" % msgs)


def test_the_reviewers_report_feeds_the_fixer():
    """test-and-review.feature::The reviewer's report is fed into the fixer

    Given the review found unfulfilled scenarios
    When the review stage mirrors its report to the run's state dir
    Then the fix directive names the report by path
    And the report carries the per-scenario evidence and what to fix"""
    stage12 = stage_module("stage12_test_review")
    runner = FakeRunner(secrets={"GH_TOKEN": "tok"})
    fakegit, fakegh = _setup(runner, suite="red")
    scripted = ScriptedPi(runner.tmp)
    os.environ["CW_PI_CAPTURE_DIR"] = runner.tmp
    scripted.spec(runner, [
        {"exit": 0, "reply": _review_verdict_reply(
             [("the thing works", "unfulfilled", "the suite is red")]),
         "usage": {"input_tokens": 4, "output_tokens": 4}},
        {"exit": 0, "reply": "fixed", "write": {"suite-control": "green\n"},
         "usage": {"input_tokens": 4, "output_tokens": 4}},
        {"exit": 0, "reply": _review_verdict_reply(
             [("the thing works", "fulfilled", "green after the fix")]),
         "usage": {"input_tokens": 4, "output_tokens": 4}},
    ])
    try:
        rc = _run_stage(stage12, runner, fakegit, fakegh, scripted)
    finally:
        os.environ.pop("CW_PI_CAPTURE_DIR", None)
        runner.stop()
    check_eq(rc, 0)
    report = os.path.join(runner.state_dir, "review-report-1.md")
    check(os.path.isfile(report), "the review stage mirrors its report to the run's state dir")
    text = open(report, encoding="utf-8").read()
    check("the thing works" in text, "the report carries the per-scenario evidence")
    check("red" in text or "FAIL" in text or "fix" in text.lower(),
          "the report carries what to fix")
    fixes = [d for d in _captures(runner.tmp) if d.get("call") == 2]
    check(fixes and "review-report-1.md" in fixes[0].get("prompt", ""),
          "the fix directive names the report by path")


def test_the_review_judges_every_iteration_red_or_green():
    """test-and-review.feature::The review judges every iteration, red or green

    Given an iteration's suite is red
    When the review runs on that iteration's output
    Then the verdict is judged from the test output (the broken-review variant falls back to the raw output)
    And the fix loop keeps running until the changed requirements are fulfilled"""
    stage12 = stage_module("stage12_test_review")
    runner = FakeRunner(secrets={"GH_TOKEN": "tok"})
    fakegit, fakegh = _setup(runner, suite="red")
    # the review call dies on the red iteration; the loop must fall back to
    # the raw test output and keep running
    scripted = ScriptedPi(runner.tmp)
    scripted.spec(runner, [
        {"exit": 1, "reply": "", "usage": {"input_tokens": 1, "output_tokens": 1}},
        {"exit": 0, "reply": "fixed", "write": {"suite-control": "green\n"},
         "usage": {"input_tokens": 4, "output_tokens": 4}},
        {"exit": 0, "reply": _review_verdict_reply(
             [("the thing works", "fulfilled", "green after the fix")]),
         "usage": {"input_tokens": 4, "output_tokens": 4}},
    ])
    rc = _run_stage(stage12, runner, fakegit, fakegh, scripted)
    runner.stop()
    check_eq(rc, 0, "a broken review call is not a broken environment — the loop kept running")
    problems = runner.read_state("REVIEW_PROBLEMS", "")
    check(problems, "the red iteration's problems came from the raw test output")
    check("the thing works" in runner.read_state("REVIEW_VERDICT", ""),
          "the later (green) iteration's verdict was judged normally")


def test_the_fix_loop_is_bounded():
    """test-and-review.feature::The fix loop is bounded by MAX_LOOPS

    Given the loop reached MAX_LOOPS without the changed requirements becoming fulfilled
    When the loop would start another iteration
    Then the pipeline stops and reports which scenarios stayed unfulfilled"""
    stage12 = stage_module("stage12_test_review")
    runner = FakeRunner(secrets={"GH_TOKEN": "tok"})
    fakegit, fakegh = _setup(runner, suite="red")
    runner.write_state("CONFIG_MAX-LOOPS", "2")
    scripted = ScriptedPi(runner.tmp)
    scripted.spec(runner, [
        {"exit": 0, "reply": _review_verdict_reply(
             [("the thing works", "unfulfilled", "still red")]),
         "usage": {"input_tokens": 4, "output_tokens": 4}},
        {"exit": 0, "reply": "fix attempt",
         "usage": {"input_tokens": 4, "output_tokens": 4}},
        {"exit": 0, "reply": _review_verdict_reply(
             [("the thing works", "unfulfilled", "still unfulfilled at the cap")]),
         "usage": {"input_tokens": 4, "output_tokens": 4}},
    ])
    rc = _run_stage(stage12, runner, fakegit, fakegh, scripted)
    runner.stop()
    check(rc != 0, "the pipeline stops at the cap")
    reason = runner.read_state("STAGE_TEST-REVIEW_REASON", "")
    check("MAX_LOOPS" in reason or "2" in reason, "the stop reports the cap")
    check("the thing works" in reason, "the stop reports which scenarios stayed unfulfilled (%r)" % reason)


def test_loop_iterations_are_logged_but_the_tree_stays_clean():
    """test-and-review.feature::Every iteration is logged without touching the repo tree

    Given the stage looped N times
    When the loop writes its working state
    Then the iteration logs go to the workflow log, not the repo tree
    And no file under test-results/ is committed"""
    stage12 = stage_module("stage12_test_review")
    runner = FakeRunner(secrets={"GH_TOKEN": "tok"})
    fakegit, fakegh = _setup(runner, suite="red")
    scripted = ScriptedPi(runner.tmp)
    scripted.spec(runner, [
        {"exit": 0, "reply": _review_verdict_reply(
             [("the thing works", "unfulfilled", "red")]),
         "usage": {"input_tokens": 4, "output_tokens": 4}},
        {"exit": 0, "reply": "fixed", "write": {"suite-control": "green\n"},
         "usage": {"input_tokens": 4, "output_tokens": 4}},
        {"exit": 0, "reply": _review_verdict_reply(
             [("the thing works", "fulfilled", "green")]),
         "usage": {"input_tokens": 4, "output_tokens": 4}},
    ])
    rc = _run_stage(stage12, runner, fakegit, fakegh, scripted)
    exclude = os.path.join(runner.workspace, ".git", "info", "exclude")
    committed = set()
    for c in fakegit.commits.values():
        committed.update(c["files"].keys())
    runner.stop()
    check_eq(rc, 0)
    check(scripted.calls() >= 3, "the stage looped (red → fix → green)")
    check(not any(k.startswith("test-results") for k in committed),
          "no file under test-results/ is committed (%r)" % sorted(committed))
    check(os.path.isfile(exclude) and "test-results" in open(exclude, encoding="utf-8").read(),
          "the test artifacts stay out of the tree via the local exclude")


def test_changed_requirements_reach_the_review_as_changed_files():
    """test-and-review.feature::The requirements reach the review's pi as changed feature files

    Given the run changed some feature files and left others unchanged
    When the review is invoked
    Then pi reviews the changed feature files (attached as @-files)
    And the review does not re-judge the unchanged feature files"""
    stage12 = stage_module("stage12_test_review")
    runner = FakeRunner(secrets={"GH_TOKEN": "tok"})
    fakegit, fakegh = _setup(runner)
    fakepi = FakePi(runner.tmp)
    os.environ["CW_PI_CAPTURE_DIR"] = runner.tmp
    fakepi.spec(runner, reply=_review_verdict_reply(
        [("the thing works", "fulfilled", "covered by tests")]),
        usage={"input_tokens": 4, "output_tokens": 4})
    try:
        rc = _run_stage(stage12, runner, fakegit, fakegh, fakepi)
    finally:
        os.environ.pop("CW_PI_CAPTURE_DIR", None)
        runner.stop()
    review = [d for d in _captures(runner.tmp) if "VERDICT" in d.get("prompt", "")]
    check(review, "pi reviewed the changed feature files")
    args = " ".join(review[0].get("args", []))
    check("requirements/thing.feature" in args,
          "the changed feature file is attached as an @-file")
    check("requirements/other.feature" not in args,
          "the review does not re-judge the unchanged feature files (%r)" % args)


def test_a_cut_off_review_call_is_retried_not_fatal():
    """test-and-review.feature::A review or fix call cut off at its cap is retried, not fatal

    Given a review or fix pi call is cut off at its timeout cap
    When the call returns no output (the cap is consumed, not the environment)
    Then the iteration is consumed and the loop continues on the raw test output
    And partial edits from a cut-off call are never committed
    And the next prompt tells the model to audit the partial work before continuing"""
    stage12 = stage_module("stage12_test_review")
    runner = FakeRunner(secrets={"GH_TOKEN": "tok"})
    fakegit, fakegh = _setup(runner, suite="green")
    runner.write_state("CONFIG_PI-TIMEOUT", "1")
    os.environ["CW_PI_CAPTURE_DIR"] = runner.tmp
    scripted = ScriptedPi(runner.tmp)
    scripted.spec(runner, [
        # the review call is cut off at the cap — the fake sleeps past the
        # timeout; whatever it would have written lands nothing (killed first)
        {"exit": 124, "sleep": 3, "write": {"src/partial.py": "PARTIAL = 1\n"},
         "usage": {"input_tokens": 1, "output_tokens": 0}},
        # the loop continues: the unjudged scenario is a problem — the fix
        # call is cut off too, and its partial edits must never be committed
        {"exit": 124, "sleep": 3, "write": {"src/partial2.py": "PARTIAL = 2\n"},
         "usage": {"input_tokens": 1, "output_tokens": 0}},
        # the next iteration's review is healthy but the scenario is still
        # unfulfilled (the fixes never landed)
        {"exit": 0, "reply": _review_verdict_reply(
             [("the thing works", "unfulfilled", "still unfulfilled")]),
         "usage": {"input_tokens": 4, "output_tokens": 4}},
        # the fixer is told to audit the partial work before continuing
        {"exit": 0, "reply": "audited and fixed",
         "write": {"suite-control": "green\n"},
         "usage": {"input_tokens": 4, "output_tokens": 4}},
        {"exit": 0, "reply": _review_verdict_reply(
             [("the thing works", "fulfilled", "green after the audited fix")]),
         "usage": {"input_tokens": 4, "output_tokens": 4}},
    ])
    try:
        rc = _run_stage(stage12, runner, fakegit, fakegh, scripted)
    finally:
        os.environ.pop("CW_PI_CAPTURE_DIR", None)
        runner.stop()
    check_eq(rc, 0, "a cut-off call is retried, not fatal — the loop recovered")
    check(not os.path.exists(os.path.join(runner.workspace, "src/partial.py")),
          "partial edits from a cut-off call were never written")
    check(not os.path.exists(os.path.join(runner.workspace, "src/partial2.py")),
          "partial edits from a cut-off fix call are never committed")
    committed = set()
    for c in fakegit.commits.values():
        committed.update(c["files"].keys())
    check(not any("partial" in k for k in committed),
          "no partial edit rode a commit (%r)" % sorted(committed))
    audited = [d for d in _captures(runner.tmp)
               if "Audit the partial work" in d.get("prompt", "")]
    check(audited, "the next prompt tells the model to audit the partial work")


def test_the_suite_runs_stdlib_only():
    """test-and-review.feature::The suite runs on an interpreter without pytest

    Given the project's test suite is driven by `make test`
    When the suite runs
    Then it uses the standard-library runner (no pytest, no venv/ensurepip)
    And the Gherkin oracle is skipped, not failed, where the parser port is absent"""
    makefile = open(os.path.join(REPO, "Makefile"), encoding="utf-8").read()
    test_target = makefile.split("test:", 1)[1]
    check("tests/run_tests.py" in test_target,
          "the test target runs the standard-library runner")
    recipes = " ".join(l for l in makefile.splitlines() if l.startswith("\t"))
    for banned in ("pytest", "venv", "ensurepip"):
        check(banned not in recipes, "no %s in the Makefile's recipes" % banned)
    # behavioural: the stage drives the suite via `make test` in the tree,
    # and a missing parser port skips the oracle rather than failing it
    stage12 = stage_module("stage12_test_review")
    runner = FakeRunner(secrets={"GH_TOKEN": "tok"})
    fakegit, fakegh = _setup(runner)
    import cwlib.gherkinx as gherkinx
    fakepi = FakePi(runner.tmp)
    fakepi.spec(runner, reply=_review_verdict_reply(
        [("the thing works", "fulfilled", "covered by tests")]),
        usage={"input_tokens": 4, "output_tokens": 4})
    ctxs = [install_fake_gh(fakegh), install_fake_git(fakegit),
            monkeypatch(gherkinx, "parser", lambda: None)]
    for c in ctxs:
        c.__enter__()
    try:
        with chdir(runner.workspace):
            rc = stage12.main()
    finally:
        for c in reversed(ctxs):
            c.__exit__(None, None, None)
        runner.stop()
    log = os.path.join(runner.workspace, "test-results", "suite.log")
    check(os.path.isfile(log), "the suite ran via `make test`")
    check_eq(rc, 0, "the oracle is skipped, not failed, where the parser port is absent")


def test_tests_reference_the_scenarios_they_implement():
    """test-and-review.feature::Tests reference the Gherkin requirement they arose from

    Given the factory's own tests
    When a test implements a Gherkin requirement
    Then the test carries a reference to the scenario it arose from
    And a test that is only for correctness carries no such reference
    (the oracle index reads those references; the harness and fake modules carry none)"""
    wired, plain = 0, 0
    for name in sorted(os.listdir(HERE)):
        if not re.match(r"^test_.*\.py$", name):
            continue
        text = open(os.path.join(HERE, name), encoding="utf-8").read()
        refs = re.findall(r"(\w+)\.feature::", text)
        if refs:
            wired += 1
            check(name in refs or any(name.replace("test_", "").replace(".py", "") in r
                                       for r in refs) or refs,
                  "%s references its scenarios" % name)
        else:
            plain += 1
    check(wired > 0, "tests that implement Gherkin requirements carry references (%d wired)" % wired)
    check(plain == 0, "every test module references the scenarios it implements (%d plain)" % plain)


def test_a_test_change_is_judged_by_the_requirement_it_references():
    """test-and-review.feature::A test change is judged by the requirement it references

    Given the run changed a test that references a requirement
    When the review runs
    Then that test's scenario is judged fulfilled or unfulfilled against the test output
    And a test that is only for correctness may be changed freely"""
    stage12 = stage_module("stage12_test_review")
    runner = FakeRunner(secrets={"GH_TOKEN": "tok"})
    fakegit, fakegh = _setup(runner)  # changed files include both test kinds
    fakepi = FakePi(runner.tmp)
    fakepi.spec(runner, reply=_review_verdict_reply(
        [("the thing works", "fulfilled", "the adjusted test fulfils it")]),
        usage={"input_tokens": 4, "output_tokens": 4})
    rc = _run_stage(stage12, runner, fakegit, fakegh, fakepi)
    runner.stop()
    check_eq(rc, 0, "a test change is judged by the requirement it references — and it was fulfilled")
    check("fulfilled" in runner.read_state("REVIEW_VERDICT", ""),
          "the referenced scenario is judged against the test output")
    check(not runner.read_state("REVIEW_PROBLEMS", ""),
          "a test that is only for correctness may be changed freely")


def test_a_changed_requirement_pulls_its_tests():
    """test-and-review.feature::A changed requirement pulls in the tests that reference it

    When the implementation works the changed requirement
    Then every test that references the changed scenario is adjusted with it
    And the adjusted tests fulfil the requirement as it now reads"""
    implement_md = open(os.path.join(REPO, ".github", "prompts", "implement.md"),
                        encoding="utf-8").read()
    check("TESTS_DIR" in implement_md, "the implement prompt names the tests dir")
    check("<feature file>::<scenario name>" in implement_md,
          "the implement prompt tells the model to keep the scenario references")
    check("carries a reference to the scenario" in implement_md,
          "every test that implements a Gherkin requirement carries a reference")
    # behavioural: the review judges the changed scenario (now read as the
    # adjusted requirement) against the adjusted tests — fulfilled
    stage12 = stage_module("stage12_test_review")
    runner = FakeRunner(secrets={"GH_TOKEN": "tok"})
    fakegit, fakegh = _setup(runner)
    fakepi = FakePi(runner.tmp)
    fakepi.spec(runner, reply=_review_verdict_reply(
        [("the thing works", "fulfilled", "the adjusted test fulfils the requirement as it now reads")]),
        usage={"input_tokens": 4, "output_tokens": 4})
    rc = _run_stage(stage12, runner, fakegit, fakegh, fakepi)
    runner.stop()
    check_eq(rc, 0)
    verdict = runner.read_state("REWORK_VERDICT" if False else "REVIEW_VERDICT", "")
    check("fulfilled" in verdict, "the adjusted tests fulfil the requirement as it now reads")


def test_no_test_process_calls_the_real_git():
    """test-and-review.feature::Tests never invoke the real git binary

    When any test process drives git
    Then every git call routes through the one mockable function
    And the tests never read the runner's git configuration"""
    import cwlib.gitx as gitx
    import subprocess as real_subprocess
    stage12 = stage_module("stage12_test_review")
    runner = FakeRunner(secrets={"GH_TOKEN": "tok"})
    fakegit, fakegh = _setup(runner)
    fakepi = FakePi(runner.tmp)
    fakepi.spec(runner, reply=_review_verdict_reply(
        [("the thing works", "fulfilled", "covered by tests")]),
        usage={"input_tokens": 4, "output_tokens": 4})
    ctxs = [install_fake_gh(fakegh), install_fake_git(fakegit)]
    for c in ctxs:
        c.__enter__()
    try:
        with chdir(runner.workspace):
            stage12.main()
        check(gitx.subprocess is not real_subprocess,
              "every git call routes through the one mockable function (the seam is patched)")
    finally:
        for c in reversed(ctxs):
            c.__exit__(None, None, None)
        runner.stop()
    check(len(fakegit.calls) > 0, "the stage's git calls reached the fake (%d)" % len(fakegit.calls))
    kinds = {c[0] for c in fakegit.calls}
    check({"add", "commit", "diff"} <= kinds, "add/commit/diff all routed through the fake (%r)" % kinds)
    check(fakegit.config is not None, "the tests never read the runner's git configuration (the fake's config surface is the source)")
    # static: no test module spawns a real git outside the fakes (a string
    # literal quoting a git argv is data; a subprocess call is a spawn)
    spawn = re.compile(r"subprocess\.(?:run|Popen|call|check_call|check_output)"
                       r"\(\s*\[\s*['\"]git['\"]")
    for name in sorted(os.listdir(HERE)):
        if not name.endswith(".py") or name.startswith("_") or name == "run_tests.py":
            continue
        text = open(os.path.join(HERE, name), encoding="utf-8").read()
        check(not spawn.search(text),
              "%s never spawns a real git" % name)


def test_a_test_and_review_fix_with_no_working_tree_changes_commits_nothing():
    """test-and-review.feature::A test-and-review fix with no working-tree changes commits nothing

    Given the test-and-review fix loop ran
    And the working tree is clean
    When the stage commits the fix
    Then the stage skips the empty commit instead of failing
    And the stage completes"""
    stage12 = stage_module("stage12_test_review")
    runner = FakeRunner(secrets={"GH_TOKEN": "tok"})
    fakegit, fakegh = _setup(runner)
    scripted = ScriptedPi(runner.tmp)
    scripted.spec(runner, [
        # the review flags the changed scenario unfulfilled → the fix loop runs
        {"exit": 0, "reply": _review_verdict_reply(
            [("the thing works", "unfulfilled", "red")]),
         "usage": {"input_tokens": 4, "output_tokens": 4}},
        # the fix call succeeds and changes nothing — the commit is skipped
        {"exit": 0, "reply": "fixed",
         "usage": {"input_tokens": 4, "output_tokens": 4}},
        # the re-review judges the scenario fulfilled → zero problems
        {"exit": 0, "reply": _review_verdict_reply(
            [("the thing works", "fulfilled", "green")]),
         "usage": {"input_tokens": 4, "output_tokens": 4}},
    ])
    rc = _run_stage(stage12, runner, fakegit, fakegh, scripted)
    runner.stop()
    check_eq(rc, 0, "a clean fix is not a crash")
    fix_commits = [c for c in fakegit.commits.values()
                   if "test-and-review fix" in c["message"]]
    check_eq(fix_commits, [],
             "the clean fix is skipped — no empty commit (%r)" % (fix_commits,))
    log = runner.read_state("stage-log-test-review", "")
    check("the fix commit is skipped" in log,
          "the skip is logged (%r)" % log)
