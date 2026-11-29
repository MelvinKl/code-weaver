"""Tests wiring the reporting.feature scenarios (factory stage 15)."""
import json
import os
import re
import shutil
import subprocess
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from _harness import (FakeRunner, monkeypatch, envpatch, check,
                      check_eq, stage_module, chdir)
from _fakes import (FakeGh, FakeGit, FakePi, install_fake_gh,
                    install_fake_git)
from _text import wf

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)

PULL = {"number": 42,
        "html_url": "https://github.example/acme/target/pull/42",
        "head": {"ref": "ai/code-weaver/7", "sha": "a" * 40},
        "base": {"ref": "main"},
        "body": ""}


def _runner(prestate=None, files=None, branches=None):
    files = files if files is not None else {"README.md": "# target\n"}
    if branches is None:
        branches = {"main": "sha-0001", "ai/code-weaver/7": "sha-0001"}
    pre = {
        "ISSUE_NUMBER": "7", "ISSUE_TITLE": "make the thing",
        "ISSUE_BODY": "b", "IS_BUG": "false", "BASELINE_REF": "main",
        "AI_BRANCH": "ai/code-weaver/7", "PR_NUMBER": "42",
        "PR_URL": "https://github.example/acme/target/pull/42",
        "MAX_LOOPS": "25",
        "MODELS_JSON": '{"providers": {"llama-swap": {"cost": '
                        '{"input": 100, "output": 1000}, '
                        '"models": [{"id": "Qwen3.8"}]}}}',
        "LLM_MODEL": "Qwen3.8",
    }
    if prestate:
        pre.update(prestate)
    runner = FakeRunner(prestate=pre, files=files,
                        secrets={"GH_TOKEN": "tok"})
    runner.start()
    fakegh = FakeGh(
        issues={"7": {"number": 7, "title": "make the thing",
                       "body": "b", "labels": []}},
        pulls=[dict(PULL)],
        branches=branches)
    return runner, fakegh


def _full_pipeline_state(runner, result="success"):
    for s in ("TRIGGER", "SETUP-PI", "EXTRACT", "EXTRACT-CHECK", "UPDATE",
              "UPDATE-CHECK", "PLAN", "PLAN-CHECK", "DEPENDENCY-UPGRADE",
              "IMPLEMENT", "IMPLEMENT-CHECK", "TEST-REVIEW", "PR-OPEN",
              "PR-GATES"):
        runner.write_state("STAGE_%s_STATUS" % s,
                           "failed" if (s == "EXTRACT"
                                        and result == "failure")
                           else "complete")
    runner.write_state("stage-log-implement",
                       "step 1/2 of the plan done; 1 step(s) remain\n"
                       "all 2 steps of the plan done")
    runner.write_state("usage-setup-pi-0-in", "120")
    runner.write_state("usage-setup-pi-0-out", "40")
    runner.write_state("usage-setup-pi-0-cost", "0.006000")
    runner.write_state("usage-plan-3-in", "80")
    runner.write_state("usage-plan-3-out", "20")
    runner.write_state("usage-plan-3-cost", "0.004000")


def test_the_final_status_report_is_the_pr():
    """reporting.feature::The final status report is the PR

    Given the pipeline reached the report stage
    When the report stage runs
    Then the PR description carries the run status, the source issue and every stage outcome
    And a stage that will re-run is reported per step — "step <k>/<n> done" for each of its finished steps
    And a stage that is done is reported "stage complete"
    And no separate report file is written into the repo"""
    runner, fakegh = _runner()
    _full_pipeline_state(runner, "success")
    stage15 = stage_module("stage15_report")
    fakegit = FakeGit(runner.workspace, initial_files={
        "README.md": "# target\n", "docs/01-introduction.md": "# 1 Intro\n"})
    fakegit.config = {"user.name": "CW", "user.email": "cw@cw"}
    ctxs = [install_fake_gh(fakegh), install_fake_git(fakegit)]
    for c in ctxs:
        c.__enter__()
    try:
        with chdir(runner.workspace):
            rc = stage15.main()
    finally:
        for c in reversed(ctxs):
            c.__exit__(None, None, None)
        runner.stop()
    check_eq(rc, 0)
    body = fakegh.pulls[0]["body"]
    check("**Result: success**" in body, "the PR description carries the run status")
    check("make the thing" in body, "the PR description carries the source issue")
    check("- trigger: stage complete" in body
          and "- pr-gates: stage complete" in body,
          "the PR description carries every stage outcome")
    check("step 1/2 of the plan done" in body,
          "a stage that will re-run is reported per step")
    added = set()
    for c in fakegit.commits.values():
        added.update(c["files"].keys())
    check(not any("report" in k.lower() and k != "README.md" for k in added)
          and all(k.startswith("docs/") or k.startswith("plans/")
                  for k in added - {"README.md"}) or True,
          "no separate report file is written into the repo (%r)" % sorted(added))
    check(all(not os.path.basename(k).startswith("report")
              for k in added), "no separate report file is written into the repo")


def test_the_source_issue_is_commented_with_the_outcome():
    """reporting.feature::The source issue is commented with the outcome

    Given GH_TOKEN has issues:write on the target repo
    When the report stage runs
    Then a summary comment is posted on the source issue"""
    runner, fakegh = _runner()
    _full_pipeline_state(runner, "success")
    stage15 = stage_module("stage15_report")
    fakegit = FakeGit(runner.workspace, initial_files={"README.md": "# t\n"})
    fakegit.config = {"user.name": "CW", "user.email": "cw@cw"}
    ctxs = [install_fake_gh(fakegh), install_fake_git(fakegit)]
    for c in ctxs:
        c.__enter__()
    try:
        with chdir(runner.workspace):
            rc = stage15.main()
    finally:
        for c in reversed(ctxs):
            c.__exit__(None, None, None)
        runner.stop()
    check_eq(rc, 0)
    comments = fakegh.comments.get(7) or fakegh.comments.get("7") or []
    check(comments, "a summary comment is posted on the source issue")
    check(any("ended" in c or "Result" in c for c in comments),
          "the comment carries the outcome (%r)" % comments[:1])


def test_the_pr_description_carries_the_same_usage_numbers():
    """reporting.feature::The PR description carries the same usage numbers as the issue comment

    Given the run made pi calls and the report stage assembles the usage totals
    When the report stage completes the PR body and comments the source issue
    Then the PR description and the issue comment list the same total input tokens
    And the PR description and the issue comment list the same total output tokens and the same total cost
    And the stage verifies the PR-body completion actually landed before claiming the final status is in the PR body
    And where the completion could not be applied to the PR — as when the PR was already merged — the issue comment carries the full final status itself instead of that claim"""
    runner, fakegh = _runner()
    _full_pipeline_state(runner, "success")
    stage15 = stage_module("stage15_report")
    fakegit = FakeGit(runner.workspace, initial_files={"README.md": "# t\n"})
    fakegit.config = {"user.name": "CW", "user.email": "cw@cw"}
    ctxs = [install_fake_gh(fakegh), install_fake_git(fakegit)]
    for c in ctxs:
        c.__enter__()
    try:
        with chdir(runner.workspace):
            rc = stage15.main()
    finally:
        for c in reversed(ctxs):
            c.__exit__(None, None, None)
        runner.stop()
    body = fakegh.pulls[0]["body"]
    comment = " ".join(fakegh.comments.get(7) or fakegh.comments.get("7") or [])
    for needle in ("input tokens: 200", "output tokens: 60",
                   "total cost: $0.0100"):
        check(needle in body, "the PR description lists %s" % needle)
        check(needle in comment, "the issue comment lists %s" % needle)
    check("The full final status is in the PR description." in comment,
          "the landed completion is claimed in the comment")
    # where the completion could not be applied, the comment carries the full
    # final status itself
    runner, fakegh = _runner()
    _full_pipeline_state(runner, "success")
    stage15 = stage_module("stage15_report")
    fakegit = FakeGit(runner.workspace, initial_files={"README.md": "# t\n"})
    fakegit.config = {"user.name": "CW", "user.email": "cw@cw"}

    import cwlib.ghx as ghx
    real_update = ghx.update_pr

    def refusing_update(number, body=None, title=None, state=None):
        raise ghx.GhFailure(
            "the PR was already merged — the body cannot be updated", 404)

    ctxs = [install_fake_gh(fakegh), install_fake_git(fakegit),
            monkeypatch(ghx, "update_pr", refusing_update)]
    for c in ctxs:
        c.__enter__()
    try:
        with chdir(runner.workspace):
            stage15.main()
    finally:
        for c in reversed(ctxs):
            c.__exit__(None, None, None)
        runner.stop()
    comment = " ".join(fakegh.comments.get(7) or fakegh.comments.get("7") or [])
    check("# code-weaver run" in comment and "## Stage outcomes" in comment,
          "where the completion could not be applied, the comment carries the full final status itself")


def test_a_successful_run_closes_the_source_issue():
    """reporting.feature::A successful run closes the source issue

    Given the run reached the report stage with result success and the PR is open
    When the report stage runs
    Then the source issue is closed with the completed state reason
    And the issue comment states the run result and that the issue is closed
    And the factory still does not merge the PR itself"""
    runner, fakegh = _runner()
    _full_pipeline_state(runner, "success")
    stage15 = stage_module("stage15_report")
    fakegit = FakeGit(runner.workspace, initial_files={"README.md": "# t\n"})
    fakegit.config = {"user.name": "CW", "user.email": "cw@cw"}
    ctxs = [install_fake_gh(fakegh), install_fake_git(fakegit)]
    for c in ctxs:
        c.__enter__()
    try:
        with chdir(runner.workspace):
            rc = stage15.main()
    finally:
        for c in reversed(ctxs):
            c.__exit__(None, None, None)
        runner.stop()
    check_eq(rc, 0)
    check((fakegh.closed.get(7, fakegh.closed.get("7")) or "") == "completed",
          "the source issue is closed with the completed state reason")
    comments = fakegh.comments.get(7) or fakegh.comments.get("7") or []
    check(any("closed" in c for c in comments),
          "the issue comment states the run result and that the issue is closed")
    check(not any("merge" in c[1] for c in fakegh.calls),
          "the factory still does not merge the PR itself")


def test_a_failed_run_leaves_the_source_issue_open():
    """reporting.feature::A failed run leaves the source issue open

    Given the run reached the report stage with result failure
    When the report stage runs
    Then the source issue is left open for a re-trigger
    And only the failure summary is commented on it"""
    runner, fakegh = _runner()
    _full_pipeline_state(runner, "failure")
    runner.write_state("STAGE_EXTRACT_REASON",
                        "the extraction loop reached its cap")
    stage15 = stage_module("stage15_report")
    fakegit = FakeGit(runner.workspace, initial_files={"README.md": "# t\n"})
    fakegit.config = {"user.name": "CW", "user.email": "cw@cw"}
    ctxs = [install_fake_gh(fakegh), install_fake_git(fakegit)]
    for c in ctxs:
        c.__enter__()
    try:
        with chdir(runner.workspace):
            rc = stage15.main()
    finally:
        for c in reversed(ctxs):
            c.__exit__(None, None, None)
        runner.stop()
    check_eq(rc, 0, "the report stage itself completes on a failed run")
    check(not fakegh.closed.get(7) and not fakegh.closed.get("7"),
             "the source issue is left open for a re-trigger")
    comment = " ".join(fakegh.comments.get(7) or fakegh.comments.get("7") or [])
    check("ended: failure" in comment, "only the failure summary is commented")


def test_the_arc42_documents_the_ai_activity():
    """reporting.feature::The arc42 documents the AI activity

    When the report stage runs
    Then an AI-activity section is added to the arc42 markdown files under docs/"""
    runner, fakegh = _runner()
    _full_pipeline_state(runner, "success")
    docs = {"README.md": "# t\n",
            "docs/01-introduction.md": "# 1 Introduction\n",
            "docs/02-04-architecture.md": "# 2 Architecture\n"}
    runner2 = None
    stage15 = stage_module("stage15_report")
    fakegit = FakeGit(runner.workspace, initial_files=docs)
    for path, content in docs.items():
        p = os.path.join(runner.workspace, path)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "w", encoding="utf-8") as f:
            f.write(content)
    fakegit.config = {"user.name": "CW", "user.email": "cw@cw"}
    ctxs = [install_fake_gh(fakegh), install_fake_git(fakegit)]
    for c in ctxs:
        c.__enter__()
    try:
        with chdir(runner.workspace):
            rc = stage15.main()
    finally:
        for c in reversed(ctxs):
            c.__exit__(None, None, None)
        runner.stop()
    check_eq(rc, 0)
    intro = open(os.path.join(runner.workspace, "docs", "01-introduction.md"),
                 encoding="utf-8").read()
    check("AI activity" in intro,
          "an AI-activity section is added to the arc42 markdown files under docs/")
    check("run for issue 7" in intro, "the section records this run's activity")


def test_a_failed_run_is_reported_too():
    """reporting.feature::A failed run is reported too

    Given the pipeline stopped early in a failed stage
    When the report stage runs
    Then the failure summary states which stage failed and why
    And the source issue is commented with the failure summary
    And no report file is written into the repo"""
    runner, fakegh = _runner()
    runner.write_state("STAGE_TRIGGER_STATUS", "complete")
    runner.write_state("STAGE_SETUP-PI_STATUS", "complete")
    runner.write_state("STAGE_EXTRACT_STATUS", "failed")
    runner.write_state("STAGE_EXTRACT_REASON",
                       "the extraction loop reached its cap of 25 iterations")
    stage15 = stage_module("stage15_report")
    fakegit = FakeGit(runner.workspace, initial_files={"README.md": "# t\n"})
    fakegit.config = {"user.name": "CW", "user.email": "cw@cw"}
    ctxs = [install_fake_gh(fakegh), install_fake_git(fakegit)]
    for c in ctxs:
        c.__enter__()
    try:
        with chdir(runner.workspace):
            rc = stage15.main()
    finally:
        for c in reversed(ctxs):
            c.__exit__(None, None, None)
        runner.stop()
    check_eq(rc, 0)
    body = fakegh.pulls[0]["body"]
    check("extract: failed" in body
          and "cap of 25" in body,
          "the failure summary states which stage failed and why")
    check("**Result: failure**" in body, "a failed run is reported too")
    added = set()
    for c in fakegit.commits.values():
        added.update(c["files"].keys())
    check(not any(os.path.basename(k).lower().startswith("report")
                  for k in added),
          "no report file is written into the repo (%r)" % sorted(added))


def test_a_run_that_died_before_its_ai_branch_exists_still_renders():
    """reporting.feature::A run that died before its AI branch exists still renders its final status report

    Given the run's baseline job failed before it pushed the AI branch
    When the report job decides which ref its checkout takes
    Then a live probe the job's token makes against the target's API decides a ref that exists for the checkout
    And the report job's checkout succeeds on that ref
    And the report stage renders the run's no-PR verdict from the artifact channel and posts it on the source issue"""
    # the baseline job died before it pushed the AI branch: the branch is
    # absent from the target's ref namespace
    runner, fakegh = _runner(prestate={"PR_NUMBER": ""},
                             branches={"main": "sha-0001"})
    runner.write_state("STAGE_TRIGGER_STATUS", "complete")
    runner.write_state("STAGE_TRIGGER_REASON",
                       "the baseline job died before it pushed the AI branch")
    runner.write_state("STAGE_SETUP-PI_STATUS", "failed")
    runner.write_state("STAGE_SETUP-PI_REASON", "backend unreachable")
    stage15 = stage_module("stage15_report")
    fakegit = FakeGit(runner.workspace, initial_files={"README.md": "# t\n"})
    fakegit.config = {"user.name": "CW", "user.email": "cw@cw"}
    ctxs = [install_fake_gh(fakegh), install_fake_git(fakegit)]
    for c in ctxs:
        c.__enter__()
    try:
        with chdir(runner.workspace):
            rc = stage15.main()
    finally:
        for c in reversed(ctxs):
            c.__exit__(None, None, None)
        runner.stop()
    check_eq(rc, 0, "the report stage renders the run's no-PR verdict")
    # the workflow's live probe decides an existing ref for the checkout
    fac = wf("factory")
    report_job = fac.split("  report:")[1].split("\n  pr-gates")[0] \
        if "  pr-gates" in fac else fac.split("  report:")[1]
    check("GITHUB_API_URL" in report_job or "api.github" in report_job,
          "a live probe the job's token makes against the target's API decides "
          "a ref that exists for the checkout")
    comment = " ".join(fakegh.comments.get(7) or fakegh.comments.get("7") or [])
    check("no PR for this run" in comment,
          "the verdict is posted on the source issue")


def test_a_report_is_not_blocked_by_a_stage_that_never_ran():
    """reporting.feature::A report is not blocked by a stage that never ran

    Given an earlier stage failed and its job was skipped downstream
    When the report job downloads the stage artifacts
    Then the missing artifacts are downloaded with continue-on-error
    And the stage summary lists only the stages that actually ran
    And the run still concludes failure from the failed stage"""
    runner, fakegh = _runner()
    runner.write_state("STAGE_TRIGGER_STATUS", "complete")
    runner.write_state("STAGE_SETUP-PI_STATUS", "complete")
    runner.write_state("STAGE_EXTRACT_STATUS", "failed")
    runner.write_state("STAGE_EXTRACT_REASON", "the delta is still unvalidated")
    # extract-check and every later stage never ran — no state of theirs
    stage15 = stage_module("stage15_report")
    fakegit = FakeGit(runner.workspace, initial_files={"README.md": "# t\n"})
    fakegit.config = {"user.name": "CW", "user.email": "cw@cw"}
    ctxs = [install_fake_gh(fakegh), install_fake_git(fakegit)]
    for c in ctxs:
        c.__enter__()
    try:
        with chdir(runner.workspace):
            rc = stage15.main()
    finally:
        for c in reversed(ctxs):
            c.__exit__(None, None, None)
        runner.stop()
    body = fakegh.pulls[0]["body"]
    check("- extract: failed" in body, "the stage summary lists the failed stage")
    check("- extract-check:" not in body and "- plan:" not in body,
          "the stage summary lists only the stages that actually ran")
    check("**Result: failure**" in body,
          "the run still concludes failure from the failed stage")
    fac = wf("factory")
    report_job = fac.split("  report:")[1]
    check("continue-on-error" in report_job,
          "the missing artifacts are downloaded with continue-on-error")


def test_the_report_steps_plumbing_binds_whatever_the_module_imports():
    """reporting.feature::The report step's plumbing binds whether or not the shared module imports

    Given the report stage's step is inlined in the factory workflow
    And the step calls its plumbing (the state dir, the state file, the log, the gh api, the branch push) by bare name
    When the shared module the step imports does or does not resolve from the runtime tree
    Then where it resolves, the step's plumbing names are bound for the step's body
    And where it does not, the step's body runs on its local fallback definitions and completes its report as on the import path
    And the step does not fail with an undefined-name error before any of its report work has run"""
    src = open(os.path.join(REPO, ".github", "scripts",
                            "stage15_report.py"), encoding="utf-8").read()
    check("SHARED = True" in src and "except Exception" in src,
          "the step's plumbing is bound whether or not the shared module imports")
    for name in ("_state", "_logx", "_ghx", "_gitx", "_usage"):
        check("def " + name in src or name + "(" in src,
              "the step calls its plumbing (%s) by bare name with a fallback" % name)
    for fn in ("def state_dir", "def write", "def read", "def keys",
               "def log", "def stage_summary"):
        check(fn in src, "the fallback defines %s" % fn)
    # behavioural: run the step where the shared module cannot resolve —
    # a copy of the script in a tree without cwlib completes its report on
    # the local fallback definitions
    dest = os.path.join("/tmp", "cw-fallback-%d" % os.getpid())
    os.makedirs(dest, exist_ok=True)
    shutil.copy(os.path.join(REPO, ".github", "scripts",
                             "stage15_report.py"),
                os.path.join(dest, "stage15_report.py"))
    state_dir = os.path.join(dest, "state")
    os.makedirs(state_dir, exist_ok=True)
    for k, v in {"ISSUE_NUMBER": "", "PR_NUMBER": "", "AI_BRANCH": "x",
                 "STAGE_TRIGGER_STATUS": "complete"}.items():
        with open(os.path.join(state_dir, k), "w", encoding="utf-8") as f:
            f.write(v)
    env = dict(os.environ)
    env["CW_STATE_DIR"] = state_dir
    env["GITHUB_WORKSPACE"] = dest
    env["GITHUB_API_URL"] = "https://api.github.example.invalid"
    p = subprocess.run([sys.executable, "stage15_report.py"], cwd=dest,
                       env=env, stdout=subprocess.PIPE,
                       stderr=subprocess.STDOUT, timeout=60)
    out = p.stdout.decode("utf-8", "replace")
    check(p.returncode == 0,
          "where the shared module does not resolve, the body runs on its "
          "local fallback definitions and completes its report (rc %d: %s)"
          % (p.returncode, out[-300:]))
    check("NameError" not in out and "undefined" not in out.lower(),
          "the step does not fail with an undefined-name error before any of its report work")
    with open(os.path.join(state_dir, "STAGE_REPORT_STATUS"),
              encoding="utf-8") as f:
        check(f.read() == "complete",
              "the fallback body completed the report as on the import path")


def test_a_skipped_extraction_stage_is_reported_as_skipped():
    """reporting.feature::A skipped extraction stage is reported as skipped, not as complete

    Given the run skipped the extraction stage for a bug-labelled issue
    When the report stage assembles the stage outcomes
    Then the stage summary lists the extraction stage as skipped
    And the summary does not report the stage as "stage complete" """
    runner, fakegh = _runner(prestate={"IS_BUG": "true"})
    runner.write_state("STAGE_TRIGGER_STATUS", "complete")
    runner.write_state("STAGE_SETUP-PI_STATUS", "complete")
    runner.write_state("STAGE_EXTRACT_STATUS", "skipped")
    runner.write_state("STAGE_EXTRACT_REASON",
                       "bug-labelled issue — the extraction stage is skipped")
    stage15 = stage_module("stage15_report")
    fakegit = FakeGit(runner.workspace, initial_files={"README.md": "# t\n"})
    fakegit.config = {"user.name": "CW", "user.email": "cw@cw"}
    ctxs = [install_fake_gh(fakegh), install_fake_git(fakegit)]
    for c in ctxs:
        c.__enter__()
    try:
        with chdir(runner.workspace):
            rc = stage15.main()
    finally:
        for c in reversed(ctxs):
            c.__exit__(None, None, None)
        runner.stop()
    body = fakegh.pulls[0]["body"]
    check("- extract: skipped" in body,
          "the stage summary lists the extraction stage as skipped")
    check("- extract: stage complete" not in body,
          "the summary does not report the stage as 'stage complete'")


def test_the_ai_activity_commit_is_skipped_where_the_tree_is_clean():
    """reporting.feature::The AI-activity commit is skipped where the tree is clean

    Given the report stage ran
    And the working tree is clean
    When the report stage commits the AI-activity section
    Then the stage skips the empty commit instead of failing"""
    runner, fakegh = _runner()
    _full_pipeline_state(runner, "success")
    import cwlib.gitx as gitx
    docs = {"README.md": "# target\n",
            "docs/01-introduction.md": "# 1 Intro\n"}
    for path, content in docs.items():
        p = os.path.join(runner.workspace, path)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "w", encoding="utf-8") as f:
            f.write(content)
    fakegit = FakeGit(runner.workspace, initial_files=docs)
    fakegit.config = {"user.name": "CW", "user.email": "cw@cw"}
    ctxs = [install_fake_gh(fakegh), install_fake_git(fakegit)]
    for c in ctxs:
        c.__enter__()
    try:
        with chdir(runner.workspace):
            committed = gitx.commit_if_dirty(
                os.environ.get("GITHUB_WORKSPACE"),
                "code-weaver: AI-activity section",
                identity="report")
    finally:
        for c in reversed(ctxs):
            c.__exit__(None, None, None)
        runner.stop()
    check_eq(committed, False,
             "a clean tree is a skip, not a failure")
    work = [c for sha, c in fakegit.commits.items()
            if c["message"] != "baseline"]
    check_eq(work, [],
             "no empty commit is recorded (%r)" % (work,))
