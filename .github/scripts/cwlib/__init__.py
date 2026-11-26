"""Shared runtime of the code-weaver factory.

Every program of the run (a stage script, a shared helper, a workflow's
inline step program) imports from this package. The package locates itself
from its own file location — the runner's GITHUB_ACTION_PATH is only the
first choice where the runner sets it (safety: 'a stage locates its code
without the runner's action var').
"""
import os
import sys


def scripts_dir():
    """The runtime tree's scripts directory, from this file's own location.

    The runner's action var is the first choice where the runner sets it;
    the file's own location is the answer that exists regardless of the
    runner's plumbing.
    """
    via_var = os.environ.get("GITHUB_ACTION_PATH")
    if via_var:
        candidate = os.path.join(os.path.dirname(via_var), "scripts")
        if os.path.isdir(candidate):
            return candidate
    return os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def import_path():
    d = scripts_dir()
    if d not in sys.path:
        sys.path.insert(0, d)
    return d


import_path()
