"""The run's state: one value per file, riding the cumulative artifact.

The state dir lives outside the repo tree (the runner's temp dir) and
rides the run's cumulative workflow artifact — the hand-off relies only on
workflow storage, never on the repo tree, and no state value is ever
committed to the repo.

A file counts *materialised* only when a read of it returns non-empty
content: a file whose entry and size landed but whose data has not is not
certified (the settle wait reads content, not metadata).
"""
import os
import time


def state_dir():
    """The run's state dir. The runner's temp dir is the home of the
    state; a CW_STATE_DIR override exists for the test suite's fakes."""
    d = os.environ.get("CW_STATE_DIR")
    if d:
        return d
    base = os.environ.get("RUNNER_TEMP") or os.environ.get("TEMP") or "/tmp"
    return os.path.join(base, "cw-state")


def _path(key):
    return os.path.join(state_dir(), key)


def record_stage_tip(stage):
    """The branch tip recorded as that stage started — the baseline a
    stage's guard judges that stage's work against (outputs committed by
    earlier stages are not treated as off-limits)."""
    from . import gitx
    try:
        tip = gitx.git(["rev-parse", "HEAD"]).strip()
    except gitx.GitFailure:
        tip = "HEAD"
    write("STAGE_TIP_%s" % stage.upper(), tip)
    return tip


def write(key, value):
    os.makedirs(state_dir(), exist_ok=True)
    with open(_path(key), "w", encoding="utf-8") as f:
        f.write("" if value is None else str(value))
    return _path(key)


def read(key, default=None):
    """Read one state value. Returns the default where the file is absent;
    an empty file reads as empty (an entry whose data never materialised)."""
    try:
        with open(_path(key), "r", encoding="utf-8") as f:
            return f.read()
    except (FileNotFoundError, NotADirectoryError):
        return default
    except OSError:
        return default


def has(key):
    p = _path(key)
    try:
        return os.path.isfile(p)
    except OSError:
        return False


def keys(prefix="", suffix=""):
    if not os.path.isdir(state_dir()):
        return []
    out = []
    for k in sorted(os.listdir(state_dir())):
        if k.startswith(".") and not prefix.startswith("."):
            continue
        if prefix and not k.startswith(prefix):
            continue
        if suffix and not k.endswith(suffix):
            continue
        if os.path.isfile(os.path.join(state_dir(), k)):
            out.append(k)
    return out


def read_all(prefix="", suffix=""):
    return {k: read(k, "") for k in keys(prefix, suffix)}


def delete(key):
    try:
        os.unlink(_path(key))
    except OSError:
        pass


def settle_wait(timeout=30.0, interval=0.5, expected=None):
    """Wait for the restored tree's files to materialise, then certify on a
    content read. A file counts materialised only when a read of it returns
    non-empty content. Returns (landed, never_landed) where never_landed is
    the set of entries that were present but whose data had not arrived by
    the wait's bound — the second shape of a lost provider."""
    deadline = time.monotonic() + timeout
    while True:
        landed = set()
        present = []
        d = state_dir()
        if os.path.isdir(d):
            for k in os.listdir(d):
                if expected is not None and k not in expected:
                    continue
                if os.path.isfile(os.path.join(d, k)):
                    present.append(k)
                    try:
                        with open(os.path.join(d, k), "rb") as f:
                            if f.read():
                                landed.add(k)
                    except OSError:
                        pass
        missing = [k for k in present if k not in landed]
        if not missing or time.monotonic() >= deadline:
            never = set(missing) if time.monotonic() >= deadline or not missing else set(missing)
            return sorted(landed), sorted(set(present) - set(landed))
        time.sleep(interval)


def merge_source(src_state_dir):
    """Copy a state tree (e.g. a fresh restore) into this job's state dir.
    The chain is cumulative: files are added, never deleted."""
    dst = state_dir()
    os.makedirs(dst, exist_ok=True)
    if not os.path.isdir(src_state_dir):
        return 0
    n = 0
    for k in os.listdir(src_state_dir):
        s = os.path.join(src_state_dir, k)
        if not os.path.isfile(s):
            continue
        with open(s, "rb") as f:
            data = f.read()
        with open(os.path.join(dst, k), "wb") as f:
            f.write(data)
        n += 1
    return n
