"""The shared "only X changed" guard — one implementation, four call sites.

All four checks (the requirement-check, the update-check, the plan-check and
the implement-check stage) share this one implementation. Each check:
collects the files changed against its own baseline, compares them against
its per-stage allowed set, and repairs a violation with a pi call — the
off-limits files named, told to be reverted, the stage's own work told to
stay valid — instead of reverting by git and restarting the stage.

A stage's guard judges only that stage's work: it measures the working-tree
changes against the branch tip recorded as that stage started; outputs
committed by earlier stages are not treated as off-limits.

Guard repairs are capped: the same generation stage that keeps leaking the
same off-limits file, where the repair call runs MAX_LOOPS times without
clearing the violation, stops the pipeline with a failure report listing the
violations. A cap of 0 means the loop is uncapped.
"""
import os

from . import envx
from . import gherkinx
from . import gitx
from . import logx
from . import pi
from . import prompts
from . import state
from . import usage

EMPTY_TOLERANCE = 2


class GuardFailure(Exception):
    def __init__(self, violations):
        self.violations = list(violations)
        super(GuardFailure, self).__init__(
            "guard: the stage leaked changes off its allowed set: %s"
            % ", ".join(self.violations))


def allowed_set(kind, ctx):
    """The per-stage allowed file sets.

    requirement-check and update-check: only the requirements dir.
    plan-check: exactly the issue's own plan file.
    implement-check (inverted-allow): the denied set is the protected set —
    the requirements dir and the plan dir; the allow set re-allows exactly
    the current issue's plan file and pycache at any depth; everything else
    is admitted (the tests the implementation has the job to implement are
    never reverted); no other plan file is allowed; the requirements dir
    stays off-limits.
    """
    req = ctx["requirements_dir"].rstrip("/")
    plan = ctx["plan_dir"].rstrip("/")
    plan_file = "%s/%s.md" % (plan, ctx["issue_number"])

    def under(d, f):
        return f == d or f.startswith(d + "/")

    if kind in ("requirement-check", "update-check"):
        return lambda f: under(req, f)
    if kind == "plan-check":
        if ctx.get("no_plan"):
            return lambda f: False
        return lambda f: f == plan_file
    if kind == "implement-check":
        def ok(f):
            if under(req, f):
                return False
            if under(plan, f):
                return f == plan_file or "__pycache__" in f.split("/")
            return True
        return ok
    raise ValueError("unknown guard kind: %s" % kind)


def collect_changes(baseline, ctx):
    """The files changed against the stage's own baseline (the branch tip
    recorded as that stage started): committed since the baseline, plus the
    working tree (staged, unstaged, untracked)."""
    changed = set()
    try:
        out = gitx.git(["diff", "--name-only", baseline, "HEAD"])
        changed.update(l.strip() for l in out.splitlines() if l.strip())
    except gitx.GitFailure:
        pass
    try:
        out = gitx.git(["status", "--porcelain"])
        import re
        for line in out.splitlines():
            m = re.match(r"^\s*([MADRC? U!])\s+(\S+)\s+(.*)$", line)
            paths = []
            if m:
                x, y, z = m.group(2), m.group(3), ""
                if m.group(1) == "??":
                    paths.append(x)
                else:
                    if x != y:  # rename: the new name is what the tree holds
                        paths.append(y)
                    else:
                        paths.append(x)
            else:
                parts = line.split(None, 2)
                if len(parts) >= 3:
                    paths.append(parts[2])
                elif len(parts) == 2:
                    paths.append(parts[1])
            changed.update(p for p in paths if p)
    except gitx.GitFailure:
        pass
    # the run's own machinery is never a violation of the target's tree
    changed.discard(".git")
    return sorted(changed)


def _violations(changed, ok):
    return [f for f in changed if not ok(f)]


def repair(ctx, violations, iteration, feedback=""):
    """The guard calls pi to repair the violation — the stage is not reverted
    and re-run. The call names the off-limits files as the files that
    changed off-limits, instructs pi to revert the changes to the named
    files, and instructs pi to keep the stage's own work valid against the
    task its initial instructions gave it. A failed validation feeds the
    parser's verdict back into the next attempt."""
    prompt = prompts.render("guard-repair", {
        "OFF_LIMITS": "\n".join("- " + v for v in violations),
        "ALLOWED": ctx["allowed_text"],
        "STAGE_TASK": ctx["stage_task"],
        "BASELINE": ctx["baseline"],
        "FEEDBACK": feedback or "",
        "ITERATION": str(iteration),
    })
    at_files = []
    if os.path.isfile(ctx.get("baseline_diff_file", "")):
        at_files.append(ctx["baseline_diff_file"])
    return pi.call(
        prompt,
        at_files=tuple(at_files),
        stage="guard-%s" % ctx["kind"],
        identity=ctx.get("identity", "guard"),
    )


def _clean_after_repair(ctx, violations):
    """Where pi's repair left the off-limits files changed, the guard reverts
    them by git (the repair call is the primary mechanism; this keeps a
    wedged model from pinning the pipeline): the stage's own work stays, the
    off-limits files return to the baseline's content."""
    baseline = ctx["baseline"]
    for v in violations:
        try:
            gitx.git(["checkout", baseline, "--", v])
        except gitx.GitFailure:
            try:
                os.unlink(os.path.join(ctx["cwd"], v))
            except OSError:
                pass


def run(kind, ctx, cap=None):
    """Run the shared guard for one stage: collect, compare, repair in a
    bounded loop, then commit the stage's work. Returns the clean changed
    set. Raises GuardFailure where the cap is exhausted."""
    cap = int(cap if cap is not None else state.read("MAX_LOOPS", "100") or 100)
    baseline = ctx["baseline"]
    ok = allowed_set(kind, ctx)
    iteration = 0
    while True:
        if cap != 0 and iteration >= cap:
            violations = _violations(collect_changes(baseline, ctx), ok)
            if violations:
                raise GuardFailure(violations)
            break
        iteration += 1
        changed = collect_changes(baseline, ctx)
        violations = _violations(changed, ok)
        if not violations:
            logx.stage_log(kind, "guard: OK — only the allowed set changed (%d file(s))"
                           % len(changed))
            return changed
        logx.stage_log(kind, "guard: %d off-limits file(s) — repairing with a pi call: %s"
                       % (len(violations), ", ".join(violations[:8])))
        # the loop's own bookkeeping: an empty model response does not
        # consume the loop budget; the retry tolerance is itself bounded
        empty_retries = 0
        feedback = ""
        while True:
            result = repair(ctx, violations, iteration, feedback=feedback)
            usage.record(kind, iteration, result.usage, ctx.get("model", ""))
            if result.timed_out:
                logx.stage_log(kind, "guard: the pi call was cut off at its time cap "
                                     "(exit 124) — the partial output is judged like "
                                     "any other iteration; the loop retries within its "
                                     "bounded budget")
                break  # judged below, like any other iteration
            if result.exit_code != 0:
                # a pi call that died with no output is a dropped stream, not
                # a broken environment: retry the iteration, consuming the
                # budget only where the failure produced output
                if not result.output.strip():
                    empty_retries += 1
                    if empty_retries > EMPTY_TOLERANCE:
                        _clean_after_repair(ctx, violations)
                        break
                    logx.stage_log(kind, "guard: empty model response — the same "
                                          "iteration is retried without counting "
                                          "against the cap (tolerance bounded at %d)"
                                          % EMPTY_TOLERANCE)
                    continue
                logx.stage_log(kind, "guard: the pi call failed (%d) with output — "
                                      "the violation is repaired deterministically"
                                      % result.exit_code)
                _clean_after_repair(ctx, violations)
                break
            if not result.output.strip() and not result.usage:
                # the model returned no output and changed no file: the same
                # iteration is retried without counting against the cap
                empty_retries += 1
                if empty_retries > EMPTY_TOLERANCE:
                    _clean_after_repair(ctx, violations)
                    break
                logx.stage_log(kind, "guard: empty model response changed no file — "
                                      "the same iteration is retried without counting "
                                      "against the cap (tolerance bounded at %d)"
                                      % EMPTY_TOLERANCE)
                continue
            break
        # a failed validation feeds the parser's verdict back into the next
        # attempt: re-collect and carry the remaining violations' complaint
        changed = collect_changes(baseline, ctx)
        violations = _violations(changed, ok)
        if not violations:
            continue
        # a change the generation stage committed keeps violating the
        # baseline diff after the repair's working-tree revert: the revert
        # lands as a guard commit on top of it, so the committed tree is
        # clean against the baseline and the stage's own work stays
        for v in violations:
            _clean_after_repair(ctx, [v])
        try:
            gitx.commit(ctx["cwd"],
                        "code-weaver: %s guard reverts the off-limits changes" % kind,
                        identity=ctx.get("identity", kind))
        except gitx.GitFailure:
            pass  # nothing new to commit: the re-check below decides
        changed = collect_changes(baseline, ctx)
        violations = _violations(changed, ok)
        if not violations:
            continue
        errors = []
        for f in violations:
            if f.endswith(".feature"):
                for (ff, line, msg) in gherkinx.parse_features([os.path.join(ctx["cwd"], f)])[1]:
                    errors.append("%s (line %d): %s" % (ff, line, msg))
        feedback = "the previous repair attempt left these off-limits changes; " \
                   "the parser's verdict: %s" % ("; ".join(errors) or "the files are still changed")
    # loop exited via break on a clean re-check
    return changed


def check(kind, ctx, cap=None):
    """The call-site entry: run the shared guard, and where it passes, the
    pipeline proceeds (a clean re-check lets the pipeline proceed to the next
    stage without re-running the generation stage)."""
    return run(kind, ctx, cap=cap)
