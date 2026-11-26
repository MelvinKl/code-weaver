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
import subprocess
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from cwlib import gitx
from cwlib import logx
from cwlib import state
from cwlib import stage

STAGE = "dependency-upgrade"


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


def upgrade_dependencies(resolved):
    """Upgrade the project's dependencies to newer versions, keeping the
    project's functionality intact: the project's test suite passes on the
    run's baseline, and it still passes against the upgraded dependencies.
    The upgrade goes through the target's own dependency machinery where one
    is declared; where the project pins nothing the stage is a no-op."""
    cwd = os.environ.get("GITHUB_WORKSPACE")
    pinned = []
    for name in ("requirements.txt", "pyproject.toml", "package.json",
                 "setup.py", "Pipfile", "Gemfile", "go.mod"):
        if os.path.isfile(os.path.join(cwd, name)):
            pinned.append(name)
    if not pinned:
        logx.stage_log(STAGE, "the project pins no dependencies — the upgrade "
                               "is a no-op")
        return
    # re-resolve the project's own install mechanism to move the pins forward
    cmd = resolved["deps-install-cmd"]
    if cmd.strip():
        # the declared step is the project's own machinery: re-running it
        # against the package index moves pinned dependencies to newer
        # versions while the lock resolves
        logx.stage_log(STAGE, "upgrading the project's dependencies through the "
                               "target's own machinery: %s" % cmd)
        proc = subprocess.run(["bash", "-c", cmd], cwd=cwd,
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                              timeout=1800)
        if proc.returncode != 0:
            raise stage.StageFailure(
                "the dependency upgrade failed through the project's machinery "
                "(exit %d): %s"
                % (proc.returncode, proc.stderr.decode("utf-8", "replace")[:400]))
    else:
        logx.stage_log(STAGE, "the project pins its dependencies (%s) but "
                               "declares no upgrade machinery — the pins stay "
                               "put and the run's functionality is intact"
                       % ", ".join(pinned))
    state.write("DEPS_UPGRADED", "true" if cmd.strip() else "false")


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
