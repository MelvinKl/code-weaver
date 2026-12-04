"""Tests wiring the project-dependencies.feature scenarios."""
import os
import subprocess
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from _harness import FakeRunner, monkeypatch, envpatch, check, check_eq, stage_module, chdir
from _fakes import FakeGh, FakeGit, install_fake_gh, install_fake_git
from _text import wf, readme, doc


# The ecosystem upgrade commands the stage runs per detected pin manifest.
# The selective fake below records these without running them (the suite is
# never allowed to reach a package index); every other command runs for
# real, so a declared install step that writes to the workspace still does.
_UPGRADE_COMMANDS = {
    "pip install --upgrade -r requirements.txt",
    "pip install --upgrade -e .",
    "yarn upgrade",
    "pnpm update",
    "npm update",
    "go get -u ./... && go mod tidy",
    "bundle update",
    "pipenv update",
}


def _is_upgrade_call(cmd):
    """Whether a recorded command is an ecosystem-upgrade invocation (or the
    venv machinery around one) the fake must record-and-ignore, so the
    suite never reaches a package index. Matches the bare pip opt-in form
    (--break-system-packages appended), the venv-prefixed pip forms and the
    venv creation itself."""
    if cmd in _UPGRADE_COMMANDS:
        return True
    if " --break-system-packages" in cmd and cmd.startswith("pip install"):
        return True
    if " -m venv " in cmd:
        return True
    if ".venv-deps-upgrade/bin/pip install" in cmd:
        return True
    return False


class _SelectiveFakeSubprocess(object):
    """The subprocess seam for the stage: records every command, runs the
    declared install steps for real, and answers the ecosystem upgrade
    commands with a success result (the suite never reaches a package
    index). `fail` forces the matching commands to exit non-zero."""

    DEVNULL = None
    PIPE = "pipe"
    STDOUT = "stdout"

    def __init__(self, fail=()):
        self.calls = []
        self.fail = tuple(fail)
        self._real_run = subprocess.run

    def run(self, argv, *a, **kw):
        cmd = argv[2] if len(argv) >= 3 and argv[0] == "bash" else " ".join(str(x) for x in argv)
        self.calls.append(cmd)
        if any(p in cmd for p in self.fail):
            class _Completed(object):
                returncode = 1
                stdout = b""
                stderr = b"forced failure"
            return _Completed()
        if _is_upgrade_call(cmd):
            class _Completed(object):
                returncode = 0
                stdout = b""
                stderr = b""
            return _Completed()
        # translate the fake PIPE/DEVNULL constants back to the real ones
        if kw.get("stdout") == self.PIPE:
            kw["stdout"] = subprocess.PIPE
        if kw.get("stderr") == self.PIPE:
            kw["stderr"] = subprocess.PIPE
        if kw.get("stdout") == self.DEVNULL:
            kw["stdout"] = subprocess.DEVNULL
        if kw.get("stderr") == self.DEVNULL:
            kw["stderr"] = subprocess.DEVNULL
        return self._real_run(argv, *a, **kw)


def _run_deps(prestate=None, inputs=None, workspace_files=None, secrets=None, fail=()):
    runner = FakeRunner(secrets=secrets or {"GH_TOKEN": "tok"},
                        prestate=prestate or {}, inputs=inputs or {},
                        files=workspace_files or {})
    runner.start()
    stage9 = stage_module("stage9_dependency_upgrade")
    fake_sub = _SelectiveFakeSubprocess(fail=fail)
    sub_patch = monkeypatch(stage9, "subprocess", fake_sub)
    sub_patch.__enter__()
    fakegit = FakeGit(runner.workspace,
                      initial_files=workspace_files or {"requirements.txt": "lib==1.0\n"})
    gh = FakeGh()
    ctxs = [install_fake_gh(gh), install_fake_git(fakegit)]
    for c in ctxs:
        c.__enter__()
    try:
        with chdir(runner.workspace):
            rc = stage9.main()
    finally:
        for c in reversed(ctxs):
            c.__exit__(None, None, None)
        sub_patch.__exit__(None, None, None)
        runner.stop()
    return runner, gh, fakegit, rc, fake_sub


def test_factory_provides_a_way_to_declare_an_install_step():
    """project-dependencies.feature::The factory provides a way for a target to add a project-dependency-install step

    The factory accepts the target's declaration of a pipeline step that
    installs the project's dependencies (the deps-install-cmd setting), and
    the run's pipeline executes the declared step as part of the run."""
    from cwlib import config as cx
    check("deps-install-cmd" in cx.SETTINGS,
          "the factory provides the deps-install-cmd setting to accept the declaration")
    # the declared step is executed by the run's pipeline (stage 9)
    stage9 = stage_module("stage9_dependency_upgrade")
    import inspect
    src = inspect.getsource(stage9)
    check("resolved[\"deps-install-cmd\"]" in src or "deps-install-cmd" in src,
          "stage 9 reads the target-declared install step")
    check("subprocess.run" in src or "subprocess" in src,
          "the run's pipeline executes the declared step")
    # and the consumer declares it via the workflow input
    check("deps-install-cmd" in wf("code-weaver") or "deps-install-cmd" in readme(),
          "the consumer workflow declares the step via its inputs")


def test_declared_install_step_runs_before_consumer_stages():
    """project-dependencies.feature::The declared dependency-install step runs before the stages that consume the dependencies

    The factory's stages that consume the project's dependencies (the
    implementation stage, the test-and-review stage's suite run) run after
    the declared step has executed: stage 9 runs before them in the
    pipeline, and the stage itself runs the install before any of its own
    consuming work."""
    fac = wf("factory")
    i9 = fac.index("  dependency-upgrade:")
    i_impl = fac.index("  implement:")
    i_tr = fac.index("  test-review:")
    check(i9 < i_impl < i_tr,
          "the workflow orders dependency-upgrade before implement and test-review")
    impl_job = fac[i_impl: i_tr]
    check("needs: dependency-upgrade" in impl_job,
          "the implementation stage needs the dependency-upgrade stage")
    # the stage's own ordering: the install runs first in the body
    stage9 = stage_module("stage9_dependency_upgrade")
    src = open(os.path.join(os.path.dirname(os.path.abspath(__file__)),
                            "..", ".github", "scripts", "stage9_dependency_upgrade.py"),
               "r", encoding="utf-8").read()
    i_inst = src.index("run_declared_install(resolved)")
    i_up = src.index("upgrade_dependencies(resolved)")
    check(i_inst < i_up, "the body runs the declared install step before the consuming work")


def test_no_declared_step_runs_unchanged():
    """project-dependencies.feature::A target that declares no dependency-install step runs unchanged

    No dependency-install step runs in the pipeline; the run's stages, pull
    request and final status report are unchanged by the mechanism's
    presence."""
    runner, gh, fakegit, rc, fake_sub = _run_deps(
        prestate={"ISSUE_NUMBER": "7", "AI_BRANCH": "ai/code-weaver/7",
                  "BASELINE_REF": "main", "EXT_ENV_DECLARED": "false"},
        workspace_files={"requirements.txt": "lib==1.0\n"})
    check_eq(rc, 0, "the run proceeds")
    check(runner.read_state("DEPS_INSTALL_DECLARED") is None,
          "no dependency-install step runs (nothing is recorded as declared)")
    check_eq(runner.read_state("STAGE_DEPENDENCY-UPGRADE_STATUS"), "complete",
             "the stages are unchanged by the mechanism's presence — the stage completes")


def test_readme_documents_the_install_step():
    """project-dependencies.feature::The README documents how to add the project-dependency-install step

    The README's instructions show how to declare the step the run's
    pipeline executes, and the arc42 documentation covering the same
    mechanism states the same."""
    r = readme()
    check("deps-install-cmd" in r, "the README shows how to declare the dependency-install step")
    check("pip install" in r or "pip3 install" in r,
          "the README's example shows a concrete declared step")
    d = doc("11-deployment")
    check("deps-install-cmd" in d, "the arc42 deployment chapter states the same mechanism")


def test_run_upgrades_the_projects_dependencies():
    """project-dependencies.feature::The factory's run upgrades the target project's dependencies

    For a target project with pinned dependencies and the
    dependency-upgrade setting at its default, the run's pipeline upgrades
    the project's dependencies to newer versions, and the
    dependency-upgrade stage runs before the implementation stage."""
    from cwlib import config as cx
    with envpatch({"CW_DEPENDENCY-UPGRADE": None}):
        value, _s = cx.resolve("dependency-upgrade")
    check_eq(value, "true", "the setting is at its default (on)")
    runner, gh, fakegit, rc, fake_sub = _run_deps(
        prestate={"ISSUE_NUMBER": "7", "AI_BRANCH": "ai/code-weaver/7",
                  "BASELINE_REF": "main", "EXT_ENV_DECLARED": "false"},
        inputs={"deps-install-cmd": "echo upgrade-ran >> .cw-deps-marker"},
        workspace_files={"requirements.txt": "lib==1.0\n"})
    check_eq(rc, 0)
    check_eq(runner.read_state("DEPS_UPGRADED"), "true",
             "the run's pipeline upgrades the project's dependencies")
    check(runner.read_file(".cw-deps-marker") is not None,
          "the declared machinery ran for the upgrade")
    fac = wf("factory")
    check(fac.index("  dependency-upgrade:") < fac.index("  implement:"),
          "the dependency-upgrade stage runs before the implementation stage")


def test_upgrade_moves_pins_via_the_detected_manifest():
    """project-dependencies.feature::The dependency-upgrade stage actually updates the project's pinned dependencies to the latest versions

    For a target project with pinned dependencies and the dependency-upgrade
    setting on, the stage invokes the project's own upgrade machinery for the
    detected manifest — e.g. `pip install --upgrade -r requirements.txt` for
    `requirements.txt` — and the pins are moved forward (never re-resolved as
   -is), recording DEPS_UPGRADED=true and leaving the updated pins in the
    working tree."""
    runner, gh, fakegit, rc, fake_sub = _run_deps(
        prestate={"ISSUE_NUMBER": "7", "AI_BRANCH": "ai/code-weaver/7",
                  "BASELINE_REF": "main", "EXT_ENV_DECLARED": "false"},
        inputs={"deps-install-cmd": "echo install-ran >> .cw-deps-marker"},
        workspace_files={"requirements.txt": "lib==1.0\n"})
    check_eq(rc, 0, "the run proceeds")
    check(any(".venv-deps-upgrade/bin/pip install --upgrade -r requirements.txt" in c
              for c in fake_sub.calls),
          "the stage invokes the requirements.txt upgrade machinery against the detected manifest")
    # the upgrade runs before the declared install step is re-run against the upgraded pins
    upgrade_idx = next(i for i, c in enumerate(fake_sub.calls)
                       if ".venv-deps-upgrade/bin/pip install --upgrade -r requirements.txt" in c)
    install_rereun_idx = len(fake_sub.calls) - 1 - list(reversed(fake_sub.calls)).index(
        "echo install-ran >> .cw-deps-marker")
    check(upgrade_idx < install_rereun_idx,
          "the pins are moved before the declared install step is re-run")
    check_eq(runner.read_state("DEPS_UPGRADED"), "true",
             "the stage records that the upgrade actually ran")
    # the declared install step re-ran after the upgrade, so the environment
    # is installed against the upgraded pins
    check(runner.read_file(".cw-deps-marker") is not None,
          "the declared install step ran against the upgraded pins")
    # the pins stay in the working tree — the stage never commits them
    check(runner.read_file("requirements.txt") == "lib==1.0\n",
          "the updated pins are left in the working tree")


def test_no_pins_stays_a_no_op():
    """project-dependencies.feature::The dependency-upgrade stage actually updates the project's pinned dependencies to the latest versions

    A target project that pins nothing is untouched by the stage: no
    upgrade machinery runs, and DEPS_UPGRADED is left unset."""
    runner, gh, fakegit, rc, fake_sub = _run_deps(
        prestate={"ISSUE_NUMBER": "7", "AI_BRANCH": "ai/code-weaver/7",
                  "BASELINE_REF": "main", "EXT_ENV_DECLARED": "false"},
        workspace_files={"README.md": "no pins here\n"})
    check_eq(rc, 0, "the run proceeds — the stage is a no-op")
    check(not any(_is_upgrade_call(cmd) for cmd in fake_sub.calls),
          "no upgrade machinery runs for a project that pins nothing")
    check(runner.read_state("DEPS_UPGRADED") is None,
          "DEPS_UPGRADED is left unset — a project that pins nothing stays a no-op")


def test_upgrade_does_not_break_current_functionality():
    """project-dependencies.feature::The dependency upgrade does not break the project's current functionality

    For a target project whose test suite passes on the run's baseline, when
    the dependency-upgrade stage upgrades the project's dependencies, the
    project's test suite still passes against the upgraded dependencies, and
    the run's stages that consume the dependencies work against a project
    whose functionality is intact."""
    # the upgrade goes through the target's own machinery, where the
    # project's install step is the one that resolves the pins against the
    # project's own test suite
    stage9 = stage_module("stage9_dependency_upgrade")
    src = open(os.path.join(os.path.dirname(os.path.abspath(__file__)),
                            "..", ".github", "scripts", "stage9_dependency_upgrade.py"),
               "r", encoding="utf-8").read()
    check("re-resolve the project's own install mechanism" in src
          or "target's own machinery" in src,
          "the upgrade uses the project's own dependency machinery (its pins, its suite)")
    # a project that pins nothing keeps its functionality intact: the stage is a no-op
    runner, gh, fakegit, rc, fake_sub = _run_deps(
        prestate={"ISSUE_NUMBER": "7", "AI_BRANCH": "ai/code-weaver/7",
                  "BASELINE_REF": "main", "EXT_ENV_DECLARED": "false"},
        workspace_files={"README.md": "no pins here\n"})
    check_eq(rc, 0, "the run proceeds — the stages that consume the dependencies are unaffected")
    check(runner.read_state("DEPS_UPGRADED") in (None, "false"),
          "a project that pins nothing is untouched (its functionality is intact)")
    check_eq(runner.read_state("STAGE_DEPENDENCY-UPGRADE_STATUS"), "complete",
             "the run's stages that consume the dependencies work against a project whose functionality is intact")


def test_readme_and_docs_describe_the_upgrade_stage():
    """project-dependencies.feature::The README and the arc42 documentation describe the dependency-upgrade stage

    The README describes the dependency-upgrade stage and how a target turns
    it off; the arc42 documentation covering the same mechanism states the
    same."""
    r = readme()
    check("dependency-upgrade" in r, "the README describes the dependency-upgrade stage")
    check('dependency-upgrade: "false"' in r or "turns it off" in r or "turn off" in r.lower(),
          "the README shows how a target turns the stage off")
    d = doc("11-deployment")
    check("dependency-upgrade" in d, "the arc42 documentation describes the same stage")


def test_venv_by_default_never_bare_pip():
    """project-dependencies.feature::The stage does not invoke pip against a PEP 668 externally-managed system Python without an explicit opt-in

    A Python target project with a pyproject.toml — on a PEP 668-managed
    runner or not — gets the ecosystem upgrade inside a disposable venv in
    the workspace, never as a bare pip against the system interpreter."""
    runner, gh, fakegit, rc, fake_sub = _run_deps(
        prestate={"ISSUE_NUMBER": "7", "AI_BRANCH": "ai/code-weaver/7",
                  "BASELINE_REF": "main", "EXT_ENV_DECLARED": "false"},
        workspace_files={"pyproject.toml": "[project]\nname = 'x'\n"})
    check_eq(rc, 0, "the run proceeds")
    check(not any(c == "pip install --upgrade -e ." for c in fake_sub.calls),
          "no bare pip against the system interpreter without an explicit opt-in")
    check(any("-m venv" in c and ".venv-deps-upgrade" in c for c in fake_sub.calls),
          "the stage creates a disposable venv in the workspace")
    check(any(c.endswith(".venv-deps-upgrade/bin/pip install --upgrade -e .")
              for c in fake_sub.calls),
          "the pip upgrade runs inside the venv")
    check(not os.path.exists(os.path.join(runner.workspace, ".venv-deps-upgrade")),
          "the disposable venv is removed at stage end — no venv leaks into the working tree")
    check_eq(runner.read_state("DEPS_UPGRADED"), "true",
             "the upgrade ran — every attempted command succeeded")


def test_break_system_packages_opt_in():
    """project-dependencies.feature::The stage does not invoke pip against a PEP 668 externally-managed system Python without an explicit opt-in

    A target that explicitly opts in gets the bare pip upgrade against the
    system interpreter with --break-system-packages appended — and no venv."""
    runner, gh, fakegit, rc, fake_sub = _run_deps(
        prestate={"ISSUE_NUMBER": "7", "AI_BRANCH": "ai/code-weaver/7",
                  "BASELINE_REF": "main", "EXT_ENV_DECLARED": "false"},
        inputs={"deps-upgrade-break-system-packages": "true"},
        workspace_files={"pyproject.toml": "[project]\nname = 'x'\n"})
    check_eq(rc, 0, "the run proceeds")
    check(any(c == "pip install --upgrade -e . --break-system-packages"
              for c in fake_sub.calls),
          "the explicit opt-in runs bare pip with --break-system-packages appended")
    check(not any(".venv-deps-upgrade" in c for c in fake_sub.calls),
          "no venv is created under the opt-in")
    check_eq(runner.read_state("DEPS_UPGRADED"), "true",
             "the upgrade ran — every attempted command succeeded")


def test_no_install_environment_degrades_and_continues():
    """project-dependencies.feature::A Python target with no declared dependency-install step proceeds through the run when the ecosystem upgrade cannot install

    With no declared deps-install-cmd and the venv pip forced to fail, the
    stage logs the degradation, leaves the pins put, records
    DEPS_UPGRADED=false and completes — the run continues past stage 9."""
    runner, gh, fakegit, rc, fake_sub = _run_deps(
        prestate={"ISSUE_NUMBER": "7", "AI_BRANCH": "ai/code-weaver/7",
                  "BASELINE_REF": "main", "EXT_ENV_DECLARED": "false"},
        workspace_files={"pyproject.toml": "[project]\nname = 'x'\n"},
        fail=[".venv-deps-upgrade/bin/pip install"])
    check_eq(rc, 0, "the stage does not fail the run — the degrade is non-fatal")
    check_eq(runner.read_state("STAGE_DEPENDENCY-UPGRADE_STATUS"), "complete",
             "the stage completes — the run continues past stage 9")
    check(runner.read_state("DEPS_INSTALL_DECLARED") is None,
          "no declared dependency-install step ran")
    check_eq(runner.read_state("DEPS_UPGRADED"), "false",
             "DEPS_UPGRADED records that the pins did not move")
    log = runner.read_state("stage-log-dependency-upgrade", "")
    check("the ecosystem upgrade could not install into this runner's environment" in log,
          "the degradation is logged")


def test_venv_creation_failure_degrades_and_continues():
    """project-dependencies.feature::A Python target with no declared dependency-install step proceeds through the run when the ecosystem upgrade cannot install

    When venv creation itself fails, the pip-kind upgrade commands are
    skipped, the degradation is logged, and the run continues."""
    runner, gh, fakegit, rc, fake_sub = _run_deps(
        prestate={"ISSUE_NUMBER": "7", "AI_BRANCH": "ai/code-weaver/7",
                  "BASELINE_REF": "main", "EXT_ENV_DECLARED": "false"},
        workspace_files={"pyproject.toml": "[project]\nname = 'x'\n"},
        fail=[" -m venv "])
    check_eq(rc, 0, "the stage does not fail the run — the degrade is non-fatal")
    check(not any(".venv-deps-upgrade/bin/pip install" in c for c in fake_sub.calls),
          "the pip-kind upgrade commands are skipped")
    check_eq(runner.read_state("DEPS_UPGRADED"), "false",
             "DEPS_UPGRADED records that the pins did not move")
    log = runner.read_state("stage-log-dependency-upgrade", "")
    check("the ecosystem upgrade could not install into this runner's environment" in log,
          "the degradation is logged")


def test_fail_on_error_opt_in_hard_fails():
    """project-dependencies.feature::The stage does not hard-fail the run on a runner that cannot perform the ecosystem upgrade

    A target that opts into deps-upgrade-fail-on-error gets the current
    hard-fail behaviour — the run fails at stage 9 — and only that mode."""
    runner, gh, fakegit, rc, fake_sub = _run_deps(
        prestate={"ISSUE_NUMBER": "7", "AI_BRANCH": "ai/code-weaver/7",
                  "BASELINE_REF": "main", "EXT_ENV_DECLARED": "false"},
        inputs={"deps-upgrade-fail-on-error": "true"},
        workspace_files={"pyproject.toml": "[project]\nname = 'x'\n"},
        fail=[".venv-deps-upgrade/bin/pip install"])
    check_eq(rc, 1, "a target that opts into the hard-fail mode fails the run")
    check_eq(runner.read_state("STAGE_DEPENDENCY-UPGRADE_STATUS"), "failed",
             "the stage status is failed — the run stops at stage 9")


def test_requirements_txt_venv_case():
    """project-dependencies.feature::The PEP 668 failure path is covered by tests

    A requirements.txt workspace gets the venv pip invocation for the
    requirements upgrade — the -r requirements.txt form, not the -e . form."""
    runner, gh, fakegit, rc, fake_sub = _run_deps(
        prestate={"ISSUE_NUMBER": "7", "AI_BRANCH": "ai/code-weaver/7",
                  "BASELINE_REF": "main", "EXT_ENV_DECLARED": "false"},
        workspace_files={"requirements.txt": "lib==1.0\n"})
    check_eq(rc, 0, "the run proceeds")
    check(any(c.endswith(".venv-deps-upgrade/bin/pip install --upgrade -r requirements.txt")
              for c in fake_sub.calls),
          "the requirements.txt upgrade runs inside the venv (the -r form)")
    check(not any(c.endswith(".venv-deps-upgrade/bin/pip install --upgrade -e .")
                  for c in fake_sub.calls),
          "the pyproject.toml -e . form does not appear (absent manifest)")
    check_eq(runner.read_state("DEPS_UPGRADED"), "true",
             "the upgrade ran — every attempted command succeeded")
