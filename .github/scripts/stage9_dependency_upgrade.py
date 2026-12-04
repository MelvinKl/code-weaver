#!/usr/bin/env python3
"""Factory stage 9 — dependency-upgrade: the run upgrades the target
project's dependencies to newer versions — default on, configurable off
through the consumer workflow (like max-loops), without breaking the
project's current functionality. The stage runs before the implementation
stage, and the stages that consume the project's dependencies — the
implementation stage and the test-and-review stage's suite run — work
against a project whose functionality is intact.

The factory's pipeline installs pi itself (stage 2), but it carries no step
that installs the TARGET PROJECT's own dependencies unless the target
declares one: the factory provides a way for a target to add a
project-dependency-install step (the deps-install-cmd input), and the run's
pipeline executes the declared step as part of the run, before the stages
that consume the dependencies. A target that declares no dependency-install
step runs unchanged.
"""
import os
import shutil
import subprocess
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from cwlib import gitx
from cwlib import logx
from cwlib import state
from cwlib import stage

STAGE = "dependency-upgrade"

# the disposable venv the pip-kind ecosystem upgrade installs into; it is
# removed at stage end so no venv directory leaks into the working tree
VENV_DIR_NAME = ".venv-deps-upgrade"


def run_declared_install(resolved):
    """Execute the target-declared project-dependency-install step, if the
    target declares one. A target that declares no step runs unchanged — no
    dependency-install step runs in the pipeline."""
    cmd = resolved["deps-install-cmd"]
    if not cmd.strip():
        logx.stage_log(STAGE, "the target declares no dependency-install step — "
                               "the run is unchanged by the mechanism's presence")
        return
    logx.stage_log(STAGE, "running the target-declared dependency-install step: %s"
                   % cmd)
    proc = subprocess.run(["bash", "-c", cmd],
                          cwd=os.environ.get("GITHUB_WORKSPACE"),
                          stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=1800)
    if proc.returncode != 0:
        raise stage.StageFailure(
            "the target-declared dependency-install step failed (exit %d): %s"
            % (proc.returncode, proc.stderr.decode("utf-8", "replace")[:400]))
    state.write("DEPS_INSTALL_DECLARED", "true")


def _upgrade_commands(cwd):
    """The ecosystem upgrade command per detected pin manifest, tagged by
    ecosystem ("pip" for the requirements.txt/pyproject.toml/setup.py
    manifests, "other" for every other ecosystem), each in the workspace.
    Each entry is (manifest, shell command, ecosystem). Returns [] where
    the project pins nothing."""
    cwd_exists = lambda name: os.path.isfile(os.path.join(cwd, name))
    cmds = []
    if cwd_exists("requirements.txt"):
        cmds.append(("requirements.txt",
                     "pip install --upgrade -r requirements.txt", "pip"))
    if cwd_exists("pyproject.toml") or cwd_exists("setup.py"):
        cmds.append(("pyproject.toml/setup.py",
                     "pip install --upgrade -e .", "pip"))
    if cwd_exists("package.json"):
        if cwd_exists("yarn.lock"):
            cmds.append(("package.json", "yarn upgrade", "other"))
        elif cwd_exists("pnpm-lock.yaml"):
            cmds.append(("package.json", "pnpm update", "other"))
        else:
            cmds.append(("package.json", "npm update", "other"))
    if cwd_exists("go.mod"):
        cmds.append(("go.mod", "go get -u ./... && go mod tidy", "other"))
    if cwd_exists("Gemfile"):
        cmds.append(("Gemfile", "bundle update", "other"))
    if cwd_exists("Pipfile"):
        cmds.append(("Pipfile", "pipenv update", "other"))
    return cmds


def _truthy(value):
    return str(value).strip().lower() in ("true", "1", "yes", "on")


def upgrade_dependencies(resolved):
    """Upgrade the project's pinned dependencies to the latest versions
    available, moving the pins through the target's own machinery per
    detected manifest (pip/npm/go/bundle/pipenv/...). The
    updated pin files are left in the working tree for the stages that
    consume them; the run's functionality is verified later by the
    test-and-review stage, never here. A project that pins nothing stays
    a no-op.

    The pip-kind upgrade runs inside a disposable venv created in the
    workspace — never a bare pip against the (possibly PEP 668
    externally-managed) system interpreter — unless the target explicitly
    opted into the bare-pip escape hatch (deps-upgrade-break-system-packages).
    An ecosystem upgrade that cannot install is logged and tolerated by
    default; the run continues to the next steps — only a target that
    explicitly opted into deps-upgrade-fail-on-error gets a hard failure."""
    cwd = os.environ.get("GITHUB_WORKSPACE")
    upgrades = _upgrade_commands(cwd)
    if not upgrades:
        logx.stage_log(STAGE, "the project pins no dependencies — the upgrade "
                               "is a no-op")
        return
    break_system_packages = _truthy(resolved.get("deps-upgrade-break-system-packages"))
    fail_on_error = _truthy(resolved.get("deps-upgrade-fail-on-error"))

    pip_cmds = [c for c in upgrades if c[2] == "pip"]
    venv_dir = None
    venv_created = False
    if pip_cmds and not break_system_packages:
        venv_dir = os.path.join(cwd, VENV_DIR_NAME)
        try:
            proc = subprocess.run([sys.executable, "-m", "venv", venv_dir],
                                  cwd=cwd,
                                  stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                  timeout=1800)
            venv_created = proc.returncode == 0
        except Exception as e:
            venv_created = False
            logx.stage_log(STAGE, "venv creation failed: %s" % e)
        if not venv_created:
            logx.stage_log(STAGE, "the ecosystem upgrade could not install into "
                                   "this runner's environment — the pins are left put "
                                   "(venv creation failed; the pip-kind upgrade is skipped)")

    all_ok = True
    try:
        for manifest, cmd, ecosystem in upgrades:
            if ecosystem == "pip":
                if break_system_packages:
                    # the explicit escape hatch: bare pip against the
                    # system interpreter, with --break-system-packages appended
                    final_cmd = "%s --break-system-packages" % cmd
                elif not venv_created:
                    # the pip-kind command cannot install here — skip it
                    all_ok = False
                    continue
                else:
                    venv_pip = os.path.join(venv_dir, "bin", "pip")
                    final_cmd = "%s %s" % (venv_pip, cmd.split("pip ", 1)[1].strip())
            else:
                final_cmd = cmd
            logx.stage_log(STAGE, "upgrading %s through the project's own "
                                   "dependency machinery: %s" % (manifest, final_cmd))
            proc = subprocess.run(["bash", "-c", final_cmd], cwd=cwd,
                                  stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                  timeout=1800)
            if proc.returncode != 0:
                if fail_on_error:
                    raise stage.StageFailure(
                        "the dependency upgrade failed for %s (exit %d): %s"
                        % (manifest, proc.returncode,
                           proc.stderr.decode("utf-8", "replace")[:400]))
                all_ok = False
                logx.stage_log(STAGE, "the ecosystem upgrade could not install into "
                                       "this runner's environment — the pins are left put "
                                       "(%s failed with exit %d: %s)"
                               % (manifest, proc.returncode,
                                  proc.stderr.decode("utf-8", "replace")[:400]))
                continue
    finally:
        if venv_dir is not None and os.path.isdir(venv_dir):
            shutil.rmtree(venv_dir, ignore_errors=True)

    # re-run the target-declared install step so the environment is
    # installed against the upgraded pins
    if resolved["deps-install-cmd"].strip():
        logx.stage_log(STAGE, "re-running the target-declared dependency-install "
                               "step against the upgraded pins")
        run_declared_install(resolved)
    else:
        logx.stage_log(STAGE, "the project pins its dependencies but declares no "
                               "dependency-install step — the upgraded pins are "
                               "left in the working tree")
    state.write("DEPS_UPGRADED", "true" if all_ok else "false")


def body(resolved):
    if resolved["dependency-upgrade"].lower() not in ("true", "1", "yes", "on"):
        stage.finish(STAGE, "skipped", "the dependency-upgrade setting is off — "
                                       "the run's pipeline runs without the "
                                       "dependency-upgrade stage")
        return
    state.record_stage_tip(STAGE)
    run_declared_install(resolved)
    upgrade_dependencies(resolved)
    stage.finish(STAGE, "complete")


def main():
    try:
        stage.run_stage(STAGE, body)
    except stage.StageFailure as e:
        print("dependency-upgrade stage failed: %s" % e)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
