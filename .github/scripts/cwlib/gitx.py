"""The single git entry point.

Every git call of the run — a stage's commit, the guard's diff, one of the
workflow's inline step programs — routes through this one mockable function.
The test suite mocks this one function and no test spawns the real git
executable: the suite never reads the runner's git configuration and can
never touch a real repository's state.

What the entry point owns:
- the workspace's safe.directory entry in each child's own managed
  environment (beside the runner user's home and the current working
  directory) — a child's git works whatever the runner user's global git
  configuration holds, and no step dies with "detected dubious ownership";
  a write that cannot land warns and continues — the job must never die on
  the trust;
- the extension-env values the run's entry certified: a value the process
  environment still carries wins (leave-untouched), a value the host has
  since lost is re-derived from the entry's own file; where the file itself
  reads empty the failure names the host's process-view reset as the cause;
- the run's commit identity: the declared git-author-name / git-author-email
  inputs (the factory's documented "the identity the run's commits carry"),
  resolved through the configuration surface (action input -> CW_<name> job
  env -> trigger-artifact state); then the provider-certified name and email
  where the provider carries them; then the runner's own git configuration.
  The factory writes no identity of its own; where neither resolves, the
  failure is a factory-level diagnosis that names the declared provider whose
  values never arrived — the raw git "tell me who you are" fatal is never
  the outermost failure signal of the run;
- stream capture of its own: the entry point captures the child's streams
  itself where the caller did not redirect them, so the child's own stderr
  (the git fatal that names the cause) lands in the raised message regardless
  of where the runner pointed the step, with the run's token redacted out;
- the stale-lock retry: a commit child that dies on a lock a released unlink
  never landed clears the lock and retries once — the work commits rather
  than the stage crashing; a failure without the stale-lock signature
  re-raises without retry, and a second failed commit fails the stage loud.
"""
import os
import subprocess

from . import envx
from . import logx

STALE_LOCK_SIGNATURES = (
    "unable to create",
    "index.lock: file exists",
    "index.lock' exists",
    "could not lock config file",
)


class GitFailure(Exception):
    """Carries the child's own diagnosis in the failure: the git fatal that
    names the cause (a stale lock a released unlink never landed, a
    dubious-ownership refusal, a configuration fatal), redacted."""

    def __init__(self, args, code, stderr, cause=None):
        self.args = list(args)
        self.code = code
        self.stderr = stderr or ""
        self.cause = cause
        text = "git %s exited %s" % (" ".join(self.args), code)
        if self.stderr:
            text += " — git: %s" % _one_line(self.stderr)
        if cause:
            text += " (%s)" % cause
        super(GitFailure, self).__init__(text)

    @property
    def is_stale_lock(self):
        low = self.stderr.lower()
        return any(sig in low for sig in STALE_LOCK_SIGNATURES)

    @property
    def is_identity(self):
        low = self.stderr.lower()
        return ("tell me who you are" in low
                or "empty ident name" in low
                or "user name or email is not set" in low)


def _one_line(text, limit=400):
    text = " ".join(line.strip() for line in text.splitlines() if line.strip())
    return text[:limit]


def _redact(text):
    token = os.environ.get("GH_TOKEN") or ""
    if token and token in text:
        text = text.replace(token, "<redacted>")
    for key in ("GH_TOKEN", "GITHUB_TOKEN"):
        v = os.environ.get(key) or ""
        if v and v in text:
            text = text.replace(v, "<redacted>")
    return text


def workspace():
    return os.environ.get("GITHUB_WORKSPACE") or os.getcwd()


def trust_workspace():
    """Trust the workspace for git before any later step runs git in it:
    read the workspace's safe.directory entry from the runner user's own
    global git configuration. A write that cannot land (a runner user whose
    home is unwritable) warns and continues — the job must never die on the
    trust."""
    ws = workspace()
    try:
        subprocess.run(
            ["git", "config", "--global", "safe.directory", ws],
            env={"PATH": os.environ.get("PATH", "/usr/bin:/bin")},
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            timeout=10, check=False,
        )
        return True
    except (OSError, subprocess.SubprocessError) as e:
        logx.log("warn: could not write the runner user's global git config "
                 "(%s); continuing — the managed child environment carries the "
                 "workspace's safe.directory entry regardless" % (e,))
        return False


def managed_env(cwd=None, identity="stage"):
    """The child's own managed environment: the workspace's safe.directory
    entry (whatever the runner user's global git configuration holds), beside
    the runner user's home and the current working directory, and the
    extension-env values the entry certified, re-derived where the host has
    since lost them from the entry's own file."""
    env = dict(os.environ)
    ws = cwd or workspace()
    env["GIT_CONFIG_COUNT"] = "1"
    env["GIT_CONFIG_KEY_0"] = "safe.directory"
    env["GIT_CONFIG_VALUE_0"] = ws
    envx.apply_to_env(env, identity)
    return env


def git(args, cwd=None, env=None, input_text=None, timeout=300):
    """One git call, one entry point. Raises GitFailure (with the child's
    own stderr) on a non-zero exit."""
    if isinstance(args, str):
        import shlex
        args = shlex.split(args)
    args = list(args)
    env = env if env is not None else managed_env(cwd)
    try:
        proc = subprocess.run(
            ["git"] + args, cwd=cwd, env=env,
            input=input_text,
            stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            timeout=timeout,
        )
    except (OSError, subprocess.SubprocessError) as e:
        raise GitFailure(args, -1, "could not start the git executable: %s" % e)
    stderr = _redact(proc.stderr.decode("utf-8", "replace")) if proc.stderr else ""
    stdout = proc.stdout.decode("utf-8", "replace") if proc.stdout else ""
    if proc.returncode != 0:
        raise GitFailure(args, proc.returncode, stderr)
    return stdout


def git_config_value(name, cwd=None):
    """Read a value from the runner's own git configuration (the source the
    factory uses where the provider is empty or absent)."""
    try:
        return git(["config", "--get", name], cwd=cwd).strip()
    except GitFailure:
        return ""


def resolve_identity(identity="stage"):
    """The run's commit identity: the declared git-author-name /
    git-author-email inputs first (the configuration surface's
    three-source resolution — the action input, the CW_<name> job env, the
    trigger-artifact state), then the extension-env provider's certified
    name and email, then the runner's own git configuration — per value, so
    an empty or absent declared input falls back per value. A factory-level
    diagnosis where neither resolves. The factory writes no identity of its
    own."""
    from . import config as configx
    name = configx.resolve("git-author-name")[0]
    email = configx.resolve("git-author-email")[0]
    if not name:
        name = envx.certified("GIT_AUTHOR_NAME", identity)
    if not email:
        email = envx.certified("GIT_AUTHOR_EMAIL", identity)
    if not name:
        name = git_config_value("user.name")
    if not email:
        email = git_config_value("user.email")
    if name and email:
        return name, email
    declared = envx.provider_declared()
    if declared:
        raise GitFailure(
            ["commit"], -1, "",
            cause="factory diagnosis: the declared extension-env provider "
                  "carries the run's commit identity, but its values never "
                  "arrived in this job and the runner's own git configuration "
                  "carries no commit identity either — the commit child never "
                  "spawns; the factory writes no identity of its own",
        )
    raise GitFailure(
        ["commit"], -1, "",
        cause="factory diagnosis: no commit identity resolvable — the "
              "provider is empty or absent and the runner's own git "
              "configuration carries no commit identity",
    )


def commit(cwd=None, message="", identity="stage", allow_empty=False):
    """Commit the working tree on the branch. A commit child that dies on a
    stale lock clears the lock and retries once; a failure without the
    stale-lock signature re-raises without retry, and a second failed commit
    fails the stage loud. Where a commit dies on an identity the entry
    certified — the host having since reset the process's view, the entry's
    own snapshot file reading empty — the raised failure adds the host's
    process-view reset to the named cause."""
    name, email = resolve_identity(identity)
    args = ["add", "-A"]
    git(args, cwd=cwd)
    args = ["commit",
            "--author", "%s <%s>" % (name, email),
            "-m", message]
    if allow_empty:
        args.append("--allow-empty")
    # the identity rides the commit child's environment as well as the
    # --author flag: git resolves the author from --author but the committer
    # still needs config; the provider-certified identity is the committer
    # too, so a runner with no global git identity still commits cleanly
    commit_env = managed_env(cwd)
    commit_env["GIT_AUTHOR_NAME"] = name
    commit_env["GIT_AUTHOR_EMAIL"] = email
    commit_env["GIT_COMMITTER_NAME"] = name
    commit_env["GIT_COMMITTER_EMAIL"] = email
    try:
        return git(args, cwd=cwd, env=commit_env)
    except GitFailure as e:
        if e.is_stale_lock:
            _clear_lock(cwd)
            logx.log("cleared the stale lock a released unlink never landed; retrying the commit once")
            try:
                return git(args, cwd=cwd, env=commit_env)
            except GitFailure as second:
                raise  # a second failed commit fails the stage loud
        if e.is_identity:
            raise GitFailure(
                e.args, e.code, e.stderr,
                cause=("factory diagnosis: the commit died on a commit "
                       "identity the entry certified — the host has since "
                       "reset the process's view (the entry's own snapshot "
                       "file reads empty); the runner host's, for the runner "
                       "host to make whole"),
            )
        raise


def commit_if_dirty(cwd, message, identity="stage"):
    """Commit the working tree when it is dirty; otherwise skip.

    Returns True when a commit landed, False when the tree was clean. A clean
    tree is never a failure — a stage whose work is already committed (or a
    no-op iteration, or a plan that is already written) must not crash on
    "nothing to commit"; the caller decides what the skip means. A git read
    that fails is treated as clean: the commit is simply not made.
    """
    try:
        dirty = git(["status", "--porcelain"], cwd=cwd).strip()
    except GitFailure:
        dirty = ""
    if not dirty:
        return False
    commit(cwd, message, identity=identity)
    return True


def _clear_lock(cwd=None):
    lock = os.path.join(cwd or workspace(), ".git", "index.lock")
    if not os.path.exists(lock):
        return
    try:
        os.unlink(lock)
    except OSError as e:
        logx.log("warn: could not unlink the stale lock (%s)" % e)


def push(cwd=None, remote="origin", branch="", identity="stage"):
    env = managed_env(cwd, identity)
    return git(["push", remote, branch], cwd=cwd, env=env, timeout=600)
