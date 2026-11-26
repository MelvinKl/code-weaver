"""The stage entry: configuration, delivery checks, the crash channel.

A stage resolves its inputs without trusting the runner's env plumbing: the
value comes from the action input, the CW_<name> job env, or the trigger
artifact's state files — which exist regardless. A stage job may not take
trigger values from the job-outputs relay. The stage fails with a precise
error only if all three sources are absent (and the setting has no default).

Every stage records its extension-env delivery on the stage-summary channel:
one line per stage — "extension env: delivered (N values)", "missing
(provider declared)" or "n/a (no provider)". The final status report and the
run's artefact log carry the full delivery picture.

Every program of the run applies the recorded extension env to its own
process at its entry, and the entry persists the values it applied to a
state file of its own.
"""
import os
import sys

from . import config as configx
from . import envx
from . import gitx
from . import logx
from . import state


class StageFailure(Exception):
    """A stage-level failure: the run stops after this stage, and the
    report renders the failure summary (which stage failed and why)."""


def enter(stage, required_settings=(), settle_timeout=30.0):
    """The shared stage entry, run before any pi call of the stage.

    1. Resolve the run's configuration (the three sources, in order) and
       record the resolved-configuration record.
    2. Run the delivery check at the entry: it verifies that a declared
       provider's recorded values were restored into the job — the extension
       env first (its values are applied to this process at the entry and
       persisted to the entry's own state file), then the run's other
       harness providers. A declared provider whose values did not arrive
       fails the stage at its entry; a harness that would otherwise fall
       back silently is treated as the same class of loss.
    3. Trust the workspace for git before any later step runs git in it.
    """
    try:
        resolved = configx.resolve_all()
    except configx.ConfigurationError as e:
        logx.crash(stage, e)
        raise StageFailure(str(e))
    for name in required_settings:
        try:
            configx.resolve(name)
        except configx.ConfigurationError as e:
            logx.crash(stage, e)
            raise StageFailure(str(e))
    configx.record_resolved(resolved)

    summary_lines = []
    try:
        line = envx.delivery_check(settle_timeout=settle_timeout, identity=stage)
        summary_lines.append(line)
        summary_lines.extend(envx.harness_delivery_check(settle_timeout=settle_timeout))
    except envx.StageEntryFailure as e:
        if str(e).startswith("declared provider 'extension-env'"):
            logx.stage_summary(stage, "extension env: missing (provider declared)")
        logx.crash(stage, e)
        state.write("STAGE_%s_STATUS" % stage.upper(), "failed")
        logx.stage_summary(stage, "%s: failed — %s" % (stage, e))
        raise StageFailure(str(e))

    gitx.trust_workspace()
    for line in summary_lines:
        logx.stage_summary(stage, line)
    return resolved


# the stage-tip baseline lives with the state (the stage scripts call
# state.record_stage_tip); re-exported here for callers that use the stage
# module's name
from .state import record_stage_tip  # noqa: E402


def finish(stage, status, reason=""):
    """Record the stage's outcome: STAGE_<stage>-STATUS rides the run's
    state, the stage-summary channel carries the outcome lines, and — for a
    completed stage whose work is committed and pushed to the AI branch — a
    run terminated after that stage loses none of the completed stage's
    work."""
    su = stage.upper()
    state.write("STAGE_%s_STATUS" % su, status)
    if reason:
        state.write("STAGE_%s_REASON" % su, reason)
    label = {"complete": "stage complete",
             "skipped": "skipped",
             "failed": "failed"}.get(status, status)
    logx.stage_summary(stage, "%s: %s%s" % (stage, label,
                     (" — " + reason if reason else "")))
    return status


def run_stage(stage, body, required_settings=(), settle_timeout=30.0):
    """One stage: entry, body, crash channel. A crashed stage leaves a
    persistent diagnosis on the runner (the full traceback in the runner's
    diagnostic log, the one-line failure reason in the stage's artifact)."""
    resolved = enter(stage, required_settings=required_settings,
                     settle_timeout=settle_timeout)
    try:
        body(resolved)
    except StageFailure as e:
        # a clear body failure records the failure beside the run's state,
        # like the entry's own failure path: the report renders it and the
        # run's artefact carries the stage's outcome
        state.write("STAGE_%s_STATUS" % stage.upper(), "failed")
        state.write("STAGE_%s_REASON" % stage.upper(), str(e))
        logx.stage_summary(stage, "%s: failed — %s" % (stage, e))
        raise
    except Exception as e:
        reason = logx.crash(stage, e)
        raise StageFailure(reason)
    return resolved
