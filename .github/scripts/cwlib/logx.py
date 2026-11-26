"""Logs, the stage-summary channel, and the crash diagnosis.

Per-iteration logs exist in the workflow log or an artifact, never committed
to the repo: the workflow log is the console this module prints to, and the
state files that ride the run's artefact chain are the persistent copy.

A crashed stage leaves a persistent diagnosis on the runner: the stage's
full traceback is written to the runner's diagnostic log (the workflow log,
visible while the run is young) and a one-line failure reason is carried in
the stage's artifact — a human can read why the stage failed without the job
log (once the job log is no longer retrievable, the artefact line remains).
"""
import os
import sys
import traceback

from . import state

TOKEN_ENVS = ("GH_TOKEN", "GITHUB_TOKEN")


def redact(text):
    for key in TOKEN_ENVS:
        v = os.environ.get(key) or ""
        if v and v in text:
            text = text.replace(v, "<redacted>")
    return text


def log(message):
    """One line to the workflow log (the runner's diagnostic log)."""
    print(redact(str(message)))
    sys.stdout.flush()


def stage_log(stage, line):
    """Append to the stage's per-iteration log in the run's state (the
    artefact copy beside the workflow log; never committed to the repo)."""
    key = "stage-log-%s" % stage
    state.write(key, (state.read(key, "") + "\n" if state.has(key) else "") + redact(line))
    print(redact(line))


def stage_summary(stage, line):
    """The cumulative stage-summary channel: one line per stage, appended by
    each stage as it appends its outcome lines. The final status report and
    the run's artefact log carry the full picture."""
    key = "STAGE_SUMMARY"
    state.write(key, (state.read(key, "") + "\n" if state.has(key) else "") + redact(line))
    print(redact(line))


def crash(stage, exc):
    """The crash channel: the stage's full traceback to the runner's
    diagnostic log, a one-line failure reason into the stage's artifact.
    Returns the one-line reason."""
    tb = traceback.format_exc()
    print("CRASH in stage '%s' — full traceback (runner's diagnostic log):" % stage)
    print(redact(tb))
    reason = "stage %s crashed: %s: %s" % (stage, type(exc).__name__, redact(str(exc)))[:200]
    state.write("STAGE_%s_CRASH_REASON" % stage.upper(), reason)
    state.write("STAGE_%s_STATUS" % stage.upper(), "failed")
    stage_summary(stage, "%s: failed — %s" % (stage, reason))
    return reason
