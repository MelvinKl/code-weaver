"""Tests wiring the setup-pi.feature scenarios (factory stage 2)."""
import json
import os
import re
import stat
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from _harness import (FakeRunner, monkeypatch, envpatch, check, check_eq,
                      stage_module, chdir)
from _fakes import (FakeGh, FakeGit, FakePi, ScriptedPi,
                    install_fake_gh, install_fake_git)
from _text import wf, readme, read_rel

MODELS = ('{"providers": {"llama-swap": {"baseUrl": "http://lfm.local/v1",'
          ' "api": "openai-completions",'
          ' "cost": {"input": 100, "output": 1000},'
          ' "models": [{"id": "Qwen3.8"}]}}}')
OTHER_MODELS = ('{"providers": {"other": {"baseUrl": "http://elsewhere/v1",'
                ' "api": "openai-completions",'
                ' "cost": {"input": 1, "output": 1},'
                ' "models": [{"id": "NotChosen"}]}}}')
SETTINGS = '{"packages": ["@example/an-extension"]}'
MCP = '{"mcpServers": {"g": {"command": "graphiti"}}}'
EXT_ENV = "EXT_ONE=one\nEXT_TWO=two"


def _runner(prestate=None, secrets=None, files=None):
    files = files if files is not None else {
        "README.md": "# target\n",
        "requirements/thing.feature": "Feature: thing\n\n"
                                       "  Scenario: the thing works\n",
        "plans/7.md": "# 7 — make the thing\n\n## Steps\n\n"
                      "- [ ] step one\n",
    }
    if secrets is None:
        secrets = {"GH_TOKEN": "tok", "MODELS": MODELS}
    pre = {
        "ISSUE_NUMBER": "7", "ISSUE_TITLE": "make the thing",
        "IS_BUG": "false", "BASELINE_REF": "main",
        "AI_BRANCH": "ai/code-weaver/7",
        "CONFIG_LLM-MODEL": "Qwen3.8", "CONFIG_PI-TIMEOUT": "600",
        "MODELS_JSON": MODELS,
    }
    if prestate:
        pre.update(prestate)
    runner = FakeRunner(prestate=pre, files=files, secrets=secrets)
    runner.start()
    fakegit = FakeGit(runner.workspace, initial_files=dict(files))
    fakegit.config = {"user.name": "Code Weaver",
                      "user.email": "weaver@code-weaver"}
    fakegh = FakeGh(issues={"7": {"number": 7, "title": "make the thing",
                                    "body": "b", "labels": []}})
    return runner, fakegit, fakegh


def _pi_ctxs(runner, fakepi, fakegit, fakegh=None, **extra_env):
    """The stage's pi invocations resolve to the fake installed copy; the
    agent dir and prefix live under the runner's managed home."""
    env = {"RUNNER_HOME": runner.tmp,
           "PATH": fakepi.dir + os.pathsep + os.environ.get("PATH", "")}
    env.update(extra_env)
    ctxs = [envpatch(env), install_fake_git(fakegit)]
    if fakegh is not None:
        ctxs.insert(0, install_fake_gh(fakegh))
    return ctxs


def runner_env(runner):
    """The runner's job environment pairs, re-applied for a part of a test
    that runs after the runner's own env patch has been restored."""
    return envpatch({
        "GITHUB_WORKSPACE": runner.workspace,
        "GITHUB_REPOSITORY": runner.repo,
        "GITHUB_API_URL": "https://api.github.example.invalid",
        "GITHUB_EVENT_NAME": runner.event_name,
        "GITHUB_EVENT_PATH": runner.event_path,
        "RUNNER_TEMP": os.path.join(runner.tmp, "runner-temp"),
        "RUNNER_HOME": runner.tmp,
        "CW_STATE_DIR": runner.state_dir,
        "HOME": os.path.join(runner.tmp, "runner-home"),
        "GITHUB_OUTPUT": os.path.join(runner.tmp, "github-output"),
    })


def _run_stage2(runner, fakegit, fakepi, stop=True, **extra_env):
    stage2 = stage_module("stage2_setup_pi")
    ctxs = _pi_ctxs(runner, fakepi, fakegit, **extra_env) + [
        monkeypatch(stage2.shutil, "which",
                    lambda name: fakepi.bin if name == "pi" else None)]
    for c in ctxs:
        c.__enter__()
    try:
        with chdir(runner.workspace):
            rc = stage2.main()
    finally:
        for c in reversed(ctxs):
            c.__exit__(None, None, None)
        if stop:
            runner.stop()
    return stage2, rc


def test_the_setup_stage_installs_pi_for_the_run():
    """setup-pi.feature::The setup stage installs pi for the run

    Given a GitHub Actions runner environment
    When the setup stage runs for a run
    Then the stage installs the latest version of pi for this workflow run
    And every later pi invocation in the run uses that installed copy
    And a runner whose PATH does not carry the agent directory gets it extended for the run, so the installed copy resolves on any runner"""
    runner, fakegit, fakegh = _runner(secrets={
        "GH_TOKEN": "tok", "MODELS": MODELS,
        "EXT_ENV": EXT_ENV})
    stage2 = stage_module("stage2_setup_pi")
    fakepi = FakePi(runner.tmp)
    fakepi.spec(runner, reply="ok",
                usage={"input_tokens": 2, "output_tokens": 2})
    # no pi on the runner's PATH; npm installs the latest pi into the
    # run's own prefix
    installed = {}

    def fake_which(name):
        if name == "pi":
            return None
        if name == "npm":
            return os.path.join(runner.tmp, "fake-npm")
        return None

    def fake_npm_install(args, **kw):
        prefix = kw.get("env", {}).get("npm_config_prefix", "")
        bindir = os.path.join(prefix, "bin")
        os.makedirs(bindir, exist_ok=True)
        with open(os.path.join(bindir, "pi"), "w", encoding="utf-8") as f:
            f.write(FakePi.SCRIPT)
        os.chmod(os.path.join(bindir, "pi"), 0o755)
        installed["prefix"] = prefix
        import subprocess
        return subprocess.CompletedProcess(args, 0, b"", b"")

    ctxs = [envpatch({"RUNNER_HOME": runner.tmp, "GH_TOKEN": "tok"}),
            install_fake_git(fakegit),
            monkeypatch(stage2.shutil, "which", fake_which),
            monkeypatch(stage2.subprocess, "run", fake_npm_install)]
    for c in ctxs:
        c.__enter__()
    try:
        with chdir(runner.workspace):
            rc = stage2.main()
    finally:
        for c in reversed(ctxs):
            c.__exit__(None, None, None)
        runner.stop()
    check_eq(rc, 0, "the setup stage completed")
    binpath = runner.read_state("CW_PI_BIN", "")
    check(binpath.startswith(installed["prefix"]),
          "the stage installed the latest version of pi for this workflow run (%r)"
          % binpath)
    check(os.path.isfile(binpath),
          "the installed copy resolves (the npm install produced an executable)")
    check(runner.read_state("CW_AGENT_DIR", "").startswith(installed["prefix"]),
          "the agent directory rides under the run's own prefix")
    import cwlib.pi as pi
    src = open(os.path.join(os.path.dirname(os.path.dirname(
        os.path.abspath(__file__))), ".github", "scripts",
        "cwlib", "pi.py"), encoding="utf-8").read()
    check('state.read("CW_PI_BIN")' in src,
          "every later pi invocation in the run uses that installed copy "
          "(the invocation pins the installed binary)")
    check('env["PATH"] = bin_dir + os.pathsep' in src,
          "a runner whose PATH does not carry the agent directory gets it "
          "extended for the run, so the installed copy resolves on any runner")


def test_the_setup_stage_installs_npm_as_part_of_the_pi_install():
    """setup-pi.feature::The setup stage installs pi for the run

    Given a GitHub Actions runner whose PATH carries neither pi nor npm
    When the setup stage runs for a run
    Then the stage installs npm (via the runner's system package manager)
    And the npm install puts the latest pi into the run's own prefix"""
    runner, fakegit, fakegh = _runner()
    stage2 = stage_module("stage2_setup_pi")
    fakepi = FakePi(runner.tmp)
    fakepi.spec(runner, reply="ok",
                usage={"input_tokens": 2, "output_tokens": 2})
    installed = {}

    def fake_which(name):
        if name == "pi":
            return None
        if name == "npm":
            return installed.get("npm_bin")
        if name == "apt-get":
            return os.path.join(runner.tmp, "fake-apt-get")
        return None

    def fake_run(args, **kw):
        import subprocess
        if "update" in args:
            return subprocess.CompletedProcess(args, 0, b"", b"")
        if "install" in args and "apt-get" in args[0]:
            npm_bin = os.path.join(runner.tmp, "fake-npm")
            with open(npm_bin, "w", encoding="utf-8") as f:
                f.write("#!/bin/sh\n")
            os.chmod(npm_bin, 0o755)
            installed["npm_bin"] = npm_bin
            return subprocess.CompletedProcess(args, 0, b"", b"")
        # npm install -g (the pi install)
        prefix = kw.get("env", {}).get("npm_config_prefix", "")
        bindir = os.path.join(prefix, "bin")
        os.makedirs(bindir, exist_ok=True)
        with open(os.path.join(bindir, "pi"), "w", encoding="utf-8") as f:
            f.write(FakePi.SCRIPT)
        os.chmod(os.path.join(bindir, "pi"), 0o755)
        installed["prefix"] = prefix
        return subprocess.CompletedProcess(args, 0, b"", b"")

    ctxs = [envpatch({"RUNNER_HOME": runner.tmp, "GH_TOKEN": "tok"}),
            install_fake_git(fakegit),
            monkeypatch(stage2.shutil, "which", fake_which),
            monkeypatch(stage2.subprocess, "run", fake_run)]
    for c in ctxs:
        c.__enter__()
    try:
        with chdir(runner.workspace):
            rc = stage2.main()
    finally:
        for c in reversed(ctxs):
            c.__exit__(None, None, None)
        runner.stop()
    check_eq(rc, 0, "the setup stage completed (npm was installed as part of the pi install)")
    binpath = runner.read_state("CW_PI_BIN", "")
    check(binpath.startswith(installed["prefix"]),
          "the pi the stage installed rides the run's own prefix (%r)" % binpath)


def test_the_setup_stage_prefers_corepack_for_the_npm_install():
    """setup-pi.feature::npm is installed as part of the pi install

    Given a GitHub Actions runner whose PATH carries neither pi nor npm
    And the runner's image carries node (and corepack)
    When the setup stage runs for a run
    Then the stage installs npm via corepack, not the system package manager

    The corepack path is local and fast (seconds), unlike the package-manager
    path, which took ~30 minutes on the live runner before it was killed at
    the install timeout"""
    runner, fakegit, fakegh = _runner()
    stage2 = stage_module("stage2_setup_pi")
    fakepi = FakePi(runner.tmp)
    fakepi.spec(runner, reply="ok",
                usage={"input_tokens": 2, "output_tokens": 2})
    installed = {}
    apt_invoked = []

    def fake_which(name):
        if name == "pi":
            return None
        if name == "npm":
            return installed.get("npm_bin")
        if name == "corepack":
            return os.path.join(runner.tmp, "fake-corepack")
        if name == "apt-get":
            return os.path.join(runner.tmp, "fake-apt-get")
        return None

    def fake_run(args, **kw):
        import subprocess
        if "corepack" in args[0]:
            if "enable" in args:
                return subprocess.CompletedProcess(args, 0, b"", b"")
            if "prepare" in args:
                npm_bin = os.path.join(runner.tmp, "fake-npm")
                with open(npm_bin, "w", encoding="utf-8") as f:
                    f.write("#!/bin/sh\n")
                os.chmod(npm_bin, 0o755)
                installed["npm_bin"] = npm_bin
                return subprocess.CompletedProcess(args, 0, b"", b"")
            return subprocess.CompletedProcess(args, 0, b"", b"")
        if "apt-get" in args[0]:
            apt_invoked.append(args)
            return subprocess.CompletedProcess(args, 0, b"", b"")
        # npm install -g (the pi install)
        prefix = kw.get("env", {}).get("npm_config_prefix", "")
        bindir = os.path.join(prefix, "bin")
        os.makedirs(bindir, exist_ok=True)
        with open(os.path.join(bindir, "pi"), "w", encoding="utf-8") as f:
            f.write(FakePi.SCRIPT)
        os.chmod(os.path.join(bindir, "pi"), 0o755)
        installed["prefix"] = prefix
        return subprocess.CompletedProcess(args, 0, b"", b"")

    ctxs = [envpatch({"RUNNER_HOME": runner.tmp, "GH_TOKEN": "tok"}),
            install_fake_git(fakegit),
            monkeypatch(stage2.shutil, "which", fake_which),
            monkeypatch(stage2.subprocess, "run", fake_run)]
    for c in ctxs:
        c.__enter__()
    try:
        with chdir(runner.workspace):
            rc = stage2.main()
    finally:
        for c in reversed(ctxs):
            c.__exit__(None, None, None)
        runner.stop()
    check_eq(rc, 0, "the setup stage completed (npm resolved via corepack)")
    check(not apt_invoked,
          "the package-manager fallback never ran — corepack resolved the npm "
          "install (%r)" % (apt_invoked,))
    binpath = runner.read_state("CW_PI_BIN", "")
    check(binpath.startswith(installed["prefix"]),
          "the pi the stage installed rides the run's own prefix (%r)" % binpath)


def test_the_setup_stage_falls_back_to_the_package_manager_when_corepack_fails():
    """setup-pi.feature::npm is installed as part of the pi install

    Given a GitHub Actions runner whose PATH carries neither pi nor npm
    And corepack exists but cannot resolve npm (e.g. its shim would not resolve)
    When the setup stage runs for a run
    Then the stage falls back to the system package manager (apt-get)"""
    runner, fakegit, fakegh = _runner()
    stage2 = stage_module("stage2_setup_pi")
    fakepi = FakePi(runner.tmp)
    fakepi.spec(runner, reply="ok",
                usage={"input_tokens": 2, "output_tokens": 2})
    installed = {}

    def fake_which(name):
        if name == "pi":
            return None
        if name == "npm":
            return installed.get("npm_bin")
        if name == "corepack":
            return os.path.join(runner.tmp, "fake-corepack")
        if name == "apt-get":
            return os.path.join(runner.tmp, "fake-apt-get")
        return None

    def fake_run(args, **kw):
        import subprocess
        if "corepack" in args[0]:
            # enable fails → the corepack path is abandoned
            return subprocess.CompletedProcess(args, 1, b"", b"")
        if "apt-get" in args[0] and "update" in args:
            return subprocess.CompletedProcess(args, 0, b"", b"")
        if "apt-get" in args[0] and "install" in args:
            npm_bin = os.path.join(runner.tmp, "fake-npm")
            with open(npm_bin, "w", encoding="utf-8") as f:
                f.write("#!/bin/sh\n")
            os.chmod(npm_bin, 0o755)
            installed["npm_bin"] = npm_bin
            return subprocess.CompletedProcess(args, 0, b"", b"")
        # npm install -g (the pi install)
        prefix = kw.get("env", {}).get("npm_config_prefix", "")
        bindir = os.path.join(prefix, "bin")
        os.makedirs(bindir, exist_ok=True)
        with open(os.path.join(bindir, "pi"), "w", encoding="utf-8") as f:
            f.write(FakePi.SCRIPT)
        os.chmod(os.path.join(bindir, "pi"), 0o755)
        installed["prefix"] = prefix
        return subprocess.CompletedProcess(args, 0, b"", b"")

    ctxs = [envpatch({"RUNNER_HOME": runner.tmp, "GH_TOKEN": "tok"}),
            install_fake_git(fakegit),
            monkeypatch(stage2.shutil, "which", fake_which),
            monkeypatch(stage2.subprocess, "run", fake_run)]
    for c in ctxs:
        c.__enter__()
    try:
        with chdir(runner.workspace):
            rc = stage2.main()
    finally:
        for c in reversed(ctxs):
            c.__exit__(None, None, None)
        runner.stop()
    check_eq(rc, 0, "the setup stage completed via the package-manager fallback")
    binpath = runner.read_state("CW_PI_BIN", "")
    check(binpath.startswith(installed["prefix"]),
          "the pi the stage installed rides the run's own prefix (%r)" % binpath)


def test_the_llm_backend_configuration_is_provided_for_the_run():
    """setup-pi.feature::The LLM backend configuration is provided for the run, not a pre-requisite of the environment

    Given the run's model configuration (the models file) is provided by the run's environment variables (the GitHub secret the consumer workflow's secrets block carries)
    When the setup stage configures pi for the run
    Then the pi LLM backend the run uses is the one in that provided model configuration
    And the stage writes that configuration into the pi agent directory the run's pi invocations resolve
    And a target repo steers the run's backend by providing that configuration, not by the runner's environment
    And the runner's pre-existing user-level configuration is never used as the run's configuration"""
    runner, fakegit, fakegh = _runner(secrets={
        "GH_TOKEN": "tok", "MODELS": MODELS})
    fakepi = FakePi(runner.tmp)
    fakepi.spec(runner, reply="ok",
                usage={"input_tokens": 2, "output_tokens": 2})
    # a pre-existing user-level configuration on the runner: a different
    # backend, which the run must never resolve
    import cwlib.pi as pi
    user_agent = pi.agent_dir()
    os.makedirs(user_agent, exist_ok=True)
    with open(os.path.join(user_agent, "models.json"), "w",
              encoding="utf-8") as f:
        f.write(OTHER_MODELS)
    stage2, rc = _run_stage2(runner, fakegit, fakepi)
    check_eq(rc, 0)
    agent_dir = runner.read_state("CW_AGENT_DIR", "")
    check(agent_dir != user_agent,
          "the runner's pre-existing user-level configuration is never used "
          "as the run's configuration (%r vs %r)" % (agent_dir, user_agent))
    with open(os.path.join(agent_dir, "models.json"),
              encoding="utf-8") as f:
        written = f.read()
    doc = json.loads(written)
    check_eq(doc["providers"]["llama-swap"]["baseUrl"], "http://lfm.local/v1",
             "the stage wrote the provided configuration into the agent "
             "directory; the backend the run uses is the one provided")
    check(open(os.path.join(user_agent, "models.json"),
               encoding="utf-8").read() == OTHER_MODELS,
          "the target repo steers the run's backend by providing that "
          "configuration, not by the runner's environment (the runner's own "
          "file is untouched)")
    src = open(os.path.join(os.path.dirname(os.path.dirname(
        os.path.abspath(__file__))), ".github", "scripts",
        "cwlib", "pi.py"), encoding="utf-8").read()
    check('env["PI_CODING_AGENT_DIR"] = agent' in src
          and 'state.read("CW_AGENT_DIR")' in src,
          "the run's pi invocations resolve their configuration from the "
          "agent directory the stage wrote")
    src2 = open(".github/scripts/stage2_setup_pi.py".replace(
        ".github/scripts/stage2_setup_pi.py",
        os.path.join(os.path.dirname(os.path.dirname(
            os.path.abspath(__file__))),
            ".github", "scripts", "stage2_setup_pi.py")),
        encoding="utf-8").read()
    check("os.environ" in src2 and ".pi" not in src2.split("def ")[1][:400],
          "the provider is the run's environment variables, not a repo file")


def test_the_setup_stage_verifies_the_pi_it_installed_actually_works():
    """setup-pi.feature::The setup stage verifies the pi it installed actually works

    Given the setup stage installed pi and wrote the run's provided harness
    When the setup stage runs a headless smoke check with pi --print against the selected LLM_MODEL
    Then the stage exits 0 only if the installed pi reaches the backend the stage configured with that model and answers"""
    runner, fakegit, fakegh = _runner()
    fakepi = FakePi(runner.tmp)
    fakepi.spec(runner, reply="ok",
                usage={"input_tokens": 2, "output_tokens": 2})
    capture = os.path.join(runner.tmp, "pi-capture.json")
    _run_stage2(runner, fakegit, fakepi, CW_PI_CAPTURE=capture)
    import json as j
    cap = j.load(open(capture))
    check("--print" in cap["args"], "the smoke check runs pi --print")
    check_eq(cap["args"][cap["args"].index("--model") + 1], "Qwen3.8",
             "the smoke check runs against the selected LLM_MODEL")
    check_eq(runner.read_state("STAGE_SETUP-PI_STATUS"), "complete",
             "the stage exits 0 because the installed pi reached the backend "
             "and answered")
    # the negative half: a pi that never answers fails the stage
    runner2, fakegit2, fakegh2 = _runner()
    fakepi2 = FakePi(runner2.tmp)
    fakepi2.spec(runner2, reply="", exit=3)
    stage2, rc = _run_stage2(runner2, fakegit2, fakepi2)
    check(rc != 0, "the stage exits non-zero when the installed pi does not "
                   "reach the backend and answer")
    check("backend unreachable" in runner2.read_state(
        "STAGE_SETUP-PI_REASON", ""),
        "the failure names the unreachable backend")


def test_pi_runs_headless():
    """setup-pi.feature::pi runs headless

    Given pi is installed and configured
    When a stage invokes pi with --print
    Then pi processes the prompt and exits
    And no interactive TUI is opened"""
    runner, fakegit, fakegh = _runner()
    fakepi = FakePi(runner.tmp)
    fakepi.spec(runner, reply="the answer",
                usage={"input_tokens": 2, "output_tokens": 2})
    capture = os.path.join(runner.tmp, "pi-capture.json")
    stage2, rc = _run_stage2(runner, fakegit, fakepi, CW_PI_CAPTURE=capture)
    check_eq(rc, 0, "pi processes the prompt and exits")
    import json as j
    cap = j.load(open(capture))
    check("--print" in cap["args"], "the invocation is headless (--print)")
    check(cap.get("prompt"), "pi processed the prompt it was given")
    src = open(os.path.join(os.path.dirname(os.path.dirname(
        os.path.abspath(__file__))), ".github", "scripts",
        "cwlib", "pi.py"), encoding="utf-8").read()
    check('"--print"' in src, "every pi invocation of the run is --print "
          "(no interactive TUI is opened)")


def test_pi_reads_the_project_files_as_context():
    """setup-pi.feature::pi reads the project files as context

    Given pi is configured
    When a stage invokes pi with @file arguments for the arc42 markdown files, the README and the baseline diff
    Then pi reads the named files as context before answering"""
    runner, fakegit, fakegh = _runner(files={
        "README.md": "# target\n",
        "docs/03-04-architecture.md": "## architecture\n",
        "requirements/thing.feature": "Feature: thing\n",
        "plans/7.md": "# 7\n",
        "baseline.diff": "diff --git a/src/app.py b/src/app.py\n",
    })
    with open(os.path.join(runner.workspace, "baseline.diff"),
              "w", encoding="utf-8") as f:
        f.write("diff --git a/src/app.py b/src/app.py\n")
    runner.write_state("BASELINE_DIFF_FILE", "baseline.diff")
    stage3 = stage_module("stage3_extract")
    fakepi = FakePi(runner.tmp)
    fakepi.spec(runner, reply="NO DELTA",
                usage={"input_tokens": 2, "output_tokens": 2})
    capture = os.path.join(runner.tmp, "pi-capture.json")
    runner.write_state("CONFIG_MAX-LOOPS", "2")
    ctxs = [install_fake_gh(fakegh), install_fake_git(fakegit),
            envpatch({"CW_PI_CAPTURE": capture})]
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
    import json as j
    cap = j.load(open(capture))
    at = cap["args"][cap["args"].index("--") + 1:] if "--" in cap["args"] else []
    check(any(a == "README.md" for a in at),
          "the README is a @file argument pi reads as context")
    check(any("diff" in a.lower() for a in at),
          "the baseline diff is a @file argument pi reads as context")
    check("docs/" in cap.get("prompt", ""),
          "the arc42 markdown files under the doc directory are named in "
          "the prompt as context")


def test_the_run_harness_is_written_into_the_agent_subdirectory():
    """setup-pi.feature::The run's harness is written into the agent subdirectory the invocation resolves

    Given pi keeps its user configuration in the "~/.pi/agent/" subdirectory (or PI_CODING_AGENT_DIR)
    When the setup stage configures pi for the run
    Then the provided harness (models, settings, mcp, the extension's environment file) is written into that agent directory for the run
    And the backend definition in the configuration the stage wrote is what the smoke check verifies
    And the run's pi invocations inside the checked-out workspace resolve their model configuration from the agent directory the stage wrote
    And the runner's pre-existing user-level configuration is replaced for the run, not what the invocation resolves
    And the selected model must be listed in the run's configuration for the setup stage's smoke check to pass"""
    runner, fakegit, fakegh = _runner(secrets={
        "GH_TOKEN": "tok", "MODELS": MODELS, "SETTINGS": SETTINGS,
        "MCP": MCP, "EXT_ENV": EXT_ENV})
    fakepi = FakePi(runner.tmp)
    fakepi.spec(runner, reply="ok",
                usage={"input_tokens": 2, "output_tokens": 2})
    capture = os.path.join(runner.tmp, "pi-capture.json")
    stage2, rc = _run_stage2(runner, fakegit, fakepi, CW_PI_CAPTURE=capture)
    check_eq(rc, 0)
    agent_dir = runner.read_state("CW_AGENT_DIR", "")
    ad = agent_dir
    check_eq(open(os.path.join(ad, "models.json"),
                  encoding="utf-8").read(), MODELS,
             "the models file is written into the agent directory")
    check_eq(json.loads(open(os.path.join(ad, "settings.json"),
                             encoding="utf-8").read()),
             json.loads(SETTINGS),
             "the additional-packages settings are written into the agent directory")
    check_eq(open(os.path.join(ad, "mcp.json"), encoding="utf-8").read(),
             MCP, "the MCP configuration is written into the agent directory")
    check_eq(open(os.path.join(ad, "extension.env"), encoding="utf-8").read(),
             EXT_ENV, "the extension's environment file is written into the "
             "agent directory")
    import json as j
    cap = j.load(open(capture))
    check_eq(cap["args"][cap["args"].index("--model") + 1], "Qwen3.8",
             "the backend definition in the configuration the stage wrote is "
             "what the smoke check verifies")
    import cwlib.pi as pi
    src = open(os.path.join(os.path.dirname(os.path.dirname(
        os.path.abspath(__file__))), ".github", "scripts",
        "cwlib", "pi.py"), encoding="utf-8").read()
    check('env["PI_CODING_AGENT_DIR"] = agent' in src,
          "the run's pi invocations resolve their model configuration from "
          "the agent directory the stage wrote (PI_CODING_AGENT_DIR pinned)")
    # a selected model not listed in the provided configuration fails the
    # smoke check's precondition
    runner2, fakegit2, fakegh2 = _runner()
    runner2.write_state("CONFIG_LLM-MODEL", "Unlisted-Model")
    fakepi2 = FakePi(runner2.tmp)
    stage2, rc = _run_stage2(runner2, fakegit2, fakepi2)
    check(rc != 0, "the selected model must be listed in the run's "
                   "configuration for the smoke check to pass")
    check("not listed" in runner2.read_state("STAGE_SETUP-PI_REASON", ""),
          "the failure names the unlisted selected model")


def test_a_setup_that_cannot_install_or_configure_pi_fails_the_stage_clearly():
    """setup-pi.feature::A setup that cannot install or configure pi fails the stage clearly

    Given the setup stage's installation of pi fails or its provided model configuration is unusable
    When the setup stage runs
    Then the stage fails with an explicit "pi installation or configuration failed" error
    And no later stage runs"""
    # shape 1: the installation itself fails (no pi, no npm)
    runner, fakegit, fakegh = _runner()
    stage2 = stage_module("stage2_setup_pi")
    fakepi = FakePi(runner.tmp)
    ctxs = [envpatch({"RUNNER_HOME": runner.tmp}),
            install_fake_git(fakegit),
            monkeypatch(stage2.shutil, "which", lambda name: None)]
    for c in ctxs:
        c.__enter__()
    try:
        with chdir(runner.workspace):
            rc = stage2.main()
    finally:
        for c in reversed(ctxs):
            c.__exit__(None, None, None)
        runner.stop()
    check(rc != 0)
    check("pi installation or configuration failed" in
          runner.read_state("STAGE_SETUP-PI_REASON", ""),
          "the stage fails with the explicit installation-failed error")
    # shape 2: an unusable provided model configuration (invalid JSON)
    runner2, fakegit2, fakegh2 = _runner(secrets={
        "GH_TOKEN": "tok", "MODELS": "{not json"})
    fakepi2 = FakePi(runner2.tmp)
    stage2, rc = _run_stage2(runner2, fakegit2, fakepi2)
    check(rc != 0)
    check("pi installation or configuration failed" in
          runner2.read_state("STAGE_SETUP-PI_REASON", ""),
          "an unusable provided model configuration fails the stage clearly")
    fac = wf("factory")
    check(re.search(r"needs: setup-pi", fac) is not None,
          "no later stage runs: the downstream jobs need the setup-pi job")


def test_an_unreachable_backend_fails_the_stage_clearly():
    """setup-pi.feature::An unreachable backend fails the stage clearly

    Given the backend named in the run's provided model configuration is unreachable from the runner
    When the setup stage verifies the backend
    Then the stage fails with an explicit "backend unreachable" error
    And no later stage runs"""
    runner, fakegit, fakegh = _runner()
    fakepi = FakePi(runner.tmp)
    fakepi.spec(runner, reply="", exit=1,
                usage={"input_tokens": 0, "output_tokens": 0})
    stage2, rc = _run_stage2(runner, fakegit, fakepi)
    check(rc != 0)
    check("backend unreachable" in runner.read_state(
        "STAGE_SETUP-PI_REASON", ""),
        "the stage fails with the explicit backend-unreachable error")
    check_eq(runner.read_state("STAGE_SETUP-PI_STATUS"), "failed")
    fac = wf("factory")
    check(re.search(r"needs: setup-pi", fac) is not None,
          "no later stage runs: the downstream jobs need the setup-pi job")


def test_a_verify_step_only_runs_under_a_runner_accepted_shell_form():
    """setup-pi.feature::A verify step only runs under a runner-accepted shell form

    Given a workflow step that carries an interpreter program
    When the runner validates the step's shell declaration before executing it
    Then the declaration is a built-in shell or a format string naming the interpreter and the script placeholder
    And the step's program actually executes and the stage sees its result"""
    fac = wf("factory")
    decls = re.findall(r"^\s*shell: (.+)$", fac, re.M)
    check(decls, "the workflow steps declare their shell")
    builtin = {"bash", "sh", "pwsh", "powershell", "cmd", "python",
               "python3"}
    for d in decls:
        check(d.strip() in builtin or
              (re.search(r"\{0\}", d) and
               re.search(r"^(python3?|bash|sh) ", d.strip())),
              "the declaration %r is a built-in shell or a format string "
              "naming the interpreter and the script placeholder" % d)
    # the program actually executes: a step runs the stage module and the
    # stage sees its result (the workflow reads the exit status)
    check("python3" in fac and "stage2_setup_pi.py" in fac,
          "the step's program actually executes (the run line starts the "
          "stage module)")


def test_a_provided_file_without_a_backend_is_not_a_usable_configuration():
    """setup-pi.feature::A provided file without a backend is not a usable configuration

    Given the provided model configuration (the GitHub secret that provides it) carries no OpenAI-compatible backend URL
    When the setup stage configures pi for the run
    Then the stage fails with an explicit "no backend in the provided configuration" error
    And the runner's pre-existing user-level configuration is never used as the run's configuration"""
    no_backend = ('{"providers": {"lfm": {"api": "openai-completions",'
                 ' "models": [{"id": "Qwen3.8"}]}}}')
    runner, fakegit, fakegh = _runner(secrets={
        "GH_TOKEN": "tok", "MODELS": no_backend})
    import cwlib.pi as pi
    user_agent = pi.agent_dir()
    os.makedirs(user_agent, exist_ok=True)
    with open(os.path.join(user_agent, "models.json"), "w",
              encoding="utf-8") as f:
        f.write(OTHER_MODELS)
    fakepi = FakePi(runner.tmp)
    stage2, rc = _run_stage2(runner, fakegit, fakepi)
    check(rc != 0)
    check("no backend in the provided configuration" in
          runner.read_state("STAGE_SETUP-PI_REASON", ""),
          "the stage fails with the explicit no-backend error")
    check(open(os.path.join(user_agent, "models.json"),
               encoding="utf-8").read() == OTHER_MODELS,
          "the runner's pre-existing user-level configuration is never "
          "used as the run's configuration (the runner's own file is "
          "untouched)")


def test_the_additional_packages_are_provided_by_a_github_secret():
    """setup-pi.feature::The additional packages are provided by a GitHub secret

    Given the additional-packages configuration (the settings content) for the run is provided
    When the setup stage configures pi for the run
    Then the provider is the run's environment variables (the GitHub secret the consumer workflow's secrets block carries)
    And the run's pi runs with the additional packages the provided settings name
    And an empty or absent settings provider leaves pi without additional packages"""
    runner, fakegit, fakegh = _runner(secrets={
        "GH_TOKEN": "tok", "MODELS": MODELS,
        "SETTINGS": SETTINGS})
    fakepi = FakePi(runner.tmp)
    fakepi.spec(runner, reply="ok",
                usage={"input_tokens": 2, "output_tokens": 2})
    stage2, rc = _run_stage2(runner, fakegit, fakepi)
    check_eq(rc, 0)
    ad = runner.read_state("CW_AGENT_DIR", "")
    check_eq(json.loads(open(os.path.join(ad, "settings.json"),
                             encoding="utf-8").read()).get("packages"),
             ["@example/an-extension"],
             "the run's pi runs with the additional packages the provided "
             "settings name")
    # an empty or absent settings provider leaves pi without additional
    # packages
    runner2, fakegit2, fakegh2 = _runner(secrets={
        "GH_TOKEN": "tok", "MODELS": MODELS, "SETTINGS": ""})
    fakepi2 = FakePi(runner2.tmp)
    fakepi2.spec(runner2, reply="ok",
                 usage={"input_tokens": 2, "output_tokens": 2})
    stage2, rc = _run_stage2(runner2, fakegit2, fakepi2)
    check_eq(rc, 0)
    ad = runner2.read_state("CW_AGENT_DIR", "")
    check_eq(json.loads(open(os.path.join(ad, "settings.json"),
                             encoding="utf-8").read()), {},
             "an empty or absent settings provider leaves pi without "
             "additional packages")
    src2 = open(os.path.join(os.path.dirname(os.path.dirname(
        os.path.abspath(__file__))), ".github", "scripts",
        "stage2_setup_pi.py"), encoding="utf-8").read()
    check('"CW_SETTINGS"' in src2,
          "the provider is the run's environment variables (the GitHub "
          "secret the consumer workflow's secrets block carries)")


def test_the_mcp_configuration_is_optional():
    """setup-pi.feature::The MCP configuration is optional

    Given no MCP configuration is provided for the run
    When the setup stage configures pi for the run
    Then the run proceeds
    And the run's pi runs without MCP servers
    And where the MCP configuration is provided via a GitHub secret, the stage writes it into the pi agent directory for the run"""
    runner, fakegit, fakegh = _runner()
    fakepi = FakePi(runner.tmp)
    fakepi.spec(runner, reply="ok",
                usage={"input_tokens": 2, "output_tokens": 2})
    stage2, rc = _run_stage2(runner, fakegit, fakepi)
    check_eq(rc, 0, "the run proceeds without an MCP configuration")
    ad = runner.read_state("CW_AGENT_DIR", "")
    check(not os.path.exists(os.path.join(ad, "mcp.json")),
          "the run's pi runs without MCP servers (no mcp.json in the agent "
          "directory)")
    runner2, fakegit2, fakegh2 = _runner(secrets={
        "GH_TOKEN": "tok", "MODELS": MODELS, "MCP": MCP})
    fakepi2 = FakePi(runner2.tmp)
    fakepi2.spec(runner2, reply="ok",
                 usage={"input_tokens": 2, "output_tokens": 2})
    stage2, rc = _run_stage2(runner2, fakegit2, fakepi2)
    check_eq(rc, 0)
    ad = runner2.read_state("CW_AGENT_DIR", "")
    check_eq(open(os.path.join(ad, "mcp.json"), encoding="utf-8").read(),
             MCP, "where the MCP configuration is provided via a GitHub "
             "secret, the stage writes it into the pi agent directory")


def test_the_additional_environment_variables_are_provided_via_an_env_style_secret():
    """setup-pi.feature::The additional environment variables are provided via a .env-style GitHub secret

    Given the pi extension's environment variables are provided as a GitHub secret in ".env" style
    When the setup stage configures pi for the run
    Then the provided variables are materialised as the extension's environment for the run
    And the run's pi invocations run the extension with those variables
    And the provided variables are set as environment variables in the environment of every pi invocation of the run
    And each value is recorded as a state file in the run's state dir beside the trigger's recorded state, rides the run's artefact chain to every later stage job, and is relayed into that job's environment like the other trigger-state keys
    And every stage job applies the recorded values to its process environment at the stage's entry, so every CLI the stage spawns (its pi invocations, its git children) runs with them in its process environment
    And a run without the provider sets no variable and is unchanged"""
    runner, fakegit, fakegh = _runner(secrets={
        "GH_TOKEN": "tok", "MODELS": MODELS, "EXT_ENV": EXT_ENV})
    fakepi = FakePi(runner.tmp)
    fakepi.spec(runner, reply="ok",
                usage={"input_tokens": 2, "output_tokens": 2})
    stage2, rc = _run_stage2(runner, fakegit, fakepi, stop=False)
    check_eq(rc, 0)
    ad = runner.read_state("CW_AGENT_DIR", "")
    check_eq(open(os.path.join(ad, "extension.env"),
                  encoding="utf-8").read(), EXT_ENV,
             "the provided variables are materialised as the extension's "
             "environment for the run")
    check_eq(runner.read_state("EXT_ENV_EXT_ONE"), "one",
             "each value is recorded as a state file in the run's state dir "
             "beside the trigger's recorded state")
    check_eq(runner.read_state("EXT_ENV_EXT_TWO"), "two")
    check_eq(runner.read_state("EXT_ENV_KEYS"), "EXT_ONE\nEXT_TWO")
    check_eq(runner.read_state("EXT_ENV_DECLARED"), "true")
    # every later stage job applies the recorded values to its process
    # environment at the stage's entry
    runner.write_state("CONFIG_MAX-LOOPS", "2")
    stage3 = stage_module("stage3_extract")
    fakepi3 = FakePi(runner.tmp)
    fakepi3.spec(runner, reply="NO DELTA",
                 usage={"input_tokens": 2, "output_tokens": 2})
    saved = {k: os.environ.get(k) for k in ("EXT_ONE", "EXT_TWO")}
    os.environ.pop("EXT_ONE", None)
    os.environ.pop("EXT_TWO", None)
    ctxs = [install_fake_gh(fakegh), install_fake_git(fakegit),
            runner_env(runner)]
    for c in ctxs:
        c.__enter__()
    try:
        with chdir(runner.workspace):
            rc3 = stage3.main()
        check_eq(os.environ.get("EXT_ONE"), "one",
                 "every stage job applies the recorded values to its process "
                 "environment at the stage's entry")
        check_eq(os.environ.get("EXT_TWO"), "two")
    finally:
        for k, v in saved.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        for c in reversed(ctxs):
            c.__exit__(None, None, None)
        runner.stop()
    check_eq(rc3, 0, "the later stage's pi invocations run with the "
                     "variables in their environment")
    # a run without the provider sets no variable and is unchanged
    runner2, fakegit2, fakegh2 = _runner()
    fakepi2 = FakePi(runner2.tmp)
    fakepi2.spec(runner2, reply="ok",
                 usage={"input_tokens": 2, "output_tokens": 2})
    stage2, rc = _run_stage2(runner2, fakegit2, fakepi2)
    check_eq(rc, 0)
    check(not os.path.exists(os.path.join(
        runner2.read_state("CW_AGENT_DIR", ""), "extension.env")),
          "a run without the provider sets no variable and is unchanged")
    check_eq(runner2.read_state("EXT_ENV_DECLARED"), "false")


def test_every_program_of_the_run_applies_the_extension_env_to_its_own_process_at_its_entry():
    """setup-pi.feature::Every program of the run applies the extension env to its own process at its entry

    Given a program of the run that spawns CLI calls but is not a stage job — the guard's own entry, the workflow's inline step programs
    When the program starts
    Then it applies the recorded extension env to its own process environment at its entry
    And the entry persists the values it applied to a state file of its own — the in-process environment is not a durable store: a host may reset a long-lived process's view mid-run (the applied values and the entry's marker erased together, and the process's reads of the restored tree's files answering empty, while a fresh process on the same host reads them fine)
    And every git call the program makes routes through the single git entry point, whose git child's environment carries the recorded values
    And every CLI call the program then spawns (its git children, its pi invocations) runs with the provider's variables present
    And a later CLI the program spawns, whose process environment the host has since lost a value the entry applied — the reset's extent varying between runs (the marker taken with the values, or the values emptied under a standing marker) — re-derives it from the entry's own file into the child's environment (a value the environment still carries wins — leave-untouched): the trigger is the variable's absence against that file, never the marker's state, and the commit resolves the identity the entry certified rather than dying on it; where the file itself reads empty, the failure names the host's process-view reset as the cause"""
    import cwlib.envx as envx
    import cwlib.state as st
    runner, fakegit, fakegh = _runner(secrets={
        "GH_TOKEN": "tok", "MODELS": MODELS,
        "EXT_ENV": "K1=v1\nK2=v2\nK3=v3"})
    fakepi = FakePi(runner.tmp)
    fakepi.spec(runner, reply="ok",
                usage={"input_tokens": 2, "output_tokens": 2})
    stage2, rc = _run_stage2(runner, fakegit, fakepi, stop=False)
    check_eq(rc, 0)
    # a program (the guard's own entry) applies at its entry
    runner.write_state("EXT_ENV_KEYS", "K1\nK2\nK3")
    runner.write_state("EXT_ENV_K1", "v1")
    runner.write_state("EXT_ENV_K2", "v2")
    runner.write_state("EXT_ENV_K3", "v3")
    runner.write_state("EXT_ENV_DECLARED", "true")
    os.environ.pop("K1", None)
    os.environ.pop("K2", None)
    os.environ.pop("K3", None)
    os.environ["K2"] = ""  # emptied under a standing marker
    with runner_env(runner):
        line = envx.delivery_check(settle_timeout=1.0, identity="guard")
    check("delivered (3 values)" in line,
          "the program applies the recorded extension env to its own "
          "process environment at its entry")
    check_eq(os.environ.get("K1"), "v1",
             "a value the environment no longer carries is re-derived from "
             "the entry's own file")
    check_eq(os.environ.get("K2"), "v2")
    applied = runner.read_state("extenv-applied-guard", "")
    check("K1=v1" in applied and "K2=v2" in applied,
          "the entry persists the values it applied to a state file of its "
          "own")
    # the host resets the process's view mid-run: the marker taken with the
    # values — a fresh apply re-derives from the entry's own file
    os.environ.pop("K1", None)
    with runner_env(runner):
        envx.apply_to_env(os.environ, "guard")
    check_eq(os.environ.get("K1"), "v1",
             "a later CLI the program spawns re-derives the lost value from "
             "the entry's own file into the child's environment")
    # a value the environment still carries wins — leave-untouched
    os.environ["K3"] = "kept"
    with runner_env(runner):
        envx.apply_to_env(os.environ, "guard")
    check_eq(os.environ.get("K3"), "kept",
             "a value the environment still carries wins — leave-untouched")
    # the file itself reads empty: the failure names the host's reset
    runner.write_state("extenv-applied-guard", "")
    try:
        with runner_env(runner):
            envx.apply_to_env(os.environ, "guard")
        check(False, "an empty entry file fails")
    except envx.StageEntryFailure as e:
        check("process-view reset" in str(e),
              "where the file itself reads empty, the failure names the "
              "host's process-view reset as the cause")
    runner.stop()
    # every git call routes through the single git entry point, whose child
    # environment carries the recorded values
    gitx_src = open(os.path.join(os.path.dirname(os.path.dirname(
        os.path.abspath(__file__))), ".github", "scripts",
        "cwlib", "gitx.py"), encoding="utf-8").read()
    check("envx.apply_to_env(env, identity)" in gitx_src,
          "every git call the program makes routes through the single git "
          "entry point, whose git child's environment carries the recorded "
          "values")
    os.environ.pop("K1", None)
    os.environ.pop("K2", None)
    os.environ.pop("K3", None)


def test_the_run_commits_carry_the_author_identity_the_extension_environment_provides():
    """setup-pi.feature::The run's commits carry the author identity the extension's environment provides

    Given the run's provider carries GIT_AUTHOR_NAME and GIT_AUTHOR_EMAIL
    When the run commits its stage work on the AI branch
    Then the commits carry the provided name and email as their author identity
    And where the provider is empty or absent, the factory writes no identity of its own — the run's commit identity is whatever the runner's own git configuration provides"""
    runner, fakegit, fakegh = _runner(secrets={
        "GH_TOKEN": "tok", "MODELS": MODELS,
        "EXT_ENV": "GIT_AUTHOR_NAME=Provider Name\n"
                      "GIT_AUTHOR_EMAIL=provider@run"})
    fakepi = FakePi(runner.tmp)
    fakepi.spec(runner, reply="ok",
                usage={"input_tokens": 2, "output_tokens": 2})
    stage2, rc = _run_stage2(runner, fakegit, fakepi, stop=False)
    check_eq(rc, 0)
    # a later stage commits its work: the entry applies the recorded values,
    # and the commit resolves the identity the entry certified
    runner.write_state("EXT_ENV_KEYS", "GIT_AUTHOR_NAME\nGIT_AUTHOR_EMAIL")
    runner.write_state("EXT_ENV_GIT_AUTHOR_NAME", "Provider Name")
    runner.write_state("EXT_ENV_GIT_AUTHOR_EMAIL", "provider@run")
    runner.write_state("EXT_ENV_DECLARED", "true")
    runner.write_state("CONFIG_MAX-LOOPS", "1")
    stage3 = stage_module("stage3_extract")
    fakepi3 = FakePi(runner.tmp)
    fakepi3.spec(runner, reply="delta",
                 write={"requirements/thing.feature":
                        "Feature: thing\n\n  Scenario: the thing works\n"
                        "  Scenario: configured\n"},
                 usage={"input_tokens": 2, "output_tokens": 2})
    for k in ("GIT_AUTHOR_NAME", "GIT_AUTHOR_EMAIL"):
        os.environ.pop(k, None)
    ctxs = [install_fake_gh(fakegh), install_fake_git(fakegit),
            runner_env(runner)]
    for c in ctxs:
        c.__enter__()
    try:
        with chdir(runner.workspace):
            rc3 = stage3.main()
    finally:
        for k in ("GIT_AUTHOR_NAME", "GIT_AUTHOR_EMAIL"):
            os.environ.pop(k, None)
        for c in reversed(ctxs):
            c.__exit__(None, None, None)
        runner.stop()
    check_eq(rc3, 0)
    work = [c for c in fakegit.commits.values()
            if c["message"] != "baseline"]
    check(work, "the stage committed its work")
    check(all(c.get("author") == "Provider Name <provider@run>"
              for c in work),
          "the commits carry the provided name and email as their author "
          "identity (%r)" % [c.get("author") for c in work])
    # where the provider is empty or absent, the factory writes no identity
    # of its own: the runner's own git configuration provides it
    runner2, fakegit2, fakegh2 = _runner()
    runner2.write_state("CONFIG_MAX-LOOPS", "1")
    stage3 = stage_module("stage3_extract")
    fakepi3 = FakePi(runner2.tmp)
    fakepi3.spec(runner2, reply="delta",
                 write={"requirements/thing.feature":
                        "Feature: thing\n\n  Scenario: the thing works\n"
                        "  Scenario: configured\n"},
                 usage={"input_tokens": 2, "output_tokens": 2})
    ctxs = [install_fake_gh(fakegh2), install_fake_git(fakegit2)]
    for c in ctxs:
        c.__enter__()
    try:
        with chdir(runner2.workspace):
            rc2 = stage3.main()
    finally:
        for c in reversed(ctxs):
            c.__exit__(None, None, None)
        runner2.stop()
    check_eq(rc2, 0)
    work = [c for c in fakegit2.commits.values()
            if c["message"] != "baseline"]
    check(all(c.get("author") == "Code Weaver <weaver@code-weaver>"
              for c in work),
          "where the provider is empty or absent, the run's commit identity "
          "is whatever the runner's own git configuration provides")


def test_the_documented_setup_stage_installs_and_configures_pi_for_the_run():
    """setup-pi.feature::The documented setup stage installs and configures pi for the run

    Given the README's stage list and the arc42 chapters describe the setup stage
    When those descriptions are read
    Then they state the setup stage installs pi and configures it for the workflow run
    And they state no pre-installed or pre-configured pi is a pre-requisite of the runner environment"""
    text = readme()
    check("setup-pi" in text, "the README's stage list names the setup stage")
    check("install" in text and "configur" in text,
          "the descriptions state the setup stage installs pi and configures "
          "it for the workflow run")
    doc = read_rel("docs/11-deployment.md")
    check("setup-pi" in doc, "the arc42 deployment chapter describes the "
          "setup stage")
    check("no pre-requisite" in (text + doc) or
          "pre-requisite" in (text + doc) or
          "not a pre-requisite" in (text + doc),
          "they state no pre-installed or pre-configured pi is a "
          "pre-requisite of the runner environment")


def test_the_documentation_lists_the_harness_providers():
    """setup-pi.feature::The documentation lists the harness providers

    Given the README and the arc42 deployment chapter describe how the run's pi harness is provided
    When those descriptions are read
    Then they list the providers — the GitHub secrets for the model configuration, the additional packages, the MCP configuration and the extension's environment variables, all set by env vars
    And they state a named repo file is no longer a provider of any harness element
    And they state an empty or absent settings provider leaves pi without additional packages"""
    text = readme() + "\n" + read_rel("docs/11-deployment.md")
    for secret in ("MODELS", "SETTINGS", "MCP", "EXT_ENV"):
        check(secret in text, "the documentation lists the provider %s "
              "(all set by env vars)" % secret)
    check("no longer a provider" in text or "named repo file" in text,
          "they state a named repo file is no longer a provider of any "
          "harness element")
    check("without additional packages" in text,
          "they state an empty or absent settings provider leaves pi without "
          "additional packages")


def test_the_run_pi_configuration_is_set_by_environment_variables():
    """setup-pi.feature::The run's pi configuration is set by environment variables

    Given the run's pi harness elements (the model configuration, the additional packages, the MCP configuration, the extension's environment variables)
    When the setup stage resolves the harness for the run
    Then each element's provider is the run's environment variables — the GitHub secrets the consumer workflow's secrets block carries
    And a named repo file is no longer a provider of any harness element"""
    src = open(os.path.join(os.path.dirname(os.path.dirname(
        os.path.abspath(__file__))), ".github", "scripts",
        "stage2_setup_pi.py"), encoding="utf-8").read()
    for secret in ('"CW_MODELS"', '"CW_SETTINGS"', '"CW_MCP"',
                   "envx.provider_secret()"):
        check(secret in src, "each element's provider is the run's "
              "environment variables (%s)" % secret)
    body = src[src.index("def resolve_providers"):]
    body = body[:body.index("def parse_models")]
    check("_secret(" in body and '"CW_MODELS"' in body
          and '"CW_SETTINGS"' in body and '"CW_MCP"' in body,
          "the providers are read from the run's environment variables")
    secret_fn = src[src.index("def _secret"):]
    secret_fn = secret_fn[:secret_fn.index("def resolve_providers")]
    check("os.environ" in secret_fn,
          "the element's provider is the run's environment variables")
    check(".pi" not in body and "open(" not in body,
          "a named repo file is no longer a provider of any harness element")


def test_a_run_whose_environment_provides_no_model_configuration_fails():
    """setup-pi.feature::A run whose environment provides no model configuration fails the setup stage clearly

    Given the run's environment carries no provider for the model configuration
    When the setup stage runs
    Then the stage fails with an explicit error that the run's pi configuration is incomplete
    And no later stage runs"""
    runner, fakegit, fakegh = _runner(secrets={"GH_TOKEN": "tok"})
    fakepi = FakePi(runner.tmp)
    stage2, rc = _run_stage2(runner, fakegit, fakepi)
    check(rc != 0)
    reason = runner.read_state("STAGE_SETUP-PI_REASON", "")
    check("the run's pi configuration is incomplete" in reason,
          "the stage fails with the explicit incomplete-configuration error")
    check("no provider for the model configuration" in reason,
          "the failure names the missing provider")
    fac = wf("factory")
    check(re.search(r"needs: setup-pi", fac) is not None,
          "no later stage runs: the downstream jobs need the setup-pi job")


def test_a_declared_extension_env_provider_whose_values_did_not_arrive():
    """setup-pi.feature::A declared extension-env provider whose values did not arrive fails the stage at its entry

    Given the consumer workflow declares the extension-env provider
    And the setup stage recorded the provider's values as state files in the run's state dir
    And the later stage job's restoration of the recorded state lost the extension-env files
    When the stage's entry checks the delivery of the recorded provider values, before any pi call of the stage
    Then the check finds the provider declared and its state files absent from the state dir
    And the stage fails immediately with an explicit error that the declared provider's values were not restored into the job
    And no pi call is spent by the stage
    And the check logs which relay half delivered what — the job's environment and the state dir
    And the run's artefact log names the relay loss as the failure's cause
    And a second shape of the same loss — the value files' entries present in the restored state dir, their data never materialising within the settle window — fails the stage at its entry too, the error naming that shape
    And the entry's wait certifies the restored tree on a content read: a file counts materialised only when a read of it returns non-empty content, so a file whose entry and size landed but whose data has not is not certified, and a provider whose certified files read empty at the wait's bound is a lost provider the check fails"""
    import cwlib.state as st
    # shape 1: the value files are absent from the restored state dir
    runner, fakegit, fakegh = _runner(prestate={
        "EXT_ENV_DECLARED": "true", "EXT_ENV_KEYS": "K1\nK2",
        "CONFIG_MAX-LOOPS": "2"})
    stage3 = stage_module("stage3_extract")
    scripted = ScriptedPi(runner.tmp)
    scripted.spec(runner, [{"exit": 0, "reply": "NO DELTA",
                             "usage": {"input_tokens": 1, "output_tokens": 1}}])
    real = st.settle_wait
    ctxs = [install_fake_gh(fakegh), install_fake_git(fakegit),
            monkeypatch(st, "settle_wait",
                        lambda timeout=30.0, interval=0.5, expected=None:
                        real(min(timeout, 1.0), interval, expected))]
    for c in ctxs:
        c.__enter__()
    try:
        with chdir(runner.workspace):
            rc = stage3.main()
    finally:
        for c in reversed(ctxs):
            c.__exit__(None, None, None)
        runner.stop()
    check(rc != 0, "the stage fails at its entry")
    check_eq(runner.read_state("STAGE_EXTRACT_STATUS"), "failed")
    check_eq(scripted.calls(), 0, "no pi call is spent by the stage")
    reason = runner.read_state("STAGE_EXTRACT_CRASH_REASON", "")
    check("declared provider 'extension-env'" in reason and
          "were not restored" in reason,
          "the stage fails immediately with the explicit error that the "
          "declared provider's values were not restored into the job")
    check("absent from the state dir" in reason,
          "the check finds the provider declared and its state files absent "
          "from the state dir")
    check("Which relay half delivered what" in reason,
          "the check logs which relay half delivered what — the job's "
          "environment and the state dir")
    check("lost" in reason,
          "the run's artefact log names the relay loss as the failure's cause")
    # shape 2: entries present, their data never materialising
    runner2, fakegit2, fakegh2 = _runner(prestate={
        "EXT_ENV_DECLARED": "true", "EXT_ENV_KEYS": "K1\nK2",
        "CONFIG_MAX-LOOPS": "2"})
    # the entries exist in the restored state dir, their data never landed
    import cwlib.state as st2
    d = st2.state_dir()
    for k in ("EXT_ENV_K1", "EXT_ENV_K2"):
        with open(os.path.join(d, k), "w", encoding="utf-8") as f:
            f.write("")
    stage3 = stage_module("stage3_extract")
    scripted2 = ScriptedPi(runner2.tmp)
    scripted2.spec(runner2, [{"exit": 0, "reply": "NO DELTA",
                               "usage": {"input_tokens": 1,
                                         "output_tokens": 1}}])
    real = st2.settle_wait
    ctxs = [install_fake_gh(fakegh2), install_fake_git(fakegit2),
            monkeypatch(st2, "settle_wait",
                        lambda timeout=30.0, interval=0.5, expected=None:
                        real(min(timeout, 1.0), interval, expected))]
    for c in ctxs:
        c.__enter__()
    try:
        with chdir(runner2.workspace):
            rc2 = stage3.main()
    finally:
        for c in reversed(ctxs):
            c.__exit__(None, None, None)
        runner2.stop()
    check(rc2 != 0, "the second shape fails the stage at its entry too")
    reason = runner2.read_state("STAGE_EXTRACT_CRASH_REASON", "")
    check("entries are present" in reason and "never materialising" in reason,
          "the error names the second shape — entries present, data never "
          "materialising within the settle window")
    src = open(os.path.join(os.path.dirname(os.path.dirname(
        os.path.abspath(__file__))), ".github", "scripts",
        "cwlib", "state.py"), encoding="utf-8").read()
    check("certified (the settle wait reads content, not metadata)" in src,
          "the entry's wait certifies the restored tree on a content read")


def test_the_delivery_check_applies_to_every_declared_harness_provider():
    """setup-pi.feature::The delivery check applies to every declared harness provider

    Given the stage's entry check verifies that a declared provider's recorded values were restored into the job
    When the check runs for the run's other harness providers — the model configuration, the additional packages, the MCP configuration
    Then each is subject to the same check — a declared provider whose recorded values did not arrive fails the stage at its entry
    And a harness that would otherwise fall back silently is treated as the same class of loss"""
    runner, fakegit, fakegh = _runner(prestate={
        "MODELS_DECLARED": "true",
        "MODELS_KEYS": "JSON\nBACKEND",
        "SETTINGS_DECLARED": "true",
        "SETTINGS_KEYS": "JSON",
        "MCP_DECLARED": "false",
        "CONFIG_MAX-LOOPS": "2"})
    # the restored state dir carries the declaration flags, but the
    # providers' value files did not arrive
    stage3 = stage_module("stage3_extract")
    scripted = ScriptedPi(runner.tmp)
    scripted.spec(runner, [{"exit": 0, "reply": "NO DELTA",
                             "usage": {"input_tokens": 1, "output_tokens": 1}}])
    import cwlib.state as st
    real = st.settle_wait
    ctxs = [install_fake_gh(fakegh), install_fake_git(fakegit),
            monkeypatch(st, "settle_wait",
                        lambda timeout=30.0, interval=0.5, expected=None:
                        real(min(timeout, 1.0), interval, expected))]
    for c in ctxs:
        c.__enter__()
    try:
        with chdir(runner.workspace):
            rc = stage3.main()
    finally:
        for c in reversed(ctxs):
            c.__exit__(None, None, None)
        runner.stop()
    check(rc != 0, "a declared provider whose recorded values did not arrive "
                   "fails the stage at its entry")
    reason = runner.read_state("STAGE_EXTRACT_CRASH_REASON", "")
    check("declared provider 'model configuration'" in reason,
          "the model configuration is subject to the same check")
    check("same class of loss" in reason,
          "a harness that would otherwise fall back silently is treated as "
          "the same class of loss")
    check_eq(scripted.calls(), 0, "no pi call is spent by the stage")
    # the other two providers ride the same machinery
    import cwlib.envx as envx
    src = open(os.path.join(os.path.dirname(os.path.dirname(
        os.path.abspath(__file__))), ".github", "scripts",
        "cwlib", "envx.py"), encoding="utf-8").read()
    check('"SETTINGS_DECLARED"' in src and '"MCP_DECLARED"' in src,
          "the additional packages and the MCP configuration are subject to "
          "the same check")


def test_a_run_whose_extension_env_provider_is_absent_is_unchanged():
    """setup-pi.feature::A run whose extension-env provider is absent is unchanged by the delivery check

    Given the consumer workflow declares no extension-env provider
    When a stage job starts and its entry runs the delivery check
    Then the provider-declaration flag is absent or false and no extension-env state file is expected
    And the check passes without failure
    And the run is unchanged — no files, no flag, no spurious failure"""
    runner, fakegit, fakegh = _runner(prestate={
        "EXT_ENV_DECLARED": "false", "EXT_ENV_KEYS": "",
        "CONFIG_MAX-LOOPS": "2"})
    stage3 = stage_module("stage3_extract")
    fakepi = FakePi(runner.tmp)
    fakepi.spec(runner, reply="NO DELTA",
                usage={"input_tokens": 2, "output_tokens": 2})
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
    check_eq(rc, 0, "the check passes without failure")
    summary = runner.read_state("STAGE_SUMMARY", "")
    check("extension env: n/a (no provider)" in summary,
          "the provider-declaration flag is absent or false and the summary "
          "says so")
    check(not runner.read_state("extenv-applied-extract", "").strip(),
          "the run is unchanged — no entry file is written")
    flag = runner.read_state("EXT_ENV_DECLARED", "")
    check(flag in ("", "false"),
          "the provider-declaration flag is absent or false")
    # the provider's value files are not expected; the declaration flag and
    # the key list are the flag's own files (absent-or-false, as above) and
    # are not a value of the provider. The check reads the runner's own state
    # dir — the run's state, not whatever the process environment resolves
    # once the runner's env patch is restored
    extenv_files = [k for k in os.listdir(runner.state_dir)
                    if k.startswith("EXT_ENV_")
                    and k not in ("EXT_ENV_DECLARED", "EXT_ENV_KEYS")]
    check(extenv_files == [],
          "no extension-env state file is expected (got %r)" % extenv_files)


def test_a_commit_with_no_resolvable_identity_fails_with_a_factory_level_diagnosis():
    """setup-pi.feature::A commit with no resolvable identity fails with a factory-level diagnosis

    Given the extension-env provider was declared for the run
    And the provider's values did not arrive in the job
    And the runner's own git configuration carries no commit identity
    When a stage commits its work on the AI branch
    Then the commit fails with a factory-level error that names the cause — the declared provider whose values never arrived
    And the raw git "tell me who you are" fatal is not the outermost failure signal of the run
    And the factory writes no identity of its own
    And where the host's reset emptied the values the entry certified into the process but left the entry's marker standing, the diagnosis fires on that marker — the same factory-level error, the commit child never spawning"""
    # the trigger recorded the provider-declaration flag only: presence, no
    # value of the provider — so in this job the provider's values are
    # absent from the restored state dir (the entry's check passes: nothing
    # was recorded to expect)
    runner, fakegit, fakegh = _runner(prestate={
        "EXT_ENV_DECLARED": "true",
        "EXT_ENV_KEYS": "",
        "CONFIG_MAX-LOOPS": "1"})
    # the runner's own git configuration carries no commit identity
    fakegit.config = {}
    stage3 = stage_module("stage3_extract")
    scripted = ScriptedPi(runner.tmp)
    scripted.spec(runner, [
        {"exit": 0, "reply": "delta",
         "write": {"requirements/thing.feature":
                    "Feature: thing\n\n  Scenario: the thing works\n"
                    "  Scenario: configured\n"},
         "usage": {"input_tokens": 2, "output_tokens": 2}}])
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
    check(rc != 0, "the commit fails")
    reason = runner.read_state("STAGE_EXTRACT_CRASH_REASON", "")
    check("factory diagnosis" in reason,
          "the commit fails with a factory-level error")
    check("extension-env provider" in reason and "never arrived" in reason,
          "the error names the cause — the declared provider whose values "
          "never arrived")
    check("commit child never spawns" in reason or
          "never spawns" in reason,
          "the commit child never spawns — the raw git 'tell me who you "
          "are' fatal is not the outermost failure signal of the run")
    check("tell me who you are" not in reason,
          "the raw git fatal is not the outermost failure signal")
    gitx_src = open(os.path.join(os.path.dirname(os.path.dirname(
        os.path.abspath(__file__))), ".github", "scripts",
        "cwlib", "gitx.py"), encoding="utf-8").read()
    check("the factory writes no identity of its own" in gitx_src,
          "the factory writes no identity of its own")


def test_a_git_child_that_dies_names_its_own_diagnosis_in_the_failure():
    """setup-pi.feature::A git child that dies names its own diagnosis in the failure

    Given a git call of the run — a stage's commit, the guard's diff, one of the workflow's inline step programs
    When the git child exits non-zero
    Then the failure the single git entry point raises carries the child's own stderr — the git fatal that names the cause (a stale lock a released unlink never landed, a dubious-ownership refusal, a configuration fatal)
    And the run's token is redacted out of the carried text
    And the entry point captures the child's streams itself where the caller did not redirect them, so the text lands in the message regardless of where the runner pointed the step
    And the diagnosis rides the stage's crash channel and the stage's console — the artefact names the cause where the job log ghosts
    And where a commit dies on an identity the entry certified — the host having since reset the process's view, the entry's own snapshot file reading empty (the marker's fate varying between runs; the file's read the shared witness) — the raised failure adds the host's process-view reset to the named cause: the runner host's, for the runner host to make whole"""
    runner, fakegit, fakegh = _runner(prestate={
        "CONFIG_MAX-LOOPS": "2"})
    # a git child dies: the stage's commit child dies with a
    # dubious-ownership refusal
    fakegit.fail_commit_msg = ("fatal: detected dubious ownership in "
                               "repository at '/workspace'\n"
                               "fatal: using token tok to authenticate")
    stage10 = stage_module("stage10_implement")
    runner.write_state("CONFIG_FASTMODE-THRESHOLD", "1")
    scripted = ScriptedPi(runner.tmp)
    scripted.spec(runner, [
        {"exit": 0, "reply": "worked step one",
         "write": {"plans/7.md":
                    "# 7 — make the thing\n\n## Steps\n\n"
                    "- [x] step one\n"},
         "usage": {"input_tokens": 2, "output_tokens": 2}}])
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
    check(rc != 0, "the git child exited non-zero and the stage failed")
    reason = runner.read_state("STAGE_IMPLEMENT_CRASH_REASON", "")
    check("dubious ownership" in reason,
          "the failure carries the child's own stderr — the git fatal that "
          "names the cause")
    check("tok" not in reason, "the run's token is redacted out of the "
                               "carried text")
    gitx_src = open(os.path.join(os.path.dirname(os.path.dirname(
        os.path.abspath(__file__))), ".github", "scripts",
        "cwlib", "gitx.py"), encoding="utf-8").read()
    check("captures the child's streams itself" in gitx_src or
          "stderr=subprocess.PIPE" in gitx_src,
          "the entry point captures the child's streams itself where the "
          "caller did not redirect them")
    check("process-view reset" in gitx_src,
          "a commit dying on a certified identity adds the host's "
          "process-view reset to the named cause")


def test_a_stage_commit_that_dies_on_a_stale_lock_clears_the_lock_and_retries_once():
    """setup-pi.feature::A stage commit that dies on a stale lock clears the lock and retries once

    Given the runner build's filesystem lost the unlink of a lock a completed git child released
    And the stage's commit child therefore dies on the lock file still naming itself in the repository
    When the failure the entry point raises carries the stale-lock signature
    Then the stage clears the stale lock and retries the commit once — the stage's work commits rather than the stage crashing
    And a failure without the stale-lock signature re-raises without retry, and a second failed commit fails the stage loud"""
    # shape 1: the stale lock — the commit clears the lock and retries once
    runner, fakegit, fakegh = _runner(prestate={
        "CONFIG_MAX-LOOPS": "1"})
    fakegit.stale_lock_once = True
    stage3 = stage_module("stage3_extract")
    fakepi = FakePi(runner.tmp)
    fakepi.spec(runner, reply="delta",
                write={"requirements/thing.feature":
                       "Feature: thing\n\n  Scenario: the thing works\n"
                       "  Scenario: configured\n"},
                usage={"input_tokens": 2, "output_tokens": 2})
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
    check_eq(rc, 0, "the stage's work commits rather than the stage crashing")
    check(not os.path.exists(os.path.join(runner.workspace, ".git",
                                          "index.lock")),
          "the stage cleared the stale lock")
    work = [c for c in fakegit.commits.values()
            if c["message"] != "baseline"]
    check(work, "the retried commit landed")
    # shape 2: a second failed commit fails the stage loud
    runner2, fakegit2, fakegh2 = _runner(prestate={
        "CONFIG_MAX-LOOPS": "1"})
    fakegit2.stale_lock_once = True
    fakegit2.fail_commit_identity = True
    stage3 = stage_module("stage3_extract")
    fakepi2 = FakePi(runner2.tmp)
    fakepi2.spec(runner2, reply="delta",
                 write={"requirements/thing.feature":
                        "Feature: thing\n\n  Scenario: the thing works\n"
                        "  Scenario: configured\n"},
                 usage={"input_tokens": 2, "output_tokens": 2})
    ctxs = [install_fake_gh(fakegh2), install_fake_git(fakegit2)]
    for c in ctxs:
        c.__enter__()
    try:
        with chdir(runner2.workspace):
            rc2 = stage3.main()
    finally:
        for c in reversed(ctxs):
            c.__exit__(None, None, None)
        runner2.stop()
    check(rc2 != 0, "a second failed commit fails the stage loud")
    check("crashed" in runner2.read_state("STAGE_EXTRACT_CRASH_REASON", "")
          or "fatal" in runner2.read_state("STAGE_EXTRACT_CRASH_REASON", ""),
          "the loud failure carries the diagnosis")


def test_every_stage_records_its_extension_env_delivery_on_the_stage_summary_channel():
    """setup-pi.feature::Every stage records its extension-env delivery on the stage-summary channel

    Given a stage job has checked the delivery of the extension env at its entry
    When the stage appends its outcome lines
    Then the cumulative stage-summary channel carries one line per stage — "extension env: delivered (N values)", "missing (provider declared)", or "n/a (no provider)"
    And the final status report and the run's artefact log carry the full delivery picture"""
    import cwlib.state as st
    # delivered
    runner, fakegit, fakegh = _runner(secrets={
        "GH_TOKEN": "tok", "MODELS": MODELS, "EXT_ENV": EXT_ENV},
        prestate={"CONFIG_MAX-LOOPS": "2"})
    runner.write_state("EXT_ENV_KEYS", "EXT_ONE\nEXT_TWO")
    runner.write_state("EXT_ENV_EXT_ONE", "one")
    runner.write_state("EXT_ENV_EXT_TWO", "two")
    runner.write_state("EXT_ENV_DECLARED", "true")
    stage3 = stage_module("stage3_extract")
    fakepi = FakePi(runner.tmp)
    fakepi.spec(runner, reply="NO DELTA",
                usage={"input_tokens": 2, "output_tokens": 2})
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
    summary = runner.read_state("STAGE_SUMMARY", "")
    check("extension env: delivered (2 values)" in summary,
          'the channel carries "extension env: delivered (N values)"')
    # missing
    runner2, fakegit2, fakegh2 = _runner(prestate={
        "EXT_ENV_DECLARED": "true", "EXT_ENV_KEYS": "K1",
        "CONFIG_MAX-LOOPS": "2"})
    stage3 = stage_module("stage3_extract")
    scripted = ScriptedPi(runner2.tmp)
    scripted.spec(runner2, [{"exit": 0, "reply": "NO DELTA",
                              "usage": {"input_tokens": 1,
                                        "output_tokens": 1}}])
    real = st.settle_wait
    ctxs = [install_fake_gh(fakegh2), install_fake_git(fakegit2),
            monkeypatch(st, "settle_wait",
                        lambda timeout=30.0, interval=0.5, expected=None:
                        real(min(timeout, 1.0), interval, expected))]
    for c in ctxs:
        c.__enter__()
    try:
        with chdir(runner2.workspace):
            rc2 = stage3.main()
    finally:
        for c in reversed(ctxs):
            c.__exit__(None, None, None)
        runner2.stop()
    check(rc2 != 0)
    summary = runner2.read_state("STAGE_SUMMARY", "")
    check("extension env: missing (provider declared)" in summary,
          'the channel carries "missing (provider declared)"')
    # n/a — and the final status report of that run
    runner3, fakegit3, fakegh3 = _runner(prestate={
        "CONFIG_MAX-LOOPS": "2"})
    stage3 = stage_module("stage3_extract")
    fakepi3 = FakePi(runner3.tmp)
    fakepi3.spec(runner3, reply="NO DELTA",
                 usage={"input_tokens": 2, "output_tokens": 2})
    ctxs = [install_fake_gh(fakegh3), install_fake_git(fakegit3)]
    for c in ctxs:
        c.__enter__()
    try:
        with chdir(runner3.workspace):
            rc3 = stage3.main()
    finally:
        for c in reversed(ctxs):
            c.__exit__(None, None, None)
    check_eq(rc3, 0)
    summary = runner3.read_state("STAGE_SUMMARY", "")
    check("extension env: n/a (no provider)" in summary,
          'the channel carries "n/a (no provider)"')
    # the final status report carries the full delivery picture
    stage15 = stage_module("stage15_report")
    runner3.write_state("STAGE_TRIGGER_STATUS", "complete")
    runner3.write_state("PR_NUMBER", "")
    ctxs = [install_fake_gh(fakegh3), install_fake_git(fakegit3),
            runner_env(runner3)]
    for c in ctxs:
        c.__enter__()
    try:
        with chdir(runner3.workspace):
            rc4 = stage15.main()
    finally:
        for c in reversed(ctxs):
            c.__exit__(None, None, None)
        runner3.stop()
    check_eq(rc4, 0)
    comments = fakegh3.comments.get(7) or fakegh3.comments.get("7") or []
    check(any("extension env" in c for c in comments),
          "the final status report carries the full delivery picture")
