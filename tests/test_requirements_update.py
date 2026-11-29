"""Tests wiring the requirements-update.feature scenarios."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from _harness import FakeRunner, monkeypatch, envpatch, check, check_eq, stage_module, chdir
from _fakes import FakeGh, FakeGit, FakePi, install_fake_gh, install_fake_git
from _text import wf, readme


def _run_update(prestate=None, secrets=None, fake_spec=None, workspace_files=None,
                inputs=None):
    runner = FakeRunner(secrets=secrets or {"GH_TOKEN": "tok"},
                        prestate=prestate or {},
                        inputs=inputs or {},
                        files=workspace_files or {})
    runner.start()
    stage5 = stage_module("stage5_update")
    fakepi = None
    if fake_spec is not None:
        fakepi = FakePi(runner.tmp)
        fakepi.spec(runner, **fake_spec)
    fakegit = FakeGit(runner.workspace,
                      initial_files=workspace_files or {"requirements/one.feature":
                                                        "Feature: one\n"})
    # the runner user's own git configuration carries the commit identity
    fakegit.config = {"user.name": "Code Weaver",
                      "user.email": "weaver@code-weaver"}
    gh = FakeGh()
    ctxs = [install_fake_gh(gh), install_fake_git(fakegit)]
    for c in ctxs:
        c.__enter__()
    try:
        with chdir(runner.workspace):
            rc = stage5.main()
    finally:
        for c in reversed(ctxs):
            c.__exit__(None, None, None)
        runner.stop()
    return runner, gh, fakegit, fakepi, rc


def test_update_stage_runs_between_extraction_and_planning():
    """requirements-update.feature::The update stage runs between the requirement-extraction and the planning stages

    With AUTO_UPDATE on, the run's pipeline has passed
    requirement-extraction and the update stage runs before the planning
    stage."""
    fac = wf("factory")
    # the needs: chain places update after extract-check and before plan
    i_extract_check = fac.index("  extract-check:")
    i_update = fac.index("  update:")
    i_update_check = fac.index("  update-check:")
    i_plan = fac.index("  plan:")
    check(i_extract_check < i_update < i_update_check < i_plan,
          "the workflow orders update after the extraction check and before the plan")
    update_job = fac[i_update: i_update_check]
    check("needs: extract-check" in update_job,
          "the update stage needs the extract-check stage (it has passed requirement-extraction)")
    check("needs: update-check" in fac[i_plan: i_plan + 400],
          "the plan stage needs the update-check stage (update ran before planning)")


def test_undeclared_auto_update_runs_the_update_stage():
    """requirements-update.feature::A target that leaves AUTO_UPDATE undeclared runs with the update stage

    The trigger resolves the run's configuration: AUTO_UPDATE resolves to
    its true default and the run's pipeline runs the update stage (the
    stage does not skip itself)."""
    prestate = {"ISSUE_NUMBER": "7", "AI_BRANCH": "ai/code-weaver/7",
                "BASELINE_REF": "main", "EXT_ENV_DECLARED": "false"}
    # AUTO_UPDATE is undeclared: it resolves to its true default
    from cwlib import config as cx
    with envpatch({"CW_AUTO_UPDATE": None}):
        value, source = cx.resolve("auto-update")
    check_eq(value, "true", "AUTO_UPDATE resolves to its true default when undeclared")
    runner, gh, fakegit, fakepi, rc = _run_update(
        prestate=prestate,
        fake_spec={"reply": "NO UPDATE", "exit": 0,
                   "usage": {"input_tokens": 3, "output_tokens": 3}})
    check_eq(rc, 0, "the update stage runs (it is not skipped)")
    check(runner.read_state("STAGE_UPDATE_STATUS") in ("complete", "skipped"),
          "the stage recorded an outcome")
    check_eq(runner.read_state("STAGE_UPDATE_STATUS"), "complete",
             "with AUTO_UPDATE at its true default the stage runs and completes")


def test_update_stage_updates_all_requirements_to_newest():
    """requirements-update.feature::The update stage updates all requirements to the newest version

    With AUTO_UPDATE on, when the update stage runs, every requirement is
    updated to the newest version (the files the update touched are the
    oracle's feature files; the stage records that the update was
    performed)."""
    oracle = "Feature: one\n  Scenario: the old wording\n    Given the old state\n"
    prestate = {"ISSUE_NUMBER": "7", "AI_BRANCH": "ai/code-weaver/7",
                "BASELINE_REF": "main", "EXT_ENV_DECLARED": "false"}
    newest = "Feature: one\n  Scenario: the newest wording\n    Given the newest state\n"
    runner, gh, fakegit, fakepi, rc = _run_update(
        prestate=prestate,
        workspace_files={"requirements/one.feature": oracle,
                         "requirements/two.feature": "Feature: two\n"},
        fake_spec={"reply": "updated: requirements/one.feature, requirements/two.feature",
                   "exit": 0,
                   "write": {"requirements/one.feature": newest,
                             "requirements/two.feature":
                             "Feature: two\n  Scenario: newest two\n    When x\n"},
                   "usage": {"input_tokens": 9, "output_tokens": 9}})
    check_eq(rc, 0, "the update stage completes")
    check_eq(runner.read_state("UPDATE_PERFORMED"), "true",
             "the stage records that the update was performed")
    check(runner.read_file("requirements/one.feature") == newest,
          "every requirement is updated to the newest version")


def test_gherkin_requirement_can_prohibit_an_update():
    """requirements-update.feature::A Gherkin requirement can prohibit the update of a requirement

    A Gherkin requirement that prohibits a requirement from being updated:
    the prohibited requirement is left at its current version, and the
    requirements no Gherkin requirement prohibits are updated to the newest
    version."""
    prohibited = ("Feature: freeze\n"
                  "  Scenario: The frozen requirement is prohibited from being updated\n"
                  "    Given a requirement that prohibits the update of requirements/frozen.feature\n"
                  "    Then it stays at its current version\n")
    frozen = "Feature: frozen\n  Scenario: frozen scenario\n    Given frozen\n"
    movable = "Feature: movable\n  Scenario: old\n    Given old\n"
    prestate = {"ISSUE_NUMBER": "7", "AI_BRANCH": "ai/code-weaver/7",
                "BASELINE_REF": "main", "EXT_ENV_DECLARED": "false"}
    runner, gh, fakegit, fakepi, rc = _run_update(
        prestate=prestate,
        workspace_files={"requirements/freeze.feature": prohibited,
                         "requirements/frozen.feature": frozen,
                         "requirements/movable.feature": movable},
        fake_spec={"reply": "updated: requirements/movable.feature",
                   "exit": 0,
                   "write": {"requirements/movable.feature":
                             "Feature: movable\n  Scenario: newest\n    Given newest\n"},
                   "usage": {"input_tokens": 4, "output_tokens": 4}})
    stage5 = stage_module("stage5_update")
    # the prohibition is derived from the Gherkin oracle in the workspace
    import os as _os
    cwd = _os.getcwd()
    try:
        _os.chdir(runner.workspace)
        prohibited_set = stage5.prohibited_files(
            {"requirements-dir": "requirements/"})
    finally:
        _os.chdir(cwd)
    check("requirements/frozen.feature" in prohibited_set
          or "frozen.feature" in prohibited_set,
          "the Gherkin requirement prohibits the frozen requirement (got %r)"
          % sorted(prohibited_set))
    check(runner.read_file("requirements/frozen.feature") == frozen,
          "the prohibited requirement is left at its current version")
    check(runner.read_file("requirements/movable.feature")
          .startswith("Feature: movable\n  Scenario: newest"),
          "the requirements no Gherkin requirement prohibits are updated to the newest version")


def test_an_update_with_no_working_tree_changes_commits_nothing():
    """requirements-update.feature::An update with no working-tree changes commits nothing

    Given the update stage finished
    And the working tree is clean
    When the update stage commits the work
    Then the stage skips the empty commit instead of failing
    And the stage completes"""
    runner, gh, fakegit, fakepi, rc = _run_update(
        prestate={"ISSUE_NUMBER": "7", "AI_BRANCH": "ai/code-weaver/7",
                  "BASELINE_REF": "main", "EXT_ENV_DECLARED": "false"},
        workspace_files={"requirements/one.feature": "Feature: one\n"},
        fake_spec={"reply": "NO UPDATE", "exit": 0,
                   "usage": {"input_tokens": 4, "output_tokens": 4}})
    check_eq(rc, 0, "a clean tree at the update commit is not a crash")
    work = [c for sha, c in fakegit.commits.items()
            if c["message"] != "baseline"]
    check_eq(work, [],
             "no empty commit is recorded (%r)" % (work,))
    log = runner.read_state("stage-log-update", "")
    check("the update commit is skipped" in log,
          "the skip is logged (%r)" % log)
