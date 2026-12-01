"""The suite's harness: a homegrown, stdlib-only test harness.

The suite's runner is a stdlib-only script in the tree: it runs on the
runner's default python interpreter without a pytest module, and without a
venv or ensurepip to install one.
"""
import os
import tempfile
import contextlib
import sys



class Skip(Exception):
    """A test raises Skip where its subject is absent (e.g. the oracle is
    skipped-not-failed where the parser port is absent). A skipped test is
    reported as skipped, not failed."""

    def __init__(self, reason="skipped"):
        super(Skip, self).__init__(reason)
        self.reason = reason


def check(cond, msg="assertion failed"):
    if not cond:
        raise AssertionError(msg)


def check_eq(a, b, msg=None):
    if a != b:
        raise AssertionError(msg or "%r != %r" % (a, b))


@contextlib.contextmanager
def monkeypatch(target, name, value):
    """Set (or add) an attribute on a module, restoring it on exit."""
    old = getattr(target, name, None)
    added = old is None
    setattr(target, name, value)
    try:
        yield value
    finally:
        if added:
            delattr(target, name)
        else:
            setattr(target, name, old)


@contextlib.contextmanager
def envpatch(pairs):
    """Set env vars, restoring the prior values on exit."""
    old = {k: os.environ.get(k) for k in pairs}
    for k, v in pairs.items():
        if v is None:
            os.environ.pop(k, None)
        else:
            os.environ[k] = v
    try:
        yield
    finally:
        for k, v in old.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v


class FakeRunner(object):
    """A simulated GitHub Actions runner for one stage: a temp workspace
    (the checked-out target repo tree), the run's state dir in the runner's
    temp dir, and the job environment (GH_TOKEN, the event payload, the
    consumer's CW_* settings as the runner's with:→INPUT_* bindings and
    CW_<name> job env — omit any to simulate a runner that breaks the env
    plumbing)."""

    def __init__(self, inputs=None, secrets=None, event=None, repo="acme/target",
                 default_branch="main", files=None, broken_plumbing=False,
                 prestate=None, home=None, event_name="issues"):
        self.tmp = tempfile.mkdtemp(prefix="cw-fakerunner-")
        self.workspace = os.path.join(self.tmp, "workspace")
        os.makedirs(self.workspace, exist_ok=True)
        self.state_dir = os.path.join(self.tmp, "cw-state")
        os.makedirs(self.state_dir, exist_ok=True)
        self.inputs = dict(inputs or {})
        self.secrets = dict(secrets or {})
        self.repo = repo
        self.default_branch = default_branch
        self.files = files or {}
        self.broken_plumbing = broken_plumbing
        self.event_name = event_name
        for path, content in self.files.items():
            p = os.path.join(self.workspace, path)
            os.makedirs(os.path.dirname(p), exist_ok=True)
            with open(p, "w", encoding="utf-8") as f:
                f.write(content)
        if prestate:
            for k, v in prestate.items():
                with open(os.path.join(self.state_dir, k), "w", encoding="utf-8") as f:
                    f.write(v)
        event_path = os.path.join(self.tmp, "event.json")
        import json
        with open(event_path, "w", encoding="utf-8") as f:
            json.dump(event if event is not None else {"issue": {"number": 7},
                                                       "repository": {"default_branch": default_branch}}, f)
        self.event_path = event_path

    def start(self):
        pairs = {
            "GITHUB_WORKSPACE": self.workspace,
            "GITHUB_REPOSITORY": self.repo,
            "GITHUB_API_URL": "https://api.github.example.invalid",
            "GITHUB_EVENT_NAME": self.event_name,
            "GITHUB_EVENT_PATH": self.event_path,
            "GITHUB_BASE_REF": "",
            "GITHUB_REF": "refs/heads/" + self.default_branch,
            "GITHUB_REF_NAME": self.default_branch,
            "RUNNER_TEMP": os.path.join(self.tmp, "runner-temp"),
            "RUNNER_HOME": os.path.join(self.tmp, "runner-home"),
            "CW_STATE_DIR": self.state_dir,
            # an unset GH_TOKEN secret expands to an empty string on the
            # runner — model that faithfully (tests that need a working
            # token pass secrets={"GH_TOKEN": ...} explicitly)
            "GH_TOKEN": self.secrets.get("GH_TOKEN", ""),
            "HOME": os.path.join(self.tmp, "runner-home"),
            "GITHUB_OUTPUT": os.path.join(self.tmp, "github-output"),
        }
        os.makedirs(pairs["RUNNER_TEMP"], exist_ok=True)
        os.makedirs(pairs["RUNNER_HOME"], exist_ok=True)
        # the simulated runner is hermetic: strip any ambient CW_*/INPUT_*
        # settings carried by the host process (this test process may itself
        # run inside a factory run) so the fixtures below are the only
        # resolution source. envpatch restores the host values at stop().
        for key in list(os.environ):
            if key in pairs:
                continue
            if key.startswith("CW_") or key.startswith("INPUT_"):
                pairs[key] = None
        if not self.broken_plumbing:
            # the runner's with:→INPUT_* binding and the job's CW_<name> env
            for name, value in self.inputs.items():
                if value in (None, ""):
                    continue
                pairs["INPUT_" + name.upper()] = value
                pairs["CW_" + name.upper()] = value
            for name, value in self.secrets.items():
                if name == "GH_TOKEN" or value in (None, ""):
                    continue
                pairs["CW_" + name.upper()] = value
        self._envpatch = envpatch(pairs)
        self._envpatch.__enter__()
        return self

    def write_state(self, key, value):
        with open(os.path.join(self.state_dir, key), "w", encoding="utf-8") as f:
            f.write(value)

    def read_state(self, key, default=None):
        try:
            with open(os.path.join(self.state_dir, key), "r", encoding="utf-8") as f:
                return f.read()
        except OSError:
            return default

    def write_file(self, path, content):
        p = os.path.join(self.workspace, path)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "w", encoding="utf-8") as f:
            f.write(content)

    def read_file(self, path, default=None):
        try:
            with open(os.path.join(self.workspace, path), "r", encoding="utf-8") as f:
                return f.read()
        except OSError:
            return default

    def stop(self):
        self._envpatch.__exit__(None, None, None)


def scripts_dir():
    return os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                        ".github", "scripts")


def stage_module(name):
    """Import a factory stage script as a top-level module of the runtime
    tree. The stage scripts live beside the cwlib package, not inside it,
    so they import as stageN_x, never cwlib.stageN_x."""
    import importlib
    scripts = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                           ".github", "scripts")
    if scripts not in sys.path:
        sys.path.insert(0, scripts)
    return importlib.import_module(name)


@contextlib.contextmanager
def chdir(path):
    """Run a block from the given cwd (the workspace for the oracle's
    relative dir resolution), restoring the test process's cwd on exit."""
    old = os.getcwd()
    os.chdir(path)
    try:
        yield
    finally:
        os.chdir(old)
