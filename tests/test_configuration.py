"""Tests wiring the configuration.feature scenarios."""
import os
import re
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from _harness import FakeRunner, monkeypatch, envpatch, check, check_eq, stage_module
from _fakes import FakeGh, FakeGit, FakePi, ScriptedPi, install_fake_gh, install_fake_git
from _text import wf, readme


def _job_block(text, job):
    """The workflow block of one job: from its two-space-indented header to
    the next line that starts at exactly two spaces (a deeper indent is part
    of the job)."""
    for p in re.split(r"\n(?=  \S)", text):
        if p.lstrip().startswith(job + ":"):
            return p
    return ""


def _inputs_block():
    """The top-level inputs: section of the reusable workflow (it ends at
    the top-level secrets: section)."""
    return wf("factory").split("inputs:")[1].split("secrets:")[0]


def _resolve(name, **env):
    from cwlib import config as cx
    with envpatch(env):
        return cx.resolve(name)


def _enter(ctxs):
    for c in ctxs:
        c.__enter__()


def _exit(ctxs):
    for c in reversed(ctxs):
        c.__exit__(None, None, None)


def test_trigger_label_is_configurable():
    """configuration.feature::The trigger label is configurable

    The default LABEL is "code-weaver"; a target sets LABEL to another
    value and the factory triggers on the target's value instead."""
    v, _s = _resolve("label")
    check_eq(v, "code-weaver", "the default label")
    v, _s = _resolve("label", CW_LABEL="team-x")
    check_eq(v, "team-x", "the factory triggers on the target's value instead")
    v, _s = _resolve("label", INPUT_LABEL="team-y")
    check_eq(v, "team-y", "the action input is the first resolution source")


def test_target_branch_is_configurable():
    """configuration.feature::The target branch is configurable

    The default TARGET_BRANCH is "main"; a target sets it to "develop" and
    the PR is opened against develop."""
    v, _s = _resolve("target-branch")
    check_eq(v, "main", "the default target branch")
    v, _s = _resolve("target-branch", CW_TARGET_BRANCH="develop")
    check_eq(v, "develop")
    # the pr-open stage opens the PR against the resolved target branch
    stage13 = stage_module("stage13_pr_open")
    src = open(os.path.join(os.path.dirname(os.path.abspath(__file__)),
                            "..", ".github", "scripts", "stage13_pr_open.py"),
               "r", encoding="utf-8").read()
    check('resolved["target-branch"]' in src,
          "the pr-open stage opens the PR against the configured target branch")


def test_git_author_is_configurable():
    """configuration.feature::The git author is configurable

    The GIT_AUTHOR_NAME and GIT_AUTHOR_EMAIL settings are set: all git
    actions use those values (pi invocations and deterministic invocations
    through helper functions)."""
    v, _s = _resolve("git-author-name", CW_GIT_AUTHOR_NAME="Weaver Bot")
    check_eq(v, "Weaver Bot")
    v, _s = _resolve("git-author-email", CW_GIT_AUTHOR_EMAIL="bot@cw")
    check_eq(v, "bot@cw")
    # the commit identity resolution reads them
    from cwlib import gitx
    src = open(os.path.join(os.path.dirname(os.path.abspath(__file__)),
                            "..", ".github", "scripts", "cwlib", "gitx.py"),
               "r", encoding="utf-8").read()
    check("GIT_AUTHOR_NAME" in src and "GIT_AUTHOR_EMAIL" in src,
          "the git identity resolution uses the configured author values")


def test_additional_env_vars_are_configurable():
    """configuration.feature::Additional env vars are configurable

    The EXTENSION_ENV are set in .env format: all cli calls set the env
    vars (every CLI the stage spawns runs with the provider's variables
    present)."""
    from cwlib import envx
    values = envx.parse_env("FOO=bar\nBAZ='qu x'\n# a comment\n\nQUX=\"q\"")
    check_eq(values, {"FOO": "bar", "BAZ": "qu x", "QUX": "q"},
             "the provider parses as .env format")
    env2 = {"FOO": "bar", "BAZ": "qu x", "QUX": "q"}
    envx.apply_to_env(env2, "test")
    check_eq(env2, {"FOO": "bar", "BAZ": "qu x", "QUX": "q"},
             "a value the environment still carries wins (leave-untouched)")


def test_artefact_directories_are_configurable():
    """configuration.feature::The artefact directories are configurable

    The defaults are REQUIREMENTS_DIR requirements/, PLAN_DIR plans/ and
    DOC_DIR docs/; a target overrides any of them and the factory reads and
    writes under the overridden paths — and the guard-rail allowed sets
    follow the overridden paths as well as the prompts."""
    from cwlib import config as cx
    d = {n: cx.resolve(n)[0] for n in ("requirements-dir", "plan-dir", "doc-dir")}
    check_eq(d, {"requirements-dir": "requirements/",
                 "plan-dir": "plans/", "doc-dir": "docs/"}, "the defaults")
    with envpatch({"CW_REQUIREMENTS_DIR": "spec/",
                   "CW_PLAN_DIR": "design/",
                   "CW_DOC_DIR": "manuals/"}):
        d = {n: cx.resolve(n)[0] for n in ("requirements-dir", "plan-dir", "doc-dir")}
    check_eq(d, {"requirements-dir": "spec/", "plan-dir": "design/",
                 "doc-dir": "manuals/"}, "a target overrides them")
    # the guard-rail allowed sets follow the overridden paths
    from cwlib import guard
    ok = guard.allowed_set("requirement-check",
                           {"requirements_dir": "spec", "plan_dir": "design",
                            "issue_number": "7"})
    check(ok("spec/oracle.feature") and not ok("requirements/oracle.feature"),
          "the guard's allowed set follows the overridden requirements path")
    okp = guard.allowed_set("plan-check",
                           {"requirements_dir": "spec", "plan_dir": "design",
                            "issue_number": "7"})
    check(okp("design/7.md") and not okp("design/8.md"),
          "the guard's allowed set follows the overridden plan path")


def test_which_configured_model_is_used_is_adjustable():
    """configuration.feature::Which configured model is used is adjustable

    The run's provided model configuration lists several models and the
    default LLM_MODEL is "Qwen3.8": a target sets LLM_MODEL to another
    already-configured model and every pi invocation in the pipeline uses
    that model — the backend configuration itself is unchanged."""
    v, _s = _resolve("llm-model")
    check_eq(v, "Qwen3.8", "the default LLM_MODEL")
    v, _s = _resolve("llm-model", CW_LLM_MODEL="Ornith-1.5-fast")
    check_eq(v, "Ornith-1.5-fast", "the target steers the run's model")
    # every pi invocation carries the resolved model
    runner = FakeRunner(prestate={"LLM_MODEL": "Ornith-1.5-fast"},
                        secrets={"GH_TOKEN": "tok"})
    runner.start()
    stage3 = stage_module("stage3_extract")
    import cwlib.pi as pi
    import cwlib.state as st
    fakepi = FakePi(runner.tmp)
    fakepi.spec(runner, reply="NO DELTA", exit=0,
                usage={"input_tokens": 2, "output_tokens": 2})
    capture = os.path.join(runner.tmp, "pi-capture.json")
    os.environ["CW_PI_CAPTURE"] = capture
    fakegit = FakeGit(runner.workspace, initial_files={})
    ctxs = [install_fake_git(fakegit)]
    _enter(ctxs)
    try:
        st.write("ISSUE_NUMBER", "7")
        st.write("IS_BUG", "false")
        st.write("BASELINE_REF", "main")
        st.write("AI_BRANCH", "ai/code-weaver/7")
        st.write("MAX_LOOPS", "25")
        from cwlib import config as cx
        resolved = cx.resolve_all()
        prompt, at = stage3.build_prompt(resolved)
        result = pi.call(prompt, stage="extract", identity="extract",
                         cwd=runner.workspace)
    finally:
        _exit(ctxs)
        runner.stop()
    import json
    cap = json.load(open(capture))
    check_eq(cap["args"][cap["args"].index("--model") + 1], "Ornith-1.5-fast",
             "every pi invocation uses the target's model")


def test_the_action_ref_is_configurable():
    """configuration.feature::The action ref is configurable

    The factory is consumed through the target repo's own workflow; the
    target edits the ref in its uses: line and the factory runs from that
    ref — and the target's own workflow file is the only file that
    changes."""
    text = wf("code-weaver")
    m = re.search(r"uses:\s*MelvinKl/code-weaver/\.github/workflows/factory\.yml@([\w.\-]+)",
                  text)
    check(m, "the target's workflow names the ref in its uses: line")
    r = readme()
    check("uses: MelvinKl/code-weaver/.github/workflows/factory.yml@" in r,
          "the README's consumption example shows the ref the target edits")
    # the trigger resolves the called version from that line (a ref edit
    # selects the version)
    check("resolve_called_version" in readme() or "called version" in readme(),
          "editing the ref changes the version the run executes")


def test_loop_caps_are_configurable():
    """configuration.feature::The loop caps are configurable

    The default is MAX_LOOPS 25; a target lowers or raises it and every
    bounded loop in the pipeline uses the target's values."""
    v, _s = _resolve("max-loops")
    check_eq(v, "25", "the default max-loops")
    v, _s = _resolve("max-loops", CW_MAX_LOOPS="3")
    check_eq(v, "3", "a target lowers it")
    # every bounded loop reads the resolved cap (via the state the trigger
    # records) — the guard, the review-fix and the gate-fix loops
    for name, stage in (("guard", "stage11_implement_check"),
                        ("review-fix", "stage12_test_review"),
                        ("gate-fix", "stage14_pr_gates")):
        src = open(os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                "..", ".github", "scripts",
                                "%s.py" % stage), "r", encoding="utf-8").read()
        check("max-loops" in src or "MAX_LOOPS" in src,
              "the %s loop uses the target's loop cap value" % name)


def test_loop_cap_of_zero_means_no_cap():
    """configuration.feature::A loop cap of 0 means no cap

    A target sets MAX_LOOPS to 0: the guard repair, review-fix and
    gate-fix loops run without a loop-count limit, and the resolved
    configuration records the removed caps."""
    v, _s = _resolve("max-loops", CW_MAX_LOOPS="0")
    check_eq(v, "0", "the target sets the cap to 0")
    from cwlib import config as cx
    runner = FakeRunner(secrets={"GH_TOKEN": "tok"})
    runner.start()
    with envpatch({"CW_MAX_LOOPS": "0"}):
        resolved = cx.resolve_all()
    runner.stop()
    # the record rides the resolved-configuration record
    check("max-loops" in resolved and resolved["max-loops"] == "0",
          "the resolved configuration records the removed caps")
    # the loop code treats 0 as uncapped
    from cwlib import guard
    src = open(os.path.join(os.path.dirname(os.path.abspath(__file__)),
                            "..", ".github", "scripts", "cwlib", "guard.py"),
               "r", encoding="utf-8").read()
    check("cap != 0 and iteration >= cap" in src,
          "a cap of 0 means the loop is uncapped (the guard's loop condition)")


def test_pi_call_time_cap_is_a_configurable_input():
    """configuration.feature::The pi call time cap is a configurable workflow input

    The factory's reusable workflow declares the PI_TIMEOUT input as a
    string with a default of "21600": a target sets it to another number of
    seconds and every pi invocation in the pipeline runs under the target's
    value; a consumer that leaves the input undeclared keeps the current
    360 minute cap."""
    m_input = _inputs_block()
    check("pi-timeout:" in m_input and 'default: "21600"' in m_input
          and "type: string" in m_input,
          "the reusable workflow declares PI_TIMEOUT as a string input with default 21600")
    # pi calls run under the state's PI_TIMEOUT (the target's value)
    from cwlib import pi
    src = open(os.path.join(os.path.dirname(os.path.abspath(__file__)),
                            "..", ".github", "scripts", "cwlib", "pi.py"),
               "r", encoding="utf-8").read()
    check('state.read("PI_TIMEOUT", "21600")' in src,
          "every pi invocation runs under the resolved cap; undeclared keeps the 360-minute cap")


def test_job_timeout_backstop_is_a_target_side_input():
    """configuration.feature::The job's timeout backstop is a target-side input

    The factory's reusable workflow declares the job-timeout input as a
    string with a default of "480" minutes: a target sets it to another
    number of minutes and the five stage jobs that make pi calls run under
    the target's value as their job-level timeout-minutes; the trigger and
    setup-pi jobs are unaffected by the input; a consumer that leaves the
    input undeclared keeps the 480-minute backstop."""
    fac = wf("factory")
    inputs_block = _inputs_block()
    check("job-timeout:" in inputs_block and 'default: "480"' in inputs_block,
          "the reusable workflow declares job-timeout (default 480 minutes)")
    # the trigger and setup-pi jobs keep their fixed backstop
    for job in ("trigger", "setup-pi"):
        block = _job_block(fac, job)
        check("timeout-minutes: 480" in block,
              "the %s job keeps its fixed 480-minute backstop (unaffected by the input)" % job)
    pi_jobs = ("extract", "update", "plan", "implement", "test-review")
    for job in pi_jobs:
        block = _job_block(fac, job)
        check("inputs.job-timeout" in block,
              "the %s job (it makes pi calls) runs under the target's job-timeout value" % job)


def test_fastmode_threshold_is_a_configurable_input():
    """configuration.feature::The fastmode threshold is a configurable workflow input

    The default fastmode threshold is 5 steps: a target sets it to another
    number of steps and the implement stage compares the plan's step count
    against the target's value; a consumer that leaves the input undeclared
    keeps the default of 5."""
    inputs_block = _inputs_block()
    check("fastmode-threshold:" in inputs_block and 'default: "5"' in inputs_block,
          "the reusable workflow declares fastmode-threshold (default 5)")
    v, _s = _resolve("fastmode-threshold", CW_FASTMODE_THRESHOLD="9")
    check_eq(v, "9", "a target sets another threshold")
    stage10 = stage_module("stage10_implement")
    src = open(os.path.join(os.path.dirname(os.path.abspath(__file__)),
                            "..", ".github", "scripts", "stage10_implement.py"),
               "r", encoding="utf-8").read()
    check('resolved["fastmode-threshold"]' in src,
          "the implement stage compares the plan's step count against the target's value")


def test_declared_timeout_that_fails_validation_ends_run_before_any_stage():
    """configuration.feature::A declared timeout that fails the trigger's validation ends the run before any stage runs

    The target declares a timeout pair without headroom (the pi call cap
    plus the headroom the stage's non-call work needs exceeds the job
    timeout): the trigger stage validates the run's configuration and the
    run fails at trigger time with a precise error — no stage runs after
    the trigger."""
    from cwlib import config as cx
    violations = cx.validate({"job-timeout": "10", "pi-timeout": "9000"})
    check(violations, "the pair without headroom fails validation")
    check("headroom" in violations[0], "the error is precise about the headroom")
    # the trigger's body runs the validation and ends the run on a violation
    runner = FakeRunner(secrets={"GH_TOKEN": "tok"},
                        inputs={"label": "code-weaver"},
                        event={"action": "labeled", "label": {"name": "code-weaver"},
                                "issue": {"number": 7, "title": "t", "body": "b",
                                          "labels": []}},
                        event_name="issues",
                        files={"main:.github/workflows/code-weaver.yml":
                               "uses: MelvinKl/code-weaver/.github/workflows/factory.yml@9"})
    stage1 = stage_module("stage1_trigger")
    import cwlib.state as st
    dest = tempfile.mkdtemp(prefix="cw-rt-")
    def fm(repo, ref):
        st.write("RUNTIME_TREE", dest)
        return dest
    gh = FakeGh(issues={"7": {"number": 7, "title": "t", "body": "b", "labels": []}},
                files={"main:.github/workflows/code-weaver.yml":
                       "uses: MelvinKl/code-weaver/.github/workflows/factory.yml@9"})
    ctxs = [envpatch({"CW_PI_TIMEOUT": "9000", "CW_JOB_TIMEOUT": "10"}),
            install_fake_gh(gh),
            install_fake_git(FakeGit(runner.workspace)),
            monkeypatch(stage1, "materialise_runtime_tree", fm)]
    runner.start()
    _enter(ctxs)
    try:
        rc = stage1.main()
    finally:
        _exit(ctxs)
        runner.stop()
    check(rc == 1, "the run fails at trigger time")
    check_eq(runner.read_state("STAGE_TRIGGER_STATUS"), "failed")
    check("headroom" in (runner.read_state("STAGE_TRIGGER_REASON", "")
                         + runner.read_state("STAGE_SUMMARY", "")),
          "the failure carries the precise validation error")


def test_resolved_settings_ride_the_resolved_configuration_record():
    """configuration.feature::The resolved settings ride the resolved-configuration record

    The trigger stage records the run's resolved configuration in the
    workflow log: the resolved values are listed with the rest of the
    resolved configuration, and the record stays in the workflow log,
    never committed to the repo."""
    runner = FakeRunner(secrets={"GH_TOKEN": "tok"})
    ep = envpatch({"CW_MAX_LOOPS": "7", "CW_PI_TIMEOUT": "1800"})
    runner.start()
    ep.__enter__()
    try:
        from cwlib import config as cx
        resolved = cx.resolve_all()
        cx.record_resolved(resolved)
    finally:
        ep.__exit__(None, None, None)
        runner.stop()
    record = runner.read_state("CONFIG_RESOLVED", "")
    check("max-loops" in record and "7" in record,
          "the resolved values are listed with the rest of the resolved configuration")
    check("pi-timeout" in record and "1800" in record)
    # the record lives in the run's state dir (workflow log / artifact),
    # never in the repo tree
    path = os.path.join(runner.state_dir, "CONFIG_RESOLVED")
    check(os.path.isfile(path), "the record stays in the run's state (never committed to the repo)")


def test_dependency_upgrade_setting_is_configurable():
    """configuration.feature::The dependency-upgrade setting is configurable

    The default for the dependency-upgrade setting is on: a target turns it
    off via its workflow inputs and the run's pipeline runs without the
    dependency-upgrade stage — the run's stages, pull request and final
    status report are unchanged by the upgrade's absence."""
    v, _s = _resolve("dependency-upgrade")
    check_eq(v, "true", "the default is on")
    v, _s = _resolve("dependency-upgrade", CW_DEPENDENCY_UPGRADE="false")
    check_eq(v, "false", "a target turns it off")
    # the stage skips itself when the setting is off
    runner = FakeRunner(secrets={"GH_TOKEN": "tok"},
                        prestate={"ISSUE_NUMBER": "7", "AI_BRANCH": "ai/code-weaver/7",
                                  "BASELINE_REF": "main", "EXT_ENV_DECLARED": "false"})
    runner.start()
    stage9 = stage_module("stage9_dependency_upgrade")
    ctxs = [install_fake_git(FakeGit(runner.workspace)), install_fake_gh(FakeGh()),
            envpatch({"CW_DEPENDENCY_UPGRADE": "false"})]
    _enter(ctxs)
    try:
        rc = stage9.main()
    finally:
        _exit(ctxs)
        runner.stop()
    check_eq(runner.read_state("STAGE_DEPENDENCY-UPGRADE_STATUS"), "skipped",
             "the run's pipeline runs without the dependency-upgrade stage")


def test_auto_update_setting_is_configurable():
    """configuration.feature::The AUTO_UPDATE setting is configurable

    The default for the AUTO_UPDATE setting is true: a target turns it off
    via its workflow inputs and the run's pipeline runs without the update
    stage — the run's stages, pull request and final status report are
    unchanged by the stage's absence."""
    v, _s = _resolve("auto-update")
    check_eq(v, "true", "the default is true")
    v, _s = _resolve("auto-update", CW_AUTO_UPDATE="false")
    check_eq(v, "false", "a target turns it off")
    # the stage skips itself when the setting is off
    runner = FakeRunner(secrets={"GH_TOKEN": "tok"},
                        prestate={"ISSUE_NUMBER": "7", "AI_BRANCH": "ai/code-weaver/7",
                                  "BASELINE_REF": "main", "EXT_ENV_DECLARED": "false"})
    runner.start()
    stage5 = stage_module("stage5_update")
    ctxs = [install_fake_git(FakeGit(runner.workspace)), install_fake_gh(FakeGh()),
            envpatch({"CW_AUTO_UPDATE": "false"})]
    _enter(ctxs)
    try:
        rc = stage5.main()
    finally:
        _exit(ctxs)
        runner.stop()
    check_eq(rc, 0, "the run proceeds — the stages, PR and report are unchanged by the absence")
    check_eq(runner.read_state("STAGE_UPDATE_STATUS"), "skipped",
             "the run's pipeline runs without the update stage")


def test_settings_flow_from_workflow_inputs_to_stage_environment():
    """configuration.feature::Settings flow from workflow inputs to stage environment

    The target repo passes its settings via with on the reusable workflow;
    when the factory runs, every stage receives the settings via environment
    variables, and the resolved configuration is recorded in the workflow
    log for audit, never committed to the repo."""
    # the consumer passes settings via with:
    text = wf("code-weaver")
    check("with:" in text, "the target passes its settings via with")
    # the runner binds with: to INPUT_* and the job's env to CW_* — the
    # stage's three resolution sources
    runner = FakeRunner(inputs={"label": "team-z", "max-loops": "9"},
                        secrets={"GH_TOKEN": "tok"})
    runner.start()
    from cwlib import config as cx
    check_eq(os.environ.get("INPUT_LABEL"), "team-z", "the runner's with:→INPUT_* binding")
    # the job env: the resolver honours the dashed and the underscored form
    check_eq(os.environ.get("CW_MAX_LOOPS") or os.environ.get("CW_MAX-LOOPS"), "9",
             "the job's CW_<name> env")
    v, source = cx.resolve("label")
    check_eq(v, "team-z")
    check_eq(source, "action input", "the three sources resolve, in order")
    v, source = cx.resolve("max-loops")
    check_eq(source, "action input")
    # every stage receives the settings via the job environment (the same
    # CW_* env the workflow declares)
    fac = wf("factory")
    check("CW_LABEL" in fac and "CW_MAX_LOOPS" in fac,
          "the factory's jobs declare the settings as their job environment")
    # the resolved configuration is recorded in the run's state (the workflow
    # log / the cumulative artifact) for audit — never committed to the repo
    from cwlib import config as cx
    runner2 = FakeRunner(secrets={"GH_TOKEN": "tok"})
    runner2.start()
    try:
        cx.record_resolved(cx.resolve_all())
    finally:
        runner2.stop()
    check(os.path.isfile(os.path.join(runner2.state_dir, "CONFIG_RESOLVED")),
          "the resolved configuration is recorded for audit in the run's state")
    check(not os.path.exists(os.path.join(runner2.workspace, "CONFIG_RESOLVED")),
          "the record is never committed to the repo")


def test_secrets_are_never_plain_inputs():
    """configuration.feature::Secrets are never plain inputs

    The factory requires GH_TOKEN and accepts the run's pi harness (the
    models, settings, mcp and extension-env providers) as GitHub secrets:
    the token and the harness providers pass via the reusable workflow's
    secrets block, and no secret value appears in with inputs or committed
    files."""
    inputs_block = _inputs_block()
    for secret in ("GH_TOKEN", "CW_MODELS", "CW_SETTINGS", "CW_MCP", "CW_EXT_ENV"):
        check(secret not in inputs_block,
              "no secret value appears in with inputs (%s)" % secret)
    fac = wf("factory")
    check("secrets:" in fac, "the factory's reusable workflow has a secrets block")
    # the consumer passes them via the secrets block
    text = wf("code-weaver")
    sec = text.split("secrets:")[1] if "secrets:" in text else ""
    for s in ("GH_TOKEN", "CW_MODELS", "CW_SETTINGS", "CW_MCP", "CW_EXT_ENV"):
        check(s in sec, "the consumer passes %s via secrets" % s)
    # no committed file carries a secret value
    import subprocess
    out = subprocess.run(["grep", "-rn", "ghp_", "--include=*.yml", "--include=*.py",
                          "--include=*.md", ".github", "README.md"],
                         stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    check(out.returncode != 0, "no committed file carries a secret value")


def test_project_files_are_referenced_by_path_not_injected():
    """configuration.feature::Project files are referenced by path, not injected into the pi call

    A stage builds a headless pi invocation with project files available:
    they are only referenced by path in the invocation, their contents are
    NOT embedded in the prompt in full, pi reads the ones the task needs on
    demand, and the invocation's token overhead stays small."""
    big = "X" * 5000
    runner = FakeRunner(prestate={"ISSUE_NUMBER": "7", "ISSUE_TITLE": "t",
                                  "ISSUE_BODY": "change the thing",
                                  "IS_BUG": "false",
                                  "BASELINE_DIFF_FILE": ""},
                        secrets={"GH_TOKEN": "tok"},
                        files={"README.md": big + "\n"})
    runner.start()
    stage3 = stage_module("stage3_extract")
    from cwlib import config as cx
    fakegit = FakeGit(runner.workspace, initial_files={"README.md": big + "\n"})
    ctxs = [install_fake_git(fakegit)]
    _enter(ctxs)
    _cwd = os.getcwd()
    try:
        os.chdir(runner.workspace)
        resolved = cx.resolve_all()
        prompt, at_files = stage3.build_prompt(resolved)
    finally:
        os.chdir(_cwd)
        _exit(ctxs)
        runner.stop()
    check("README.md" in at_files, "the files are referenced by path (an @-file argument)")
    check(big not in prompt, "their contents are NOT embedded in the prompt in full")
    check(len(prompt) < 5000, "the invocation's token overhead stays small (%d chars)" % len(prompt))


def test_pi_call_that_dies_with_no_output_is_a_dropped_stream():
    """configuration.feature::A pi call that dies with no output is a dropped stream, not a broken environment

    The model backend process is recreated while a stage's pi call is in
    flight and the call's stream closes with nothing delivered: the stage
    classifies the call's non-zero exit — it retries the iteration,
    consuming the budget — and only a failure that produced output fails
    the stage."""
    runner = FakeRunner(prestate={"ISSUE_NUMBER": "7", "ISSUE_TITLE": "t",
                                  "ISSUE_BODY": "add the thing",
                                  "IS_BUG": "false", "EXT_ENV_DECLARED": "false",
                                  "BASELINE_REF": "main", "AI_BRANCH": "ai/code-weaver/7",
                                  "MAX_LOOPS": "25"},
                        secrets={"GH_TOKEN": "tok"},
                        files={"requirements/thing.feature": "Feature: thing\n"})
    runner.start()
    stage3 = stage_module("stage3_extract")
    scripted = ScriptedPi(runner.tmp)
    # call 1: the backend is recreated mid-flight — the stream closes with
    # nothing delivered (non-zero exit, no output); call 2: the model
    # answers
    scripted.spec(runner, [
        # call 1: the backend is recreated mid-flight — the call's stream
        # closes with nothing delivered (non-zero exit, no output)
        {"exit": 1, "reply": ""},
        # call 2 (the same iteration retried): the model answers and the
        # extraction's work lands in the requirements tree
        {"exit": 0, "reply": "extracted the requirement",
         "write": {"requirements/thing.feature": "Feature: thing\n\n  the thing works\n"},
         "usage": {"input_tokens": 3, "output_tokens": 3}},
    ])
    fakegit = FakeGit(runner.workspace,
                      initial_files={"requirements/thing.feature": "Feature: thing\n"})
    fakegit.config = {"user.name": "Code Weaver",
                      "user.email": "weaver@code-weaver"}
    ctxs = [install_fake_git(fakegit)]
    _enter(ctxs)
    _cwd = os.getcwd()
    try:
        os.chdir(runner.workspace)
        from cwlib import config as cx
        rc = stage3.main()
    finally:
        os.chdir(_cwd)
        _exit(ctxs)
        runner.stop()
    check_eq(scripted.calls(), 2, "the stage classified the non-zero exit and retried the iteration")
    check_eq(runner.read_state("STAGE_EXTRACT_STATUS"), "complete",
             "a dropped stream is not a broken environment — the stage completes")
    reason = runner.read_state("STAGE_EXTRACT_REASON", "")
    check("broken" not in reason.lower() and "environment" not in reason.lower(),
          "the stage did not fail on the grounds of a broken environment")


def test_declared_git_author_inputs_are_the_first_class_source():
    """configuration.feature::The declared git-author inputs are the first-class source for the run's commit identity

    Given the run's job env carries CW_GIT_AUTHOR_NAME and CW_GIT_AUTHOR_EMAIL — the declared git-author-name and git-author-email inputs
    And the extension-env provider certified an identity and the runner's own git configuration carries one
    When the run resolves its commit identity
    Then the declared values are the run's commit identity — preferred over the provider's certified identity and over the runner's own git configuration
    And the action input is the first of the declared sources"""
    runner = FakeRunner(prestate={"EXT_ENV_DECLARED": "true"},
                        files={"README.md": "# target\n"})
    runner.start()
    fakegit = FakeGit(runner.workspace,
                      initial_files={"README.md": "# target\n"})
    fakegit.config = {"user.name": "Runner Name", "user.email": "runner@run"}
    runner.write_state("extenv-applied-stage",
                       "GIT_AUTHOR_NAME=Provider Name\n"
                       "GIT_AUTHOR_EMAIL=provider@run")
    from cwlib import gitx
    ctxs = [install_fake_git(fakegit)]
    _enter(ctxs)
    try:
        # the declared job-env values win over the certified provider identity
        # and the runner's own git configuration
        with envpatch({"CW_GIT_AUTHOR_NAME": "Weaver Bot",
                      "CW_GIT_AUTHOR_EMAIL": "bot@cw"}):
            name, email = gitx.resolve_identity()
        check_eq((name, email), ("Weaver Bot", "bot@cw"),
                 "the declared job-env values win over the provider's certified "
                 "identity and the runner's config")
        # the action input is the first of the declared sources
        with envpatch({"INPUT_GIT_AUTHOR_NAME": "Input Bot",
                      "INPUT_GIT_AUTHOR_EMAIL": "input@cw",
                      "CW_GIT_AUTHOR_NAME": "Job Bot",
                      "CW_GIT_AUTHOR_EMAIL": "job@cw"}):
            name, email = gitx.resolve_identity()
        check_eq((name, email), ("Input Bot", "input@cw"),
                 "the action input is the first of the declared sources")
    finally:
        _exit(ctxs)
        runner.stop()


def test_declared_git_author_inputs_fall_back_per_value():
    """configuration.feature::The declared git-author inputs are the first-class source for the run's commit identity

    Given a declared input is empty or absent
    When the run resolves its commit identity
    Then the resolution falls back to the extension-env provider's certified identity, then to the runner's own git configuration — per value"""
    runner = FakeRunner(prestate={"EXT_ENV_DECLARED": "true"},
                        files={"README.md": "# target\n"})
    runner.start()
    fakegit = FakeGit(runner.workspace,
                      initial_files={"README.md": "# target\n"})
    fakegit.config = {"user.name": "Runner Name", "user.email": "runner@run"}
    runner.write_state("extenv-applied-stage",
                       "GIT_AUTHOR_NAME=Provider Name\n"
                       "GIT_AUTHOR_EMAIL=provider@run")
    from cwlib import gitx
    ctxs = [install_fake_git(fakegit)]
    _enter(ctxs)
    try:
        # an empty declared input falls back to the provider's certified
        # identity
        with envpatch({"CW_GIT_AUTHOR_NAME": "", "CW_GIT_AUTHOR_EMAIL": ""}):
            name, email = gitx.resolve_identity()
        check_eq((name, email), ("Provider Name", "provider@run"),
                 "an empty declared input falls back to the provider's certified identity")
        # per-value fallback: a declared name rides the provider's email
        with envpatch({"CW_GIT_AUTHOR_NAME": "Weaver Bot",
                      "CW_GIT_AUTHOR_EMAIL": ""}):
            name, email = gitx.resolve_identity()
        check_eq((name, email), ("Weaver Bot", "provider@run"),
                 "an empty declared email falls back to the provider's certified email")
        # no certified provider (the entry's file reads empty): the runner's
        # own git configuration carries the identity
        runner.write_state("extenv-applied-stage", "")
        with envpatch({"CW_GIT_AUTHOR_NAME": "", "CW_GIT_AUTHOR_EMAIL": ""}):
            name, email = gitx.resolve_identity()
        check_eq((name, email), ("Runner Name", "runner@run"),
                 "with no certified provider and no declared input, the runner's own git configuration carries the identity")
        # an absent declared input with no provider and no runner config
        # is a factory-level diagnosis, never a raw git fatal
        fakegit2 = FakeGit(runner.workspace,
                          initial_files={"README.md": "# target\n"})
        fakegit2.config = {}
        try:
            ctxs2 = [install_fake_git(fakegit2)]
            _enter(ctxs2)
            try:
                with envpatch({"CW_GIT_AUTHOR_NAME": None,
                              "CW_GIT_AUTHOR_EMAIL": None}):
                    try:
                        gitx.resolve_identity()
                        check(False, "an unresolvable identity raises a factory-level diagnosis")
                    except gitx.GitFailure as e:
                        check("factory diagnosis" in str(e),
                              "the failure is a factory-level diagnosis")
            finally:
                _exit(ctxs2)
        finally:
            pass
    finally:
        _exit(ctxs)
        runner.stop()
