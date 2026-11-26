"""Tests wiring the guard-rail.feature scenarios (factory check stages)."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from _harness import (FakeRunner, monkeypatch, envpatch, check, check_eq,
                      stage_module, chdir)
from _fakes import (FakeGh, FakeGit, FakePi, ScriptedPi,
                    install_fake_gh, install_fake_git)
from _text import wf

FEATURE_V1 = "Feature: thing\n\n  Scenario: the thing works\n    Given a thing\n"
FEATURE_V2 = ("Feature: thing\n\n"
              "  Scenario: the thing works\n    Given a thing\n"
              "    When it is used\n    Then it works twice\n")


def _runner(prestate=None, files=None):
    files = files if files is not None else {
        "README.md": "# target\n",
        "src/app.py": "A = 1\n",
        "requirements/thing.feature": FEATURE_V1,
    }
    pre = {
        "ISSUE_NUMBER": "7", "ISSUE_TITLE": "make the thing",
        "ISSUE_BODY": "b", "IS_BUG": "false", "BASELINE_REF": "main",
        "AI_BRANCH": "ai/code-weaver/7", "MAX_LOOPS": "25",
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


def _commit(runner, fakegit, message, files):
    import cwlib.gitx as gitx
    for path, content in files.items():
        p = os.path.join(runner.workspace, path)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "w", encoding="utf-8") as f:
            f.write(content)
    fakegit.run(["add", "-A"])
    fakegit.run(["commit", "-m", message])
    return fakegit.head


def test_a_clean_stage_passes_the_guard():
    """guard-rail.feature::A clean stage passes the guard

    Given the requirement-extraction stage only touched files under requirements/
    When the requirement-check stage compares the working tree against the baseline
    Then the check reports OK
    And the pipeline proceeds to the update stage and then to the plan stage"""
    runner, fakegit, fakegh = _runner()
    _commit(runner, fakegit, "code-weaver: extraction for issue 7",
            {"requirements/thing.feature": FEATURE_V2})
    baseline = sorted(fakegit.commits)[0]
    runner.write_state("STAGE_TIP_EXTRACT", baseline)
    stage4 = stage_module("stage4_extract_check")
    scripted = ScriptedPi(runner.tmp)
    scripted.spec(runner, [{"exit": 1, "reply": "",
                             "usage": {"input_tokens": 1, "output_tokens": 0}}])
    ctxs = [install_fake_gh(fakegh), install_fake_git(fakegit)]
    for c in ctxs:
        c.__enter__()
    try:
        with chdir(runner.workspace):
            rc = stage4.main()
    finally:
        for c in reversed(ctxs):
            c.__exit__(None, None, None)
        runner.stop()
    check_eq(rc, 0, "the check reports OK")
    check_eq(runner.read_state("STAGE_EXTRACT-CHECK_STATUS"), "complete")
    check_eq(scripted.calls(), 0, "a clean stage needs no repair pi call")
    fac = wf("factory")
    check("requirement-check" in fac and "update" in fac and "plan" in fac,
          "the pipeline proceeds to the update stage and then to the plan stage")


def test_a_leaking_stage_is_repaired_by_a_pi_call_not_restarted():
    """guard-rail.feature::A leaking stage is repaired by a pi call, not restarted

    Given the requirement-extraction stage also edited src/app.py
    When the requirement-check stage finds the off-limits change in the working tree
    Then the guard calls pi to repair the violation — the stage is not reverted and re-run
    And the call names src/app.py as the file that changed off-limits
    And the call instructs pi to revert the changes to the named files
    And the call instructs pi to keep the stage's own work valid against the task its initial instructions gave it
    And the allowed changes under requirements/ stay intact
    And a clean re-check lets the pipeline proceed to the update stage and then to the plan stage without re-running the extraction stage"""
    runner, fakegit, fakegh = _runner()
    _commit(runner, fakegit, "code-weaver: extraction for issue 7",
            {"requirements/thing.feature": FEATURE_V2,
             "src/app.py": "A = 2\n"})
    baseline = sorted(fakegit.commits)[0]
    runner.write_state("STAGE_TIP_EXTRACT", baseline)
    stage4 = stage_module("stage4_extract_check")
    scripted = ScriptedPi(runner.tmp)
    scripted.spec(runner, [
        {"exit": 0, "reply": "reverted the off-limits change, kept the delta",
         "usage": {"input_tokens": 4, "output_tokens": 4}},
    ])
    os.environ["CW_PI_CAPTURE_DIR"] = runner.tmp
    ctxs = [install_fake_gh(fakegh), install_fake_git(fakegit)]
    for c in ctxs:
        c.__enter__()
    try:
        with chdir(runner.workspace):
            rc = stage4.main()
    finally:
        for c in reversed(ctxs):
            c.__exit__(None, None, None)
        os.environ.pop("CW_PI_CAPTURE_DIR", None)
        runner.stop()
    check_eq(rc, 0, "a clean re-check lets the pipeline proceed")
    check_eq(open(os.path.join(runner.workspace, "src/app.py"),
                  encoding="utf-8").read(), "A = 1\n",
             "the off-limits file is reverted to the baseline's content")
    check_eq(open(os.path.join(runner.workspace, "requirements/thing.feature"),
                  encoding="utf-8").read(), FEATURE_V2,
             "the allowed changes under requirements/ stay intact")
    import json
    caps = [json.loads(l) for l in open(os.path.join(runner.tmp,
                                                      "cwpi-captures.jsonl"),
                                         encoding="utf-8")]
    check(len(caps) == 1, "exactly one pi call — the extraction stage is not re-run")
    check("src/app.py" in caps[0]["prompt"],
          "the call names src/app.py as the file that changed off-limits")
    check("revert" in caps[0]["prompt"],
          "the call instructs pi to revert the changes to the named files")
    check(("keep" in caps[0]["prompt"] or "stay valid" in caps[0]["prompt"]
           or "valid" in caps[0]["prompt"]),
          "the call instructs pi to keep the stage's own work valid")
    check_eq(runner.read_state("STAGE_EXTRACT-CHECK_STATUS"), "complete")


def test_the_allowed_file_set_is_per_stage():
    """guard-rail.feature::The allowed file set is per-stage

    Given the pipeline defines an allowed file set per check stage
    Then the requirement-check allows only requirements/
    And the update-check allows only requirements/
    And the plan-check allows only plans/
    And the implement-check allows everything except requirements/ and the other issues' plans
    And the implement-check does not allow requirements/"""
    from cwlib import guard
    ctx = {"requirements_dir": "requirements", "plan_dir": "plans",
           "issue_number": "7", "no_plan": False}
    ok = guard.allowed_set("requirement-check", dict(ctx))
    check(ok("requirements/thing.feature"),
          "the requirement-check allows only requirements/")
    check(not ok("plans/7.md") and not ok("src/a.py"),
          "the requirement-check allows only requirements/")
    ok = guard.allowed_set("update-check", dict(ctx))
    check(ok("requirements/thing.feature") and not ok("plans/7.md"),
          "the update-check allows only requirements/")
    ok = guard.allowed_set("plan-check", dict(ctx))
    check(ok("plans/7.md"), "the plan-check allows only the issue's own plan")
    check(not ok("plans/9.md") and not ok("requirements/thing.feature"),
          "the plan-check allows only plans/ (the issue's own file)")
    ok = guard.allowed_set("implement-check", dict(ctx))
    check(not ok("requirements/thing.feature"),
          "the implement-check does not allow requirements/")
    check(not ok("plans/9.md"), "no other issues' plan is allowed")
    check(ok("plans/7.md"), "the current issue's plan is re-allowed")
    check(ok("tests/test_a.py") and ok("src/a.py"),
          "the implement-check allows everything else")
    check(ok("a/b/__pycache__/c.pyc"), "pycache at any depth is re-allowed")


def test_a_requirement_edited_during_implementation_is_reverted_in_place():
    """guard-rail.feature::A requirement edited during implementation is reverted in place

    Given the implement stage edited a file under requirements/
    When the implement-check stage runs
    Then the guard calls pi with the changed file named to revert the edit — no loop back to the plan stage
    And the same call confirms the implementation's work based on the plan is still valid"""
    runner, fakegit, fakegh = _runner(files={
        "README.md": "# target\n",
        "plans/7.md": "# 7 — make the thing\n\n## Steps\n\n- [x] implement\n",
        "requirements/thing.feature": FEATURE_V1,
    })
    _commit(runner, fakegit, "code-weaver: implement step",
            {"plans/7.md": "# 7 — make the thing\n\n## Steps\n\n- [x] implement\n"
                           "- [x] the next step\n",
             "requirements/thing.feature": FEATURE_V2})
    baseline = sorted(fakegit.commits)[0]
    runner.write_state("STAGE_TIP_IMPLEMENT", baseline)
    stage11 = stage_module("stage11_implement_check")
    scripted = ScriptedPi(runner.tmp)
    scripted.spec(runner, [
        {"exit": 0, "reply": "reverted the requirement edit; the plan's work is valid",
         "usage": {"input_tokens": 4, "output_tokens": 4}},
    ])
    os.environ["CW_PI_CAPTURE_DIR"] = runner.tmp
    ctxs = [install_fake_gh(fakegh), install_fake_git(fakegit)]
    for c in ctxs:
        c.__enter__()
    try:
        with chdir(runner.workspace):
            rc = stage11.main()
    finally:
        for c in reversed(ctxs):
            c.__exit__(None, None, None)
        os.environ.pop("CW_PI_CAPTURE_DIR", None)
        runner.stop()
    check_eq(rc, 0)
    check_eq(open(os.path.join(runner.workspace, "requirements/thing.feature"),
                  encoding="utf-8").read(), FEATURE_V1,
             "the guard reverts the requirement edit in place")
    plan = open(os.path.join(runner.workspace, "plans/7.md"), encoding="utf-8").read()
    check("the next step" in plan, "the implementation's plan-based work stays valid")
    import json
    caps = [json.loads(l) for l in open(os.path.join(runner.tmp,
                                                      "cwpi-captures.jsonl"),
                                         encoding="utf-8")]
    check(len(caps) == 1, "no loop back to the plan stage — the single call is the repair")
    check("requirements/thing.feature" in caps[0]["prompt"],
          "the call names the changed file to revert the edit")


def test_guard_repairs_are_capped():
    """guard-rail.feature::Guard repairs are capped

    Given the loop caps are non-zero
    And the same generation stage keeps leaking the same off-limits file
    When the guard's repair call runs MAX_LOOPS times without clearing the violation
    Then the pipeline stops with a failure report listing the violations"""
    runner, fakegit, fakegh = _runner(prestate={"MAX_LOOPS": "2"})
    _commit(runner, fakegit, "code-weaver: extraction for issue 7",
            {"requirements/thing.feature": FEATURE_V2,
             "src/app.py": "A = 2\n"})
    baseline = sorted(fakegit.commits)[0]
    runner.write_state("STAGE_TIP_EXTRACT", baseline)
    stage4 = stage_module("stage4_extract_check")
    scripted = ScriptedPi(runner.tmp)
    # the repair dies, and the deterministic revert cannot land either:
    # the same off-limits file keeps leaking iteration after iteration
    fakegit.fail_checkout_paths = {"src/app.py"}
    scripted.spec(runner, [
        {"exit": 1, "reply": "the repair call failed",
         "usage": {"input_tokens": 4, "output_tokens": 4}},
    ])
    ctxs = [install_fake_gh(fakegh), install_fake_git(fakegit)]
    for c in ctxs:
        c.__enter__()
    try:
        with chdir(runner.workspace):
            rc = stage4.main()
    finally:
        for c in reversed(ctxs):
            c.__exit__(None, None, None)
        runner.stop()
    check(rc != 0, "the pipeline stops when the cap is exhausted")
    reason = runner.read_state("STAGE_EXTRACT-CHECK_REASON", "")
    check("capped" in reason or "2" in reason, "the failure report names the cap")
    check("src/app.py" in reason, "the failure report lists the violations (%r)" % reason)
    check(scripted.calls() >= 2, "the repair call ran once per iteration up to the cap")


def test_all_four_checks_share_one_implementation():
    """guard-rail.feature::All four checks share one implementation

    Given the checks are implemented as one shared guard (one script, four call sites)
    Then each check collects the files changed against its own baseline
    And compares them against its per-stage allowed set
    And repairs a violation with a pi call — the off-limits files named, told to be reverted, the stage's own work told to stay valid"""
    from _text import read_rel
    sites = {
        "stage4_extract_check.py": "requirement-check",
        "stage6_update_check.py": "update-check",
        "stage8_plan_check.py": "plan-check",
        "stage11_implement_check.py": "implement-check",
    }
    for script, kind in sites.items():
        src = read_rel(".github/scripts/%s" % script)
        check("from cwlib import guard" in src,
              "%s routes through the shared guard" % script)
        check('"%s"' % kind in src,
              "%s declares its per-stage guard kind" % script)
        check("guard.check" in src or "guard.run" in src,
              "%s calls the shared guard implementation" % script)
    from _harness import stage_module
    mods = [stage_module(s.replace(".py", "")) for s in sites]
    check(len({m.guard for m in mods}) == 1,
          "one shared guard module, four call sites")
    src = read_rel(".github/scripts/cwlib/guard.py")
    check("collect_changes" in src and "allowed_set" in src and "def repair" in src,
          "the shared guard collects, compares against the per-stage allowed set, and repairs with a pi call")
    check("revert" in src and "off-limits" in src,
          "the repair names the off-limits files and tells pi to keep the stage's own work valid")


def test_a_stages_guard_judges_only_that_stages_work():
    """guard-rail.feature::A stage's guard judges only that stage's work

    Given a stage started after earlier stages had committed their outputs
    When the stage's guard collects working-tree changes
    Then it measures them against the branch tip recorded as that stage started
    And outputs committed by earlier stages are not treated as off-limits"""
    runner, fakegit, fakegh = _runner()
    # an earlier stage committed a requirements change (and a src leak)
    tip_after_earlier = _commit(
        runner, fakegit, "code-weaver: extraction for issue 7",
        {"requirements/thing.feature": FEATURE_V2, "src/app.py": "A = 2\n"})
    # the plan stage starts at that tip and does plan work only
    _commit(runner, fakegit, "code-weaver: plan for issue 7",
            {"plans/7.md": "# 7 — make the thing\n\n## Steps\n\n- [ ] step one\n"})
    runner.write_state("STAGE_TIP_PLAN", tip_after_earlier)
    stage8 = stage_module("stage8_plan_check")
    scripted = ScriptedPi(runner.tmp)
    scripted.spec(runner, [{"exit": 1, "reply": "",
                             "usage": {"input_tokens": 1, "output_tokens": 0}}])
    ctxs = [install_fake_gh(fakegh), install_fake_git(fakegit)]
    for c in ctxs:
        c.__enter__()
    try:
        with chdir(runner.workspace):
            rc = stage8.main()
    finally:
        for c in reversed(ctxs):
            c.__exit__(None, None, None)
        runner.stop()
    check_eq(rc, 0, "outputs committed by earlier stages are not treated as off-limits")
    check_eq(scripted.calls(), 0,
             "the earlier stages' outputs did not trigger a repair — the guard judged only this stage's work")
