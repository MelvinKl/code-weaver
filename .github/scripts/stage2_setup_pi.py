#!/usr/bin/env python3
"""Factory stage 2 — setup-pi: install pi and configure it for the run.

The run's pi harness is provided per run — all pi configurations are set by
env vars: the model configuration, the additional packages (an empty or
absent provider leaves pi without additional packages), the MCP configuration
and the extension's environment variables, each via the GitHub secret the
consumer workflow's secrets block carries as the element's provider. A named
repo file is no longer a provider of any harness element.

The stage installs the latest version of pi for this workflow run, writes the
provided harness into the agent directory the run's pi invocations resolve
(the runner's pre-existing user-level configuration is replaced for the run,
not what the invocation resolves), and verifies the pi it installed actually
works with a headless smoke check against the selected LLM_MODEL.
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from cwlib import envx
from cwlib import ghx
from cwlib import logx
from cwlib import pi
from cwlib import state
from cwlib import stage
from cwlib import usage

STAGE = "setup-pi"


def _secret(name):
    return os.environ.get(name, "") or ""


def resolve_providers():
    """The run's harness providers, each the run's environment variables —
    the GitHub secrets the consumer workflow's secrets block carries."""
    return {
        "models": _secret("CW_MODELS"),
        "settings": _secret("CW_SETTINGS"),
        "mcp": _secret("CW_MCP"),
        "ext_env": envx.provider_secret(),
    }


def parse_models(content):
    """The provided model configuration (the models file)."""
    if not content.strip():
        return None
    try:
        doc = json.loads(content)
    except ValueError:
        raise stage.StageFailure(
            "pi installation or configuration failed: the provided model "
            "configuration is not valid JSON")
    providers = doc.get("providers")
    if not isinstance(providers, dict) or not providers:
        raise stage.StageFailure(
            "no backend in the provided configuration: the models file carries "
            "no OpenAI-compatible backend URL")
    for name, pdoc in providers.items():
        if isinstance(pdoc, dict) and pdoc.get("baseUrl"):
            return doc, name
    raise stage.StageFailure(
        "no backend in the provided configuration: no provider carries an "
        "OpenAI-compatible backend URL")


def install_npm():
    """Return the runner's npm, installing it first if the runner's PATH
    does not carry one — installing npm is part of the install process of
    pi, not a pre-requisite of the runner's environment.

    The runner image already carries node — the npm shim is a two-command
    away via corepack, so it is tried first. The system package manager
    (apt-get, apk, dnf, yum, pacman) is the fallback, last resort; when the
    runner's user cannot install directly the commands are prefixed with
    sudo where available. Returns the npm bin, or None when the pi install
    cannot be completed."""
    npm = shutil.which("npm")
    if npm:
        return npm
    use_sudo = os.geteuid() != 0 and bool(shutil.which("sudo"))

    def run(cmd, timeout=1800):
        argv = ["sudo"] + cmd if use_sudo else cmd
        try:
            subprocess.run(
                argv, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                timeout=timeout, check=True)
            return True
        except (OSError, subprocess.SubprocessError, subprocess.CalledProcessError):
            return False

    corepack = shutil.which("corepack")
    if corepack:
        # corepack ships with the runner's node — enabling the npm shim is
        # local and fast, unlike the package-manager install, which took
        # ~30 minutes on the runner before it was killed at the timeout.
        logx.log("no npm on the runner's PATH — enabling npm via corepack")
        # corepack's default resolves the newest npm, whose engines line
        # rejects the runner's node (npm 12 needs node ^22.22.2 or newer;
        # the runner carries v22.22.x) — pin the last npm whose engines line
        # accepts it.
        if run([corepack, "enable", "npm"], timeout=300) and run(
                [corepack, "prepare", "npm@10.9.4", "--activate"], timeout=600):
            npm = shutil.which("npm")
            if npm:
                logx.log("npm resolved via corepack at %s" % npm)
                return npm
        logx.log("corepack did not resolve npm — falling back to the system package manager")

    for pkgmgr, cmds in (
        ("apt-get", [["apt-get", "update"],
                     ["apt-get", "install", "-y", "npm"]]),
        ("apk", [["apk", "add", "--no-cache", "npm"]]),
        ("dnf", [["dnf", "install", "-y", "npm"]]),
        ("yum", [["yum", "install", "-y", "npm"]]),
        ("pacman", [["pacman", "-S", "--noconfirm", "npm"]]),
    ):
        if not shutil.which(pkgmgr):
            continue
        logx.log("no npm on the runner's PATH — installing it via %s" % pkgmgr)
        ok = True
        for cmd in cmds:
            if not run(cmd):
                ok = False
                logx.log("%s failed — trying the next package manager" % cmd[0])
                break
        if ok:
            npm = shutil.which("npm")
            if npm:
                return npm
    logx.log("npm is still not on the runner's PATH after the install attempt")
    return None


def install_pi():
    """Install the latest version of pi for this workflow run. A runner whose
    PATH does not carry the agent directory gets it extended for the run, so
    the installed copy resolves on any runner. Returns the installed bin."""
    prefix = os.path.join(os.environ.get("RUNNER_HOME") or os.path.expanduser("~"),
                          ".cw-pi")
    agent_dir = os.path.join(prefix, "agent")
    os.makedirs(agent_dir, exist_ok=True)
    existing = shutil.which("pi")
    binpath = None
    if existing:
        binpath = existing
        logx.log("using the runner's existing pi at %s" % existing)
    else:
        npm = install_npm()
        if not npm:
            raise stage.StageFailure(
                "pi installation or configuration failed: no pi on the runner's "
                "PATH and no npm to install it")
        env = dict(os.environ)
        env["npm_config_prefix"] = prefix
        env["npm_config_ignore_scripts"] = "true"
        try:
            subprocess.run(
                [npm, "install", "-g", "--ignore-scripts",
                 "@earendil-works/pi-coding-agent"],
                env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                timeout=1800, check=True)
        except (OSError, subprocess.SubprocessError, subprocess.CalledProcessError) as e:
            raise stage.StageFailure(
                "pi installation or configuration failed: the npm installation "
                "of @earendil-works/pi-coding-agent failed (%s)" % e)
        binpath = os.path.join(prefix, "bin", "pi")
        if not os.path.exists(binpath):
            raise stage.StageFailure(
                "pi installation or configuration failed: the installed copy "
                "resolves to no executable")
        logx.log("installed the latest pi for the run at %s" % binpath)
    state.write("CW_PI_BIN", binpath)
    state.write("CW_AGENT_DIR", agent_dir)
    state.write("CW_PI_PREFIX", prefix)
    return binpath, agent_dir


def write_harness(providers, agent_dir, resolved):
    """Write the provided harness into the agent directory the run's pi
    invocations resolve — models, settings, mcp, the extension's environment
    file. The runner's pre-existing user-level configuration is replaced for
    the run: the backend definition in the configuration the stage wrote is
    what the smoke check verifies."""
    doc, backend = parse_models(providers["models"]) if providers["models"].strip() else (None, None)
    if doc is None:
        # a run whose environment provides no model configuration fails the
        # setup stage clearly
        raise stage.StageFailure(
            "the run's pi configuration is incomplete: the run's environment "
            "carries no provider for the model configuration")
    with open(os.path.join(agent_dir, "models.json"), "w", encoding="utf-8") as f:
        f.write(providers["models"])
    settings = providers["settings"]
    if settings.strip():
        try:
            sdoc = json.loads(settings)
        except ValueError:
            raise stage.StageFailure(
                "pi installation or configuration failed: the additional-packages "
                "settings are not valid JSON")
        with open(os.path.join(agent_dir, "settings.json"), "w", encoding="utf-8") as f:
            f.write(json.dumps(sdoc))
    else:
        # an empty or absent settings provider leaves pi without additional
        # packages
        with open(os.path.join(agent_dir, "settings.json"), "w", encoding="utf-8") as f:
            f.write("{}")
    if providers["mcp"].strip():
        with open(os.path.join(agent_dir, "mcp.json"), "w", encoding="utf-8") as f:
            f.write(providers["mcp"])
    ext = providers["ext_env"]
    if ext.strip():
        with open(os.path.join(agent_dir, "extension.env"), "w", encoding="utf-8") as f:
            f.write(ext)
    # the selected model must be listed in the run's configuration for the
    # setup stage's smoke check to pass
    model = resolved["llm-model"]
    listed = False
    for pdoc in doc.get("providers", {}).values():
        if not isinstance(pdoc, dict):
            continue
        for m in pdoc.get("models", []) or []:
            mid = m.get("id") if isinstance(m, dict) else str(m)
            if mid == model or mid.endswith("/" + model):
                listed = True
    if not listed:
        raise stage.StageFailure(
            "the run's pi configuration is incomplete: the selected model %r "
            "is not listed in the run's provided model configuration" % model)
    # record the provider's values as state files in the run's state dir —
    # they ride the run's artefact chain and are the substrate of the
    # later stage jobs' delivery check
    state.write("MODELS_JSON", providers["models"])
    # the provider's value-file keys: the later stage jobs' delivery check
    # is subject to the same class of loss as the extension env
    state.write("MODELS_KEYS", "JSON\nBACKEND")
    state.write("MODELS_DECLARED", "true")
    state.write("MODELS_BACKEND", backend or "")
    if providers["settings"].strip():
        state.write("SETTINGS_JSON", providers["settings"])
        state.write("SETTINGS_KEYS", "JSON")
        state.write("SETTINGS_DECLARED", "true")
    else:
        state.write("SETTINGS_KEYS", "")
        state.write("SETTINGS_DECLARED", "false")
    if providers["mcp"].strip():
        state.write("MCP_JSON", providers["mcp"])
        state.write("MCP_KEYS", "JSON")
        state.write("MCP_DECLARED", "true")
    else:
        state.write("MCP_KEYS", "")
        state.write("MCP_DECLARED", "false")
    values = envx.parse_env(providers["ext_env"])
    envx.record_provider(values)
    return backend


def smoke_check(resolved, index=0):
    """The headless smoke check: the stage exits 0 only if the installed pi
    reaches the backend the stage configured with that model and answers.
    An unreachable backend fails the stage clearly."""
    result = pi.call(
        "Reply with exactly: ok",
        model=resolved["llm-model"],
        timeout=min(600, int(resolved["pi-timeout"])),
        stage=STAGE, identity=STAGE, tools=False,
    )
    usage.record(STAGE, index, result.usage, resolved["llm-model"])
    if result.timed_out:
        raise stage.StageFailure(
            "backend unreachable: the smoke check's pi call was cut off at its "
            "time cap and the backend never answered")
    if result.exit_code != 0 or not result.output.strip():
        raise stage.StageFailure(
            "backend unreachable: the installed pi did not reach the backend the "
            "stage configured with model %r and answer (exit %d)"
            % (resolved["llm-model"], result.exit_code))
    logx.log("smoke check passed: pi reached the backend with model %s"
             % resolved["llm-model"])


def body(resolved):
    providers = resolve_providers()
    try:
        binpath, agent_dir = install_pi()
        write_harness(providers, agent_dir, resolved)
        smoke_check(resolved)
    except stage.StageFailure:
        raise
    except Exception as e:
        raise stage.StageFailure("pi installation or configuration failed: %s" % e)
    state.write("LLM_MODEL", resolved["llm-model"])
    state.write("PI_TIMEOUT", resolved["pi-timeout"])
    stage.finish(STAGE, "complete")


def main():
    try:
        stage.run_stage(STAGE, body, required_settings=("llm-model",))
    except stage.StageFailure as e:
        print("setup-pi stage failed: %s" % e)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
