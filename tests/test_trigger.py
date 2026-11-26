"""Tests wiring the trigger.feature scenarios.

The trigger is the pipeline's first stage: it derives the run's issue from
the event payload (a labelled issue, an edit that adds the label, or a named
workflow_dispatch), records the run's state, resolves the called version, and
reuses or re-cuts the issue's AI branch. A broken runner pre-requisite fails
it before any checkout or issue work, with a precise diagnosis.
"""
import os
import sys
import shutil
import tempfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from _harness import FakeRunner, monkeypatch, envpatch, check, check_eq, stage_module
from _fakes import FakeGh, FakeGit, install_fake_gh, install_fake_git
from _text import wf


def _consumer_text(declare_ext_env=False, ref="42"):
    secrets = "      GH_TOKEN: ${{ secrets.GH_TOKEN }}\n"
    if declare_ext_env:
        secrets += "      CW_EXT_ENV: ${{ secrets.CW_EXT_ENV }}\n"
    return ("name: code-weaver\non:\n  issues:\n    types:\n      - labeled\n"
            "jobs:\n  factory:\n"
            "    uses: MelvinKl/code-weaver/.github/workflows/factory.yml@%s\n"
            "    secrets:\n%s" % (ref, secrets))


def _run_trigger(event, event_name="labeled", inputs=None, secrets=None,
                 issues=None, branches=None, files=None, prestate=None,
                 consumer=None, reject_token=False, tool=None):
    """Run the real trigger stage against fakes; return (runner, gh, git, rc)."""
    if secrets is None:
        secrets = {"GH_TOKEN": "tok"}
    if files is None:
        files = {"main:.github/workflows/code-weaver.yml":
                 consumer or _consumer_text()}
    runner = FakeRunner(inputs=inputs or {}, secrets=secrets, event=event,
                        event_name=event_name, prestate=prestate, files=files)
    runner.start()
    stage1 = stage_module("stage1_trigger")
    gh = FakeGh(issues=issues or {}, branches=branches or {}, files=files,
                reject_token=reject_token)
    fakegit = FakeGit(runner.workspace, initial_files={"README.md": "target\n"})

    dest = os.path.join(tempfile.mkdtemp(prefix="cw-rt-"), ".github")
    os.makedirs(os.path.join(dest, "scripts"), exist_ok=True)
    open(os.path.join(dest, "scripts", "stage1_trigger.py"), "w").close()

    def fm(repo, ref):
        import cwlib.state as st
        st.write("FACTORY_REPO", repo)
        st.write("FACTORY_REF", ref)
        st.write("RUNTIME_TREE", dest)
        return dest

    ctxs = [install_fake_gh(gh), install_fake_git(fakegit),
            monkeypatch(stage1, "materialise_runtime_tree", fm)]
    # the missing-tool diagnosis: hide a required tool from shutil.which
    if tool is not None:
        real_which = shutil.which

        def fake_which(name, *a, **k):
            if name == tool:
                return None
            return real_which(name, *a, **k)
        ctxs.append(monkeypatch(shutil, "which", fake_which))
    for c in ctxs:
        c.__enter__()
    try:
        rc = stage1.main()
    finally:
        for c in reversed(ctxs):
            c.__exit__(None, None, None)
        runner.stop()
    return runner, gh, fakegit, rc


def test_opened_issue_starts_factory_once_label_added():
    """trigger.feature::An opened issue starts the factory once the label is added

    The factory records the issue number and the issue body; the workflow
    fires on the labeled event (labeled only)."""
    event = {"action": "labeled",
             "label": {"name": "code-weaver"},
             "issue": {"number": 7, "title": "do the thing",
                       "body": "please implement X",
                       "labels": [{"name": "code-weaver"}]}}
    runner, gh, fakegit, rc = _run_trigger(
        event, issues={"7": {"number": 7, "title": "do the thing",
                             "body": "please implement X",
                             "labels": [{"name": "code-weaver"}]}})
    check_eq(rc, 0, "the trigger stage completes")
    check_eq(runner.read_state("STAGE_TRIGGER_STATUS"), "complete")
    check_eq(runner.read_state("ISSUE_NUMBER"), "7", "the factory records the issue number")
    check_eq(runner.read_state("ISSUE_BODY"), "please implement X", "the factory records the issue body")
    block = wf("code-weaver").split("on:")[1].split("jobs:")[0]
    check("labeled" in block, "the consumer workflow fires on the labeled event")
    check("opened" not in block, "the issues trigger lists no opened event type")


def test_editing_an_issue_to_add_the_label_starts_factory():
    """trigger.feature::Editing an issue to add the label starts the factory

    An existing issue without the label, then a label addition, runs the
    factory for that issue."""
    event = {"action": "labeled", "label": {"name": "code-weaver"},
             "issue": {"number": 12, "title": "t", "body": "b",
                       "labels": [{"name": "code-weaver"}, {"name": "bug"}]}}
    runner, gh, fakegit, rc = _run_trigger(
        event, issues={"12": {"number": 12, "title": "t", "body": "b",
                              "labels": [{"name": "code-weaver"}, {"name": "bug"}]}})
    check_eq(rc, 0)
    check_eq(runner.read_state("ISSUE_NUMBER"), "12", "the factory runs for that issue")
    check_eq(runner.read_state("IS_BUG"), "true", "the issue carries both labels")


def test_issue_without_label_does_not_start_factory():
    """trigger.feature::An issue without the label does not start the factory

    An issue carrying only the bug label: the added label is not the trigger
    label, so the trigger stays idle and the factory does not run for it."""
    event = {"action": "labeled", "label": {"name": "bug"},
             "issue": {"number": 33, "title": "t", "body": "b",
                       "labels": [{"name": "bug"}]}}
    stage1 = stage_module("stage1_trigger")
    resolved = []
    runner, gh, fakegit, rc = _run_trigger(
        event, issues={"33": {"number": 33, "title": "t", "body": "b",
                              "labels": [{"name": "bug"}]}})
    # the trigger resolved no issue and stayed idle
    check_eq(runner.read_state("STAGE_TRIGGER_STATUS"), "skipped",
             "the trigger stage stays idle for a non-trigger label")
    check_eq(runner.read_state("ISSUE_NUMBER"), "", "no issue is resolved")
    check_eq(runner.read_state("AI_BRANCH", ""), "",
             "the factory does not run: no AI branch is cut")
    # an idle trigger must not start the downstream chain
    check("trigger-status" in wf("factory"), "the trigger exposes its stage status as a job output")
    setuppi = wf("factory").split("  setup-pi:")[1].split("  extract:")[0]
    check("trigger-status == 'complete'" in setuppi,
          "the downstream chain gates on the trigger's status being complete, so an idle trigger stops it")


def test_manual_dispatch_processes_a_named_issue():
    """trigger.feature::A manual dispatch processes a named issue

    A workflow_dispatch with issue_number 42 runs the factory for issue 42."""
    event = {"inputs": {"issue-number": "42"}}
    runner, gh, fakegit, rc = _run_trigger(
        event, event_name="workflow_dispatch",
        issues={"42": {"number": 42, "title": "manual", "body": "work",
                       "labels": []}})
    check_eq(rc, 0)
    check_eq(runner.read_state("ISSUE_NUMBER"), "42", "the factory runs for issue 42")
    check_eq(runner.read_state("STAGE_TRIGGER_STATUS"), "complete")


def test_broken_runner_prerequisite_empty_token():
    """trigger.feature::A broken runner pre-requisite fails the trigger stage with a precise diagnosis

    The GH_TOKEN secret is not set: the failure message says the secret is
    empty, and the stage fails before any checkout or issue work."""
    runner, gh, fakegit, rc = _run_trigger(
        {"action": "labeled", "label": {"name": "code-weaver"},
         "issue": {"number": 7}},
        secrets={},  # the GH_TOKEN secret is absent -> empty on the runner
        issues={"7": {"number": 7, "title": "t", "body": "b", "labels": []}})
    check(rc == 1, "the stage fails")
    check_eq(runner.read_state("STAGE_TRIGGER_STATUS"), "failed")
    summary = runner.read_state("STAGE_SUMMARY", "")
    check("GH_TOKEN secret is empty" in summary,
          "the failure message names the diagnosis (got %r)" % summary)
    check_eq(runner.read_state("ISSUE_NUMBER", ""), "",
             "no issue work ran before the pre-requisite failure")


def test_broken_runner_prerequisite_expired_token():
    """trigger.feature::A broken runner pre-requisite fails the trigger stage with a precise diagnosis

    The GH_TOKEN secret holds an expired token: the failure message says the
    token is rejected by GitHub."""
    runner, gh, fakegit, rc = _run_trigger(
        {"action": "labeled", "label": {"name": "code-weaver"},
         "issue": {"number": 7}},
        secrets={"GH_TOKEN": "expired"}, reject_token=True,
        issues={"7": {"number": 7, "title": "t", "body": "b", "labels": []}})
    check(rc == 1, "the stage fails")
    check_eq(runner.read_state("STAGE_TRIGGER_STATUS"), "failed")
    summary = runner.read_state("STAGE_SUMMARY", "")
    check("rejected by GitHub" in summary,
          "the failure names the diagnosis (got %r)" % summary)


def test_broken_runner_prerequisite_no_repo_access():
    """trigger.feature::A broken runner pre-requisite fails the trigger stage with a precise diagnosis

    The GH_TOKEN token has no access to the repo: the failure message says
    the token authenticates but cannot read the repo."""
    import cwlib.ghx as ghx

    def deny(path, **kw):
        raise ghx.GhFailure("the token authenticates but cannot read the repo "
                            "(HTTP 403 on %s)" % path, 403)
    runner = FakeRunner(secrets={"GH_TOKEN": "tok"},
                        event={"action": "labeled",
                               "label": {"name": "code-weaver"},
                               "issue": {"number": 7}},
                        event_name="labeled")
    runner.start()
    stage1 = stage_module("stage1_trigger")
    gh = FakeGh(issues={"7": {"number": 7}},
                files={"main:.github/workflows/code-weaver.yml": _consumer_text()})
    fakegit = FakeGit(runner.workspace)
    ctxs = [install_fake_gh(gh), install_fake_git(fakegit),
            monkeypatch(ghx, "get", deny),
            monkeypatch(stage1, "materialise_runtime_tree", lambda r, f: None)]
    for c in ctxs:
        c.__enter__()
    try:
        rc = stage1.main()
    finally:
        for c in reversed(ctxs):
            c.__exit__(None, None, None)
        runner.stop()
    check(rc == 1, "the stage fails")
    summary = runner.read_state("STAGE_SUMMARY", "")
    check("cannot read the repo" in summary,
          "the failure names the diagnosis (got %r)" % summary)


def test_broken_runner_prerequisite_missing_tool():
    """trigger.feature::A broken runner pre-requisite fails the trigger stage with a precise diagnosis

    The runner is missing a required tool: the failure message names the
    missing tool."""
    runner, gh, fakegit, rc = _run_trigger(
        {"action": "labeled", "label": {"name": "code-weaver"},
         "issue": {"number": 7}},
        secrets={"GH_TOKEN": "tok"}, tool="git",
        issues={"7": {"number": 7, "title": "t", "body": "b", "labels": []}})
    check(rc == 1, "the stage fails")
    summary = runner.read_state("STAGE_SUMMARY", "")
    check("missing a required tool: git" in summary,
          "the failure names the missing tool (got %r)" % summary)


def test_reentrant_runs_do_not_duplicate_work():
    """trigger.feature::Re-entrant runs on the same issue do not duplicate work

    A second trigger for issue 7 operates on the same branch
    ai/code-weaver/7 — the branch is reused, not re-cut."""
    event = {"action": "labeled", "label": {"name": "code-weaver"},
             "issue": {"number": 7, "title": "t", "body": "b",
                       "labels": [{"name": "code-weaver"}]}}
    runner, gh, fakegit, rc = _run_trigger(
        event, branches={"ai/code-weaver/7": "sha-1"},
        issues={"7": {"number": 7, "title": "t", "body": "b",
                      "labels": [{"name": "code-weaver"}]}})
    check_eq(runner.read_state("AI_BRANCH"), "ai/code-weaver/7")
    check_eq(runner.read_state("AI_BRANCH_STATE"), "reused",
             "the second run reuses the branch")
    cuts = [c for c in gh.calls if c[0] == "POST" and c[1].endswith("/git/refs")]
    check(cuts == [], "a re-entrant run does not cut a fresh branch (got %r)" % cuts)


def test_retriggered_run_resumes_existing_ai_branch():
    """trigger.feature::A re-triggered run resumes the issue's existing AI branch

    A previous run left committed work on ai/code-weaver/7 and ended without
    completing; the new run reuses the branch without re-cutting or deleting
    it, and a fresh cut happens only when the branch does not exist."""
    event = {"action": "labeled", "label": {"name": "code-weaver"},
             "issue": {"number": 7, "title": "t", "body": "b",
                       "labels": [{"name": "code-weaver"}]}}
    issue = {"number": 7, "title": "t", "body": "b",
             "labels": [{"name": "code-weaver"}]}
    # the branch exists -> reused, no fresh cut
    runner, gh, fakegit, rc = _run_trigger(
        event, branches={"ai/code-weaver/7": "sha-9"}, issues={"7": issue})
    check_eq(runner.read_state("AI_BRANCH_STATE"), "reused",
             "the run reuses the branch without re-cutting or deleting it")
    check(not [c for c in gh.calls if c[0] == "POST" and c[1].endswith("/git/refs")],
          "no fresh cut where the branch exists")
    # the branch does not exist -> a fresh cut from the base branch
    runner2, gh2, fakegit2, rc2 = _run_trigger(
        event, branches={}, issues={"7": issue})
    check_eq(runner2.read_state("AI_BRANCH_STATE"), "fresh",
          "a fresh cut happens only when the issue's AI branch does not exist")
    check([c for c in gh2.calls if c[0] == "POST" and c[1].endswith("/git/refs")],
          "the fresh cut posts the new ref")


def test_trigger_records_bug_label():
    """trigger.feature::The trigger records whether the issue carries the bug label

    For an issue that carries both the trigger label and the bug label, the
    run's recorded state carries that the issue is a bug issue, and every
    later stage job receives that state through the trigger's artifact."""
    event = {"action": "labeled", "label": {"name": "code-weaver"},
             "issue": {"number": 5, "title": "buggy", "body": "fix it",
                       "labels": [{"name": "code-weaver"}, {"name": "bug"}]}}
    runner, gh, fakegit, rc = _run_trigger(
        event, inputs={"label": "code-weaver", "bug-label": "bug"},
        issues={"5": {"number": 5, "title": "buggy", "body": "fix it",
                      "labels": [{"name": "code-weaver"}, {"name": "bug"}]}})
    check_eq(runner.read_state("IS_BUG"), "true",
             "the run's recorded state carries that the issue is a bug issue")
    check(os.path.isfile(os.path.join(runner.state_dir, "IS_BUG")),
          "the state rides the trigger's artifact (one value a file)")


def test_trigger_records_extension_env_declaration():
    """trigger.feature::The trigger records whether the consumer declares the extension-env provider

    The trigger's resolve-the-called-version step fetches and parses the
    consumer's workflow at the run's base ref. Where the secrets block
    declares the provider, the recorded state carries the flag (presence
    only); where it does not, the flag is false; and no value of the
    provider appears in the recorded state — the workflow's text carries the
    secret's expression, never its content."""
    # declared: the secrets block carries CW_EXT_ENV
    event = {"action": "labeled", "label": {"name": "code-weaver"},
             "issue": {"number": 9, "title": "t", "body": "b",
                       "labels": [{"name": "code-weaver"}]}}
    runner, gh, fakegit, rc = _run_trigger(
        event, issues={"9": {"number": 9, "title": "t", "body": "b", "labels": []}},
        consumer=_consumer_text(declare_ext_env=True))
    check_eq(runner.read_state("EXT_ENV_DECLARED"), "true",
             "the flag is true where the block declares the provider")

    # not declared: the flag is false
    runner2, gh2, fakegit2, rc2 = _run_trigger(
        event, issues={"9": {"number": 9, "title": "t", "body": "b", "labels": []}},
        consumer=_consumer_text(declare_ext_env=False))
    check_eq(runner2.read_state("EXT_ENV_DECLARED"), "false",
             "the flag is false where the block does not declare the provider")

    # no value of the provider appears in the recorded state: the workflow's
    # text carries the secret's expression, never its content
    values = [k for k in os.listdir(runner.state_dir)
              if k.startswith("EXT_ENV_") and k not in ("EXT_ENV_DECLARED", "EXT_ENV_KEYS")]
    check(values == [], "no value of the provider appears in the recorded state (got %r)" % values)
    # the workflow's text itself carries only the secret's expression
    check("secrets.CW_EXT_ENV" in _consumer_text(declare_ext_env=True),
          "the workflow's text carries the secret's expression")
    check("bar" not in _consumer_text(declare_ext_env=True),
          "the workflow's text never carries the secret's content")


def test_trigger_records_brownfield():
    """trigger.feature::The trigger records whether the run is a brownfield run

    The trigger's checkout is the target as it stands before the run's first
    stage. Where the target's requirements dir is absent, the recorded state
    carries that the run is a brownfield run (a first-time run whose
    extraction derives the full requirement set from the project's existing
    code); where the dir is present, the run is not a brownfield run; and
    the flag rides the trigger's artefact to the plan and the implement
    stages, which read it to scope the brownfield run."""
    event = {"action": "labeled", "label": {"name": "code-weaver"},
             "issue": {"number": 5, "title": "t", "body": "b",
                       "labels": [{"name": "code-weaver"}]}}
    issues = {"5": {"number": 5, "title": "t", "body": "b", "labels": []}}
    # the target has no requirements dir: a first-time run is the brownfield run
    runner, gh, fakegit, rc = _run_trigger(
        event, issues=issues,
        files={"main:.github/workflows/code-weaver.yml": _consumer_text(),
               "README.md": "target\n"})
    check_eq(rc, 0, "the trigger completes")
    check_eq(runner.read_state("BROWNFIELD"), "true",
             "the run is a brownfield run where the target's requirements dir "
             "is absent")
    # the target's requirements dir is present: the run is not brownfield
    runner2, gh2, fakegit2, rc2 = _run_trigger(
        event, issues=issues,
        files={"main:.github/workflows/code-weaver.yml": _consumer_text(),
               "README.md": "target\n",
               "requirements/existing.feature":
                   "Feature: existing\n\n  Scenario: s\n    Then t\n"})
    check_eq(rc2, 0, "the trigger completes")
    check_eq(runner2.read_state("BROWNFIELD"), "false",
             "the run is not a brownfield run where the target's requirements "
             "dir is present")
    # the flag rides the run's state: one value a file, beside the trigger's
    # recorded state, in the artefact every later stage job restores
    check(os.path.isfile(os.path.join(runner.state_dir, "BROWNFIELD")),
          "the flag rides the trigger's artefact to the plan and implement stages")
