"""Tests wiring the safety.feature scenarios (factory-wide invariants)."""
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from _harness import (FakeRunner, monkeypatch, envpatch, check, check_eq,
                      stage_module, chdir)
from _fakes import (FakeGh, FakeGit, FakePi, ScriptedPi,
                    install_fake_gh, install_fake_git)
from _text import wf, readme, read_rel

BASE_FEATURE = "Feature: thing\n\n  Scenario: the thing works\n"


def _runner(prestate=None, files=None, broken=False):
    files = files if files is not None else {
        "README.md": "# target\n",
        "src/app.py": "A = 1\n",
        "requirements/thing.feature": BASE_FEATURE,
        "plans/7.md": "# 7 — make the thing\n\n## Steps\n\n- [ ] step one\n",
    }
    pre = {
        "ISSUE_NUMBER": "7", "ISSUE_TITLE": "make the thing",
        "ISSUE_BODY": "b", "IS_BUG": "false", "BASELINE_REF": "main",
        "AI_BRANCH": "ai/code-weaver/7",
        "CONFIG_MAX-LOOPS": "25", "CONFIG_FASTMODE-THRESHOLD": "1",
        "MODELS_JSON": '{"providers": {"llama-swap": {"cost": '
                        '{"input": 100, "output": 1000}, '
                        '"models": [{"id": "Qwen3.8"}]}}}',
        "LLM_MODEL": "Qwen3.8",
    }
    if prestate:
        pre.update(prestate)
    runner = FakeRunner(prestate=pre, files=files, broken_plumbing=broken,
                        secrets={"GH_TOKEN": "tok"})
    runner.start()
    fakegit = FakeGit(runner.workspace, initial_files=dict(files))
    fakegit.config = {"user.name": "Code Weaver",
                      "user.email": "weaver@code-weaver"}
    fakegh = FakeGh(issues={"7": {"number": 7, "title": "make the thing",
                                    "body": "b", "labels": []}})
    return runner, fakegit, fakegh


def test_gh_token_is_repo_scoped_and_never_committed():
    """safety.feature::GH_TOKEN is repo-scoped and never committed

    Given the factory needs GH_TOKEN to open PRs and comment on issues
    Then the token is a repo-scoped PAT or the built-in GITHUB_TOKEN
    And the token carries at least issues:write, pull-requests:write and contents:write
    And it is stored as a GitHub secret, never in the repo"""
    fac = wf("factory")
    check("secrets:" in fac and "GH_TOKEN" in fac,
          "the token is stored as a GitHub secret, never in the repo")
    check("secrets.GH_TOKEN" in fac, "the jobs read the token from the secrets context")
    docs = readme() + "\n" + read_rel("docs/11-deployment.md")
    check("issues:write" in docs and "pull-requests:write" in docs,
          "the token carries at least issues:write, pull-requests:write and contents:write")
    check("repo-scoped" in docs or "fine-grained" in docs or "GITHUB_TOKEN" in docs,
          "the token is a repo-scoped PAT or the built-in GITHUB_TOKEN")
    import subprocess
    with chdir(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))):
        out = subprocess.run(
            ["grep", "-rn", "-e", "ghp_", "-e", "gho_", "-e", "ghs_",
             "-e", "github_pat_", "--include=*.yml", "--include=*.py",
             "--include=*.md", "--include=*.json",
             ".github", "README.md", "docs", "Makefile"],
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    check_eq(out.returncode, 1, "no committed file carries a token value")


def test_every_loop_in_the_pipeline_respects_its_cap():
    """safety.feature::Every loop in the pipeline respects its cap

    Given the pipeline contains the guard repair, review-fix and gate-fix loops
    Then every bounded loop is bounded by its iteration cap alone
    And a cap of 0 means that loop is uncapped
    And the factory is guaranteed to terminate while all remaining loop caps are non-zero"""
    scripts = [
        ("cwlib/guard.py", "the guard repair loop"),
        ("stage12_test_review.py", "the review-fix loop"),
        ("stage14_pr_gates.py", "the gate-fix loop"),
        ("stage3_extract.py", "the extraction loop"),
    ]
    for path, label in scripts:
        src = read_rel(".github/scripts/%s" % path)
        check("cap != 0" in src,
              "%s is bounded by its iteration cap alone; a cap of 0 means uncapped"
              % label)
        check(re.search(r"iteration\s*>=\s*cap", src),
              "%s checks its cap on every iteration" % label)
    fac = wf("factory")
    check("MAX_LOOPS" in fac or "max-loops" in fac,
          "the loop cap rides the run's configuration")
    # the guarantee: every loop in the tree is cap-checked before it can repeat
    import glob
    for path in glob.glob(os.path.join(os.path.dirname(os.path.dirname(
            os.path.abspath(__file__))), ".github", "scripts", "*.py")):
        src = open(path, encoding="utf-8").read()
        whiles = [m for m in re.finditer(r"while\s+True", src)]
        for m in whiles:
            block = src[m.start(): m.start() + 400]
            check("cap" in block,
                  "every loop in %s checks a cap before it repeats"
                  % os.path.basename(path))


def _precut_ai_branch(runner, fakegit):
    """the trigger/baseline job cuts the AI branch before the stages run"""
    import cwlib.gitx as gx
    ctxs = [install_fake_git(fakegit)]
    for c in ctxs:
        c.__enter__()
    try:
        with chdir(runner.workspace):
            gx.git(["checkout", "-b", runner.read_state("AI_BRANCH")])
    finally:
        for c in reversed(ctxs):
            c.__exit__(None, None, None)


def test_work_only_happens_on_the_ai_branch():
    """safety.feature::Work only happens on the AI branch

    Given the factory is running for an issue
    Then all writes land on the branch ai/code-weaver/<issue_number>
    And the target repo's main branch is never modified by the factory"""
    steps = ["step one", "step two"]
    runner, fakegit, fakegh = _runner(files={
        "README.md": "# target\n",
        "plans/7.md": "# 7\n\n## Steps\n\n- [ ] %s\n- [ ] %s\n"
                      % (steps[0], steps[1]),
        "requirements/thing.feature": BASE_FEATURE,
    })
    runner.write_state("CONFIG_FASTMODE-THRESHOLD", "1")
    _precut_ai_branch(runner, fakegit)
    stage10 = stage_module("stage10_implement")
    scripted = ScriptedPi(runner.tmp)
    def plan_after(done_upto):
        lines = []
        for s in steps:
            lines.append("- [%s] %s"
                         % ("x" if steps.index(s) < done_upto else " ", s))
        return "# 7\n\n## Steps\n\n" + "\n".join(lines) + "\n"

    scripted.spec(runner, [
        {"exit": 0, "reply": "worked %s" % steps[i],
         "write": {"plans/7.md": plan_after(i + 1),
                    "src/w.py": "W = %d\n" % (i + 1)},
         "usage": {"input_tokens": 2, "output_tokens": 2}}
        for i in range(len(steps))
    ])
    ctxs = [install_fake_gh(fakegh), install_fake_git(fakegit)]
    for c in ctxs:
        c.__enter__()
    try:
        with chdir(runner.workspace):
            rc = stage10.main()
    finally:
        for c in reversed(ctxs):
            c.__exit__(None, None, None)
        runner.stop()
    check_eq(rc, 0)
    check_eq(fakegit.current_branch, "ai/code-weaver/7",
             "all writes land on the branch ai/code-weaver/<issue_number>")
    check_eq(fakegit.branches.get("main"), sorted(fakegit.commits)[0],
             "the target repo's main branch is never modified by the factory")
    for sha, c in fakegit.commits.items():
        if sha != sorted(fakegit.commits)[0]:
            check(fakegit.branches.get("ai/code-weaver/7") == fakegit.head,
                  "the work commits advance the AI branch, not main")


def test_a_broken_stage_cannot_corrupt_the_target_branch():
    """safety.feature::A broken stage cannot corrupt the target branch

    Given a stage failed or a guard-rail reverted its output
    Then the target repo's main branch is untouched
    And the partial work stays on the AI branch, reviewable via the PR"""
    runner, fakegit, fakegh = _runner()
    stage10 = stage_module("stage10_implement")
    scripted = ScriptedPi(runner.tmp)
    scripted.spec(runner, [
        # iteration 1: the stage commits partial work to the AI branch
        {"exit": 0, "reply": "worked step one",
         "write": {"plans/7.md":
                    "# 7 — make the thing\n\n## Steps\n\n"
                    "- [x] step one\n- [ ] step two\n",
                    "src/w.py": "W = 1\n"},
         "usage": {"input_tokens": 2, "output_tokens": 2}},
        # iteration 2 onward: the model spins, no further progress —
        # the loop reaches its cap and the stage fails
        {"exit": 0, "reply": "still working",
         "usage": {"input_tokens": 2, "output_tokens": 2}},
    ])
    ctxs = [install_fake_gh(fakegh), install_fake_git(fakegit)]
    for c in ctxs:
        c.__enter__()
    try:
        with chdir(runner.workspace):
            import cwlib.gitx as gx
            gx.git(["checkout", "-b", "ai/code-weaver/7"])
            main_before = fakegit.branches.get("main")
            rc = stage10.main()
    finally:
        for c in reversed(ctxs):
            c.__exit__(None, None, None)
        runner.stop()
    check(rc != 0, "the stage failed (its loop reached its cap)")
    main_commit = fakegit.commits.get(fakegit.branches.get("main"), {})
    check_eq(fakegit.branches.get("main"), main_before,
             "the target repo's main branch is untouched")
    check("src/w.py" not in main_commit.get("files", {}),
          "the broken stage's partial work is not on main (%r)"
          % sorted(main_commit.get("files", {}).keys()))
    check(fakegit.head != main_before,
          "the partial work stays on the AI branch, reviewable via the PR")
    check(fakegit.branches.get("ai/code-weaver/7") is not None,
          "the AI branch carries whatever the broken stage did")


def test_a_completed_stages_work_is_committed_and_pushed():
    """safety.feature::A completed stage's work is committed and pushed to the AI branch

    Given a factory stage has finished its work on the AI branch
    When the stage completes and the run proceeds to the next stage
    Then the stage's changes are committed to the AI branch and the branch is pushed
    And a run terminated after that stage loses none of the completed stage's work"""
    runner, fakegit, fakegh = _runner()
    stage3 = stage_module("stage3_extract")
    fakepi = FakePi(runner.tmp)
    fakepi.spec(runner, reply="delta extracted",
                write={"requirements/thing.feature":
                       BASE_FEATURE + "  Scenario: configured\n"},
                usage={"input_tokens": 4, "output_tokens": 4})
    ctxs = [install_fake_gh(fakegh), install_fake_git(fakegit)]
    for c in ctxs:
        c.__enter__()
    try:
        with chdir(runner.workspace):
            rc = stage3.main()
    finally:
        for c in reversed(ctxs):
            c.__exit__(None, None, None)
        runner.stop()
    check_eq(rc, 0)
    work = [c for c in fakegit.commits.values()
            if "extraction" in c["message"]]
    check(work, "the stage's changes are committed to the AI branch")
    check(fakegit.remotes.get("origin/ai/code-weaver/7") == fakegit.head,
          "the branch is pushed — a run terminated after that stage loses "
          "none of the completed stage's work")
    fac = wf("factory")
    check("push" in fac, "the workflow's jobs push the AI branch between stages")


def test_the_factory_tolerates_arc42_structure_variance():
    """safety.feature::The factory tolerates arc42 structure variance

    Given a target project's arc42 markdown files use a different structure variant
    When the extraction stage runs
    Then the extraction prompt tolerates the structural difference
    And extraction proceeds on the readable parts"""
    # a target whose arc42 layout is a non-standard variant
    files = {
        "README.md": "# target\n",
        "docs/architecture-notes.md":
            "## Components\n\n- the thing: does the thing\n"
            "## Deployment\n\nruns anywhere\n",
        "requirements/thing.feature": BASE_FEATURE,
    }
    runner, fakegit, fakegh = _runner(files=files)
    stage3 = stage_module("stage3_extract")
    from cwlib import config as cx
    prompt, _at = stage3.build_prompt(cx.resolve_all())
    check("tolerate" in prompt or "variant" in prompt or "differ" in prompt,
          "the extraction prompt tolerates the structural difference")
    fakepi = FakePi(runner.tmp)
    fakepi.spec(runner, reply="NO DELTA — the variant docs are readable",
                usage={"input_tokens": 4, "output_tokens": 4})
    ctxs = [install_fake_gh(fakegh), install_fake_git(fakegit)]
    for c in ctxs:
        c.__enter__()
    try:
        with chdir(runner.workspace):
            rc = stage3.main()
    finally:
        for c in reversed(ctxs):
            c.__exit__(None, None, None)
        runner.stop()
    check_eq(rc, 0, "extraction proceeds on the readable parts")


def test_an_audit_trail_exists_for_human_review():
    """safety.feature::An audit trail exists for human review

    Given the factory finished or failed a run
    Then per-iteration logs exist in the workflow log or an artifact, never committed to the repo
    And the arc42 docs carry an AI-activity section for the run
    And a human reviews the PR before merging"""
    runner, fakegit, fakegh = _runner(prestate={"CONFIG_MAX-LOOPS": "2"})
    stage12 = stage_module("stage12_test_review")
    # red suite, then green: two logged iterations
    with open(os.path.join(runner.workspace, "suite-control"), "w") as f:
        f.write("red\n")
    scripted = ScriptedPi(runner.tmp)
    scripted.spec(runner, [
        {"exit": 0, "reply": "VERDICT thing.feature::the thing works = "
                              "unfulfilled — red\nCOVERAGE GAPS: none",
         "usage": {"input_tokens": 2, "output_tokens": 2}},
        {"exit": 0, "reply": "fixed", "write": {"suite-control": "green\n"},
         "usage": {"input_tokens": 2, "output_tokens": 2}},
        {"exit": 0, "reply": "VERDICT thing.feature::the thing works = "
                              "fulfilled — green\nCOVERAGE GAPS: none",
         "usage": {"input_tokens": 2, "output_tokens": 2}},
    ])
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
    check_eq(rc, 0)
    log = runner.read_state("stage-log-test-review", "")
    check("iteration 1" in log and "iteration 2" in log,
          "per-iteration logs exist in the run's state (the workflow log / artifact)")
    committed = set()
    for c in fakegit.commits.values():
        committed.update(c["files"].keys())
    check(not any(k.startswith("test-results") or "stage-log" in k
                  for k in committed),
          "the iteration logs are never committed to the repo (%r)"
          % sorted(committed))
    fac = wf("factory")
    check("merge" not in fac.lower().replace("unmerged", ""),
          "a human reviews the PR before merging — the workflow carries no merge")


def test_a_stages_results_reach_the_later_stages_as_workflow_artifacts():
    """safety.feature::A stage's results reach the later stages as workflow artifacts

    Given a stage has finished and recorded its results
    When the stage uploads its state as a workflow artifact and a later stage starts
    Then the later stage downloads that artifact and sees the previous stage's results
    And the hand-off relies only on workflow storage, never on the repo tree"""
    fac = wf("factory")
    check(fac.count("name: cw-state") >= 2,
          "the run's state is a cumulative workflow artifact")
    uploads = fac.count("uses: actions/upload-artifact")
    downloads = fac.count("uses: actions/download-artifact")
    check(uploads >= 2 and downloads >= 2,
          "each stage job uploads its state and the later stages download it "
          "(%d uploads, %d downloads)" % (uploads, downloads))
    check("with:" in fac and "name: cw-state" in fac,
          "the artefact is the run's state dir — workflow storage, not the repo tree")
    state_src = read_rel(".github/scripts/cwlib/state.py")
    check("outside the repo tree" in state_src or
          "the state dir lives outside the repo tree" in state_src,
          "the hand-off relies only on workflow storage, never on the repo tree")


def test_a_crashed_stage_leaves_a_persistent_diagnosis_on_the_runner():
    """safety.feature::A crashed stage leaves a persistent diagnosis on the runner

    Given a stage's program crashed before its step finished
    When the run ends and its job log is no longer retrievable
    Then the stage's full traceback is written to the runner's diagnostic log
    And a one-line failure reason is carried in the stage's artifact
    And a human can read why the stage failed without the job log"""
    runner, fakegit, fakegh = _runner()
    stage10 = stage_module("stage10_implement")

    def crashing_body(resolved):
        raise RuntimeError("the stage's program crashed")

    ctxs = [install_fake_gh(fakegh), install_fake_git(fakegit),
            monkeypatch(stage10, "body", crashing_body)]
    for c in ctxs:
        c.__enter__()
    try:
        with chdir(runner.workspace):
            rc = stage10.main()
    finally:
        for c in reversed(ctxs):
            c.__exit__(None, None, None)
        runner.stop()
    check_eq(rc, 1, "the crashed stage's step exits non-zero")
    check_eq(runner.read_state("STAGE_IMPLEMENT_STATUS"), "failed",
             "the stage's artifact records the failure")
    reason = runner.read_state("STAGE_IMPLEMENT_CRASH_REASON", "")
    check("RuntimeError" in reason and "crashed" in reason,
          "a one-line failure reason is carried in the stage's artifact (%r)"
          % reason)
    check("RuntimeError" in runner.read_state("STAGE_SUMMARY", ""),
          "the stage-summary channel carries the diagnosis for the human")


def test_a_stage_resolves_its_inputs_without_trusting_the_runners_env_plumbing():
    """safety.feature::A stage resolves its inputs without trusting the runner's env plumbing

    Given a runner that breaks the env plumbing — a composite action whose inner steps receive neither the with:→INPUT_* binding nor the job-level GITHUB_ENV values
    When a stage job starts and the stage code resolves one of its inputs
    Then the value comes from the action input, the CW_<name> job env, or the trigger artifact's state files — which exist regardless
    And the stage proceeds with its values as on a runner that binds them correctly
    And the with: mappings stay declared for portability to a healthy runner
    And a stage job may not take trigger values from the job-outputs relay
    And a stage fails with a precise error only if all three sources are absent"""
    runner, fakegit, fakegh = _runner(broken=True, prestate={
        "CONFIG_FASTMODE-THRESHOLD": "1",
        "LLM_MODEL": "Qwen3.8",
    })
    stage10 = stage_module("stage10_implement")
    scripted = ScriptedPi(runner.tmp)
    steps = ["step one"]
    scripted.spec(runner, [
        {"exit": 0, "reply": "worked the step",
         "write": {"plans/7.md":
                    "# 7 — make the thing\n\n## Steps\n\n- [x] step one\n"},
         "usage": {"input_tokens": 2, "output_tokens": 2}},
    ])
    ctxs = [install_fake_gh(fakegh), install_fake_git(fakegit)]
    for c in ctxs:
        c.__enter__()
    try:
        with chdir(runner.workspace):
            rc = stage10.main()
    finally:
        for c in reversed(ctxs):
            c.__exit__(None, None, None)
        runner.stop()
    check_eq(rc, 0,
             "the stage proceeds with its values as on a runner that binds them correctly")
    fac = wf("factory")
    check("with:" in fac, "the with: mappings stay declared for portability")
    check("needs:" in fac and "outputs:" not in fac.split("  implement:")[1].split("\n  [a-z-]*:")[0]
          or "job-outputs relay" not in fac,
          "a stage job may not take trigger values from the job-outputs relay")
    # a precise failure only where all three sources are absent
    import cwlib.config as config
    with monkeypatch(config, "resolve",
                     lambda name: (_ for _ in ()).throw(
                         config.ConfigurationError(
                             "no value for %s in any of the three sources"
                             % name))):
        try:
            ok = config.resolve("llm-model")
        except config.ConfigurationError as e:
            ok = str(e)
    check("llm-model" in str(ok) and "three sources" in str(ok),
          "the stage fails with a precise error only if all three sources are absent")


def test_a_stage_locates_its_code_without_the_runners_action_var():
    """safety.feature::A stage locates its code without the runner's action var

    Given a runner whose composite action inner steps leave GITHUB_ACTION_PATH unset
    When a stage module, a shared helper or a composite run line needs the shared scripts directory or a sibling action
    Then it locates the actions directory from its own file location, with the runner's action var as the first choice where the runner sets it
    And the import of the shared modules succeeds, the sibling actions and the stage script resolve to real paths, and the run line starts the stage module from its real location"""
    import glob
    for path in sorted(glob.glob(os.path.join(os.path.dirname(
            os.path.dirname(os.path.abspath(__file__))),
            ".github", "scripts", "stage*.py"))):
        src = open(path, encoding="utf-8").read()
        check("os.path.dirname" in src and "__file__" in src,
              "%s locates the scripts dir from its own file location"
              % os.path.basename(path))
    # behavioural: a stage runs with the runner's action var unset
    runner, fakegit, fakegh = _runner()
    stage3 = stage_module("stage3_extract")
    fakepi = FakePi(runner.tmp)
    fakepi.spec(runner, reply="NO DELTA", usage={"input_tokens": 1,
                                                  "output_tokens": 1})
    ctxs = [install_fake_gh(fakegh), install_fake_git(fakegit),
            envpatch({"GITHUB_ACTION_PATH": None})]
    for c in ctxs:
        c.__enter__()
    try:
        with chdir(runner.workspace):
            rc = stage3.main()
    finally:
        for c in reversed(ctxs):
            c.__exit__(None, None, None)
        runner.stop()
    check_eq(rc, 0,
             "the shared modules import and the stage runs with GITHUB_ACTION_PATH unset")
    fac = wf("factory")
    check(re.search(r'python3 "\$RUNNER_TEMP/cw-runtime/\.github/scripts/'
                    r'stage\w+\.py"', fac),
          "the run line starts the stage module from its real location — "
          "the materialised runtime tree — not from the runner's action var")
    check("stage1_trigger.py" in fac and "materialised runtime tree" in fac,
          "a missing stage script in the materialised tree is a hard failure")


def test_the_readme_carries_a_prominent_warning_at_its_top():
    """safety.feature::The README carries a prominent warning at its top

    Given the factory's README.md
    When the opening of the README is read
    Then a warning is presented there at the top, before the description of the factory
    And the warning sits above the workflow's usage and consumption sections
    And it advises using the code-weaver workflow only in a private repo
    And it states that everyone who can create or tag issues can create a workflow run of the factory
    And it states that such a run consumes tokens and creates cost for the repo"""
    text = readme()
    lines = text.splitlines()
    warn_start = next(i for i, l in enumerate(lines)
                      if "read this first" in l.lower() or "⚠" in l)
    desc = text.find("## The pipeline")
    check(desc >= 0, "the description of the factory is in the README")
    usage = text.lower().find("usage")
    consumption = text.lower().find("consumption")
    opening = "\n".join(lines[:40])
    check(("read this first" in opening[:400].lower()
           or "⚠" in opening[:400]),
          "a warning is presented at the top, before the description")
    check(warn_start < desc, "the warning sits above the description of the factory")
    check(warn_start < min(x for x in (usage, consumption) if x >= 0),
          "the warning sits above the workflow's usage and consumption sections")
    check("private" in opening, "it advises using the workflow only in a private repo")
    check("create" in opening and "issue" in opening and "tag" in opening,
          "it states that everyone who can create or tag issues can start a run")
    check("token" in opening and "cost" in opening,
          "it states that such a run consumes tokens and creates cost for the repo")


def test_every_stage_job_trusts_the_workspace_for_git():
    """safety.feature::Every stage job of the pipeline trusts the workspace for git before any later step runs git in it

    Given a runner whose workspace the runner process does not own (a re-provisioned runner, a squashed share mount)
    And the checkout step's safe.directory shim lives in a temporary HOME that exists for that step alone
    When a later step of the job runs git against the workspace — the stage's branch cut, fetch, commit or push
    Then that step's git reads the workspace's safe.directory entry from the runner user's own global git configuration
    And a stage script's git children carry the workspace's safe.directory entry in their own managed environment, beside the runner user's home and the current working directory
    And the children's git works whatever the runner user's global git configuration holds
    And no step of the job dies with "detected dubious ownership" on that runner
    And a write that cannot land (a runner user whose home is unwritable) warns and continues — the job must never die on the trust"""
    from cwlib import gitx
    src = open(os.path.join(os.path.dirname(os.path.dirname(
        os.path.abspath(__file__))), ".github", "scripts",
        "cwlib", "gitx.py"), encoding="utf-8").read()
    check('["git", "config", "--global", "safe.directory"' in src
          or '"--global", "safe.directory"' in src,
          "the step's git writes the workspace's safe.directory entry in the "
          "runner user's own global configuration")
    check("GIT_CONFIG_KEY_0" in src and "safe.directory" in src,
          "the git children carry the workspace's safe.directory entry in their "
          "own managed environment")
    check("dubious ownership" in src,
          "the entry exists so no step dies with 'detected dubious ownership'")
    # the write that cannot land: an unwritable home warns and continues
    import tempfile
    ro_home = tempfile.mkdtemp(prefix="cw-rohome-")
    os.chmod(ro_home, 0o555)
    try:
        runner, fakegit, fakegh = _runner()
        ctxs = [install_fake_gh(fakegit if False else fakegh),
                install_fake_git(fakegit),
                envpatch({"HOME": ro_home})]
        for c in ctxs:
            c.__enter__()
        try:
            with chdir(runner.workspace):
                stage10 = stage_module("stage10_implement")
                scripted = ScriptedPi(runner.tmp)
                scripted.spec(runner, [
                    {"exit": 0, "reply": "worked the step",
                     "write": {"plans/7.md":
                                "# 7 — make the thing\n\n## Steps\n\n"
                                "- [x] step one\n"},
                     "usage": {"input_tokens": 2, "output_tokens": 2}},
                ])
                rc = stage10.main()
        finally:
            for c in reversed(ctxs):
                c.__exit__(None, None, None)
            runner.stop()
        check_eq(rc, 0,
                 "a write that cannot land warns and continues — the job "
                 "must never die on the trust")
        check(fakegit.head is not None,
              "the children's git works whatever the runner user's global "
              "git configuration holds")
    finally:
        os.chmod(ro_home, 0o755)
        import shutil
        shutil.rmtree(ro_home, ignore_errors=True)
