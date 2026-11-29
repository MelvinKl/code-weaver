"""Headless pi invocations: the run's model calls.

pi runs headless: a stage invokes pi with --print; pi processes the prompt
and exits, and no interactive TUI is opened. Project files are passed to pi
as @file arguments — pi reads the named files as context before answering —
or are referenced by path in the instructions, where pi reads the ones the
task needs on demand with its read tool and the invocation's token overhead
stays small. A file list appears in an instruction only where the set is the
instruction's scope; where a stage must hand a project file to pi in full,
the plan files and the system prompt are the only files it does so with.

A directory is never an @-argument: pi's @-argument handling reads files — a
directory there crashes pi with EISDIR.

Every pi invocation of the run:
- resolves its model configuration from the agent directory the setup stage
  wrote (PI_CODING_AGENT_DIR pinned per invocation — the runner's
  pre-existing user-level configuration is replaced for the run, not what
  the invocation resolves);
- runs with the extension's environment variables in its process environment
  (every CLI the stage spawns runs with the provider's variables present,
  re-derived from the entry's own file where the host has since lost them);
- runs under the run's pi call cap: a call cut off at the cap is reported as
  exit code 124 — the caller judges the partial output like any other
  iteration and the loop retries the model within its bounded budget; a call
  is never treated as a broken environment on those grounds.
"""
import json
import os
import shutil
import signal
import subprocess
import tempfile

from . import envx
from . import state


class PiCallError(Exception):
    pass


class PiResult(object):
    def __init__(self, exit_code, output, timed_out, usage, session_dir, stderr=""):
        self.exit_code = exit_code
        self.output = output
        self.stderr = stderr
        self.timed_out = timed_out
        self.usage = usage
        self.session_dir = session_dir


def pi_binary():
    """The installed copy every later pi invocation in the run uses. A
    runner whose PATH does not carry the agent directory gets it extended
    for the run, so the installed copy resolves on any runner."""
    pin = state.read("CW_PI_BIN")
    if pin and os.path.exists(pin):
        return pin
    on_path = shutil.which("pi")
    if on_path:
        return on_path
    if pin:
        return pin  # let the spawn fail with the precise cause
    return "pi"


def agent_dir():
    pin = state.read("CW_AGENT_DIR")
    if pin:
        return pin
    return os.path.expanduser("~/.pi/agent")


def _at_files_ok(at_files):
    for f in at_files:
        if os.path.isdir(f):
            raise PiCallError(
                "a directory is never an @-argument (pi's @-argument handling "
                "reads files — a directory there crashes pi with EISDIR): %s" % f)
        if not os.path.isfile(f):
            raise PiCallError("an @-file argument of the call is not a file that "
                              "exists: %s" % f)


def _session_usage(session_dir):
    """Parse the call's session for the last usage record."""
    try:
        entries = sorted(os.listdir(session_dir))
    except OSError:
        return None
    usage = None
    for name in entries:
        if not name.endswith(".jsonl"):
            continue
        try:
            with open(os.path.join(session_dir, name), "r", encoding="utf-8") as f:
                for line in f:
                    line = line.strip()
                    if not line:
                        continue
                    try:
                        doc = json.loads(line)
                    except ValueError:
                        continue
                    msg = doc.get("message", doc)
                    u = msg.get("usage") if isinstance(msg, dict) else None
                    if u:
                        usage = u
        except OSError:
            continue
    return usage


def call(prompt, model=None, timeout=None, at_files=(), system=None,
         cwd=None, stage="pi", identity="stage",
         tools=True, extra_env=None):
    """One headless pi call under the run's pi call cap."""
    model = model or state.read("LLM_MODEL", "")
    # the cap is the run's resolved pi-timeout setting: the trigger records
    # it in the artefact state under its setting name, so it resolves through
    # the same three sources as every other setting
    from . import config
    if not timeout:
        try:
            timeout = int(config.resolve("pi-timeout")[0] or 21600)
        except Exception:
            timeout = int(state.read("PI_TIMEOUT", "21600") or 21600)
    else:
        timeout = int(timeout)
    agent = agent_dir()
    binpath = pi_binary()
    session_dir = os.path.join(tempfile.gettempdir(),
                               "cw-pisession-%s" % os.urandom(4).hex())
    os.makedirs(session_dir, exist_ok=True)

    env = dict(os.environ)
    env["PI_CODING_AGENT_DIR"] = agent
    env["PI_SESSION_DIR"] = session_dir
    env["PI_SKIP_VERSION_CHECK"] = "1"
    bin_dir = os.path.dirname(binpath)
    if bin_dir and bin_dir not in env.get("PATH", ""):
        env["PATH"] = bin_dir + os.pathsep + env.get("PATH", "")
    envx.apply_to_env(env, identity)
    if extra_env:
        env.update(extra_env)

    cmd = [binpath, "--print", "--session-dir", session_dir]
    if model:
        cmd += ["--model", model]
    if not tools:
        cmd.append("--no-tools")
    if system is not None:
        cmd += ["--system-prompt", system]
    cmd.append(prompt)
    if at_files:
        _at_files_ok(at_files)
        cmd += ["--"] + list(at_files)

    # the Popen is held so a call cut off at the cap can be killed by
    # process group: subprocess.run would raise the timeout before its
    # return value exists, and the partial output is then unreachable
    proc = subprocess.Popen(
        cmd, cwd=cwd or os.environ.get("GITHUB_WORKSPACE") or os.getcwd(),
        env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        preexec_fn=os.setsid,
    )
    try:
        out_b, err_b = proc.communicate(timeout=timeout)
        code = proc.returncode
        out = out_b.decode("utf-8", "replace") if out_b else ""
        stderr = err_b.decode("utf-8", "replace") if err_b else ""
        timed_out = False
    except subprocess.TimeoutExpired:
        # the call is cut off at the cap and reports exit code 124
        try:
            os.killpg(os.getpgid(proc.pid), signal.SIGKILL)
        except (OSError, ProcessLookupError):
            try:
                proc.kill()
            except OSError:
                pass
        out_b, err_b = proc.communicate()  # drain what the call delivered
        out = out_b.decode("utf-8", "replace") if out_b else ""
        stderr = err_b.decode("utf-8", "replace") if err_b else ""
        code = 124
        timed_out = True
    usage = _session_usage(session_dir)
    return PiResult(code, out, timed_out, usage, session_dir, stderr)
