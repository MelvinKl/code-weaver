#!/usr/bin/env python3
"""Factory stage 10 — implement: the plan is implemented as code, tests,
arc42 docs and README — one step at a time, or in a single iteration where
the plan's step count is below the fastmode threshold. Only the current
issue's plan is editable.

The plan is a live Jira-ticket state tracker: the next open step is worked
and marked done each invocation (or, below the fastmode threshold, every
step is worked in a single iteration); a re-run resumes exactly where the
last run left off. The plan is handed to pi as its files — the current
issue's plan file is expanded to that file as an @-argument, and no
directory is ever passed as an @-argument.

Every completed implementation step is committed and pushed on the AI
branch before the next step starts. The stage's completion log tracks the
plan's steps: "step <done>/<total> of the plan done; <remaining> step(s)
remain". A run whose only remaining open steps are owner-only defers them
to the requirements owner and logs the step count before completing; the
owner-only steps stay open in the plan file.

Only the plan file's **Steps** checklist counts as the plan — the acceptance
criteria (and any other checklist sections) carried by the same file are
context, never steps. A completed step whose changes are already on the
branch (the tree is clean) commits nothing rather than crashing on the
empty commit.

Steps explicitly marked owner-only / not-code (e.g. "Owner performs this",
"not-code", "not applicable", "deferred") and requirements-stage-only steps
(e.g. "requirements stage only", "off-limits to implementation", "left open
for the requirements owner") are never handed to pi: they are skipped with
a log line and are not the loop's retry target. A run whose
only remaining open steps are owner-only defers them to the requirements
owner and completes the stage rather than failing the run — the owner-only
steps stay open in the plan file, and the stage completes instead of
spinning to the iteration cap or failing the run. Every iteration —
fastmode and per-step alike — commits and pushes its completed work, and
the residual commit/push runs on the failure path too, so a nearly-done
run never loses the work it completed before it failed.
"""
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from cwlib import gherkinx
from cwlib import gitx
from cwlib import logx
from cwlib import pi
from cwlib import prompts
from cwlib import state
from cwlib import stage
from cwlib import usage

STAGE = "implement"

OPEN = re.compile(r"^- \[ \] ", re.M)
DONE = re.compile(r"^- \[[xX]\] ", re.M)
TOTAL = re.compile(r"^- \[[ xX]\] ", re.M)
STEPS_HEADING = re.compile(r"^##\s+Steps\b", re.M | re.I)
NEXT_HEADING = re.compile(r"^##\s+\S", re.M)
OWNER_STEP = re.compile(
    r"owner[-_ ]?only|owner[-_ ]?performs|not[-_ ]?(?:code|applicable)|n/a|"
    r"defer(?:red)?|not_code",
    re.IGNORECASE)

# A step the implementation stage must never take because it is a
# requirements-stage / owner work item, whatever the exact phrasing. Recognizes
# the phrasing plans actually carry: a requirements-only step (e.g.
# "requirements stage only", "requirements-only"), a step the implementation
# stage must not edit, off-limits work and steps left for the requirements
# owner (e.g. "left open for the requirements owner").
REQUIREMENTS_OWNER_STEP = re.compile(
    r"requirements[-/ ]stage[- ]only|requirements[-/ ]only|off[- ]limits|"
    r"must not edit\s+requirements|not\s+(?:part of|editable by)\s+(?:the\s+)?implementation|"
    r"left open for the requirements owner",
    re.IGNORECASE)


def _owner_only(step_text):
    """A step explicitly marked owner-only / not-code — one pi must never
    work. Matches the marker convention: owner-only, owner performs,
    not-code, not code, not applicable, not-applicable, not_code/n/a and
    defer/deferred, including a trailing (owner-only) / (not-code) /
    (not-applicable) parenthetical, and the requirements-stage-only phrasing
    (requirements stage only, requirements-only, must-not-edit-requirements,
    off-limits, left open for the requirements owner) — a step the
    implementation stage must never take, whatever its phrasing."""
    text = step_text or ""
    return bool(OWNER_STEP.search(text) or REQUIREMENTS_OWNER_STEP.search(text))


def _steps_section(text):
    """The plan file's Steps section only. The acceptance criteria (and any
    other checklist sections) carried by the same file are context, never
    steps. Where the plan carries no Steps heading the whole file is the
    section — a plan without structure is still a plan."""
    header = STEPS_HEADING.search(text)
    if not header:
        return text
    rest = text[header.end():]
    end = NEXT_HEADING.search(rest)
    return rest[:end.start()] if end else rest


def read_plan(resolved):
    pf = state.read("PLAN_FILE", "%s/%s.md" % (resolved["plan-dir"].rstrip("/"),
                                               state.read("ISSUE_NUMBER", "")))
    if not os.path.isfile(pf):
        return None
    text = open(pf, "r", encoding="utf-8").read()
    section = _steps_section(text)
    total = len(TOTAL.findall(section))
    open_count = len(OPEN.findall(section))
    done_steps = len(DONE.findall(section))
    first_open = None
    open_steps = []
    for line in section.splitlines():
        if line.startswith("- [ ] "):
            open_text = line[6:]
            open_steps.append({"text": open_text,
                               "owner_only": _owner_only(open_text)})
            if first_open is None:
                first_open = open_text
    return {"path": pf, "text": text, "total": total,
            "open": open_count, "done": done_steps,
            "first_open": first_open, "open_steps": open_steps}


def mark_step_done(pf, step_text):
    text = open(pf, "r", encoding="utf-8").read()
    header = STEPS_HEADING.search(text)
    start = header.end() if header else 0
    tail_start = len(text)
    if header:
        end = NEXT_HEADING.search(text, header.end())
        if end:
            tail_start = end.start()
    body = text[start:tail_start]
    lines = body.splitlines(keepends=True)
    for i, line in enumerate(lines):
        stripped = line.rstrip("\r\n")
        if stripped.startswith("- [ ] ") and stripped[6:] == step_text:
            lines[i] = line.replace("- [ ] ", "- [x] ", 1)
            break
    with open(pf, "w", encoding="utf-8") as f:
        f.write(text[:start] + "".join(lines) + text[tail_start:])


def _workable_open_steps(plan):
    """The plan's open steps that pi is allowed to work — owner-only /
    not-code steps are excluded from the pi target."""
    return [s for s in plan.get("open_steps") or []
            if not s.get("owner_only")]


def work(resolved, plan, all_steps):
    """One pi call of the implement stage: it works the plan's next open
    step (or every step, where the plan is below the fastmode threshold)
    and marks it done in the plan file when finished. The plan files and the
    system prompt are the only project files handed to pi in full; everything
    else is referenced by path. Owner-only / not-code steps are never handed
    to pi."""
    issue_number = state.read("ISSUE_NUMBER", "")
    issue_title = state.read("ISSUE_TITLE", "")
    issue_body = state.read("ISSUE_BODY", "") or "(the issue body is empty)"
    baseline = state.read("BASELINE_REF", "HEAD")
    changed_files, deltas = gherkinx.changed_oracle_files(baseline)
    delta_text = "\n".join(d for d in deltas if d.strip())
    requirement_changes = (delta_text.strip() or
                           "(no requirement changes — this is a bug-labelled "
                           "run; the issue above is what the implementation "
                           "must cover)")
    changed_files_text = ("\n".join("- " + f for f in changed_files)
                          or "(none)")
    req_dir = resolved["requirements-dir"].rstrip("/")
    doc_dir = resolved["doc-dir"].rstrip("/")
    threshold = int(resolved["fastmode-threshold"] or 5)
    fastmode = plan["total"] and plan["open"] < threshold

    workable = _workable_open_steps(plan)
    first_workable = workable[0]["text"] if workable else None
    if fastmode:
        directive = ("work EVERY open step of the plan that is not owner-only "
                     "in this single iteration and mark every step done "
                     "(`- [x]`) when finished — the plan is below the fastmode "
                     "threshold of %d steps; owner-only / not-code steps are "
                     "never worked and never marked done — skip them" % threshold)
    else:
        directive = ("work exactly ONE open step — the first open step that "
                     "is not owner-only, reading from the top of the Steps "
                     "checklist"
                     + (" ('%s')" % first_workable if first_workable else "")
                     + " — and mark that step done (`- [x]`) in the plan file "
                       "when finished")
    brownfield = ""
    if state.read("BROWNFIELD") == "true":
        brownfield = (
            "This is a brownfield run: the implementation changes no source "
            "code — the changed files are the tests and the issue's plan "
            "file. The existing tests are adjusted to reference the "
            "requirements they describe; each adjusted test that implements "
            "a scenario cites it in its docstring as "
            "<feature file>::<scenario name>."
        )
    prompt = prompts.render("implement", {
        "ISSUE_NUMBER": issue_number,
        "ISSUE_TITLE": issue_title,
        "ISSUE_BODY": issue_body,
        "REQUIREMENT_CHANGES": requirement_changes,
        "CHANGED_FILES": changed_files_text,
        "PLAN_FILE": plan["path"],
        "PLAN_FILE_CONTENT": plan["text"],
        "SYSTEM_PROMPT_CONTENT": prompts.SYSTEM_PROMPT,
        "STEP_DIRECTIVE": directive + ("" if plan["first_open"]
                                       else " (no open step remains)"),
        "REQUIREMENTS_DIR": req_dir + "/",
        "DOC_DIR": doc_dir + "/",
        "TESTS_DIR": "tests/",
        "BROWNFIELD_NOTE": brownfield,
    })
    at_files = [plan["path"]]
    return pi.call(prompt, at_files=tuple(at_files), stage=STAGE,
                   identity=STAGE, cwd=os.environ.get("GITHUB_WORKSPACE"))


def _commit_and_push(issue_number, message, workspace):
    """Commit the working tree and push the AI branch — the shared block
    run after every iteration and on the failure path. A dirty tree is
    committed (and pushed); a clean tree is a no-op, logged."""
    try:
        dirty = gitx.git(["status", "--porcelain"], cwd=workspace).strip()
    except gitx.GitFailure:
        dirty = ""
    if not dirty:
        logx.stage_log(STAGE, "no working-tree changes to commit — the "
                              "commit is skipped")
        return
    gitx.commit(workspace, "code-weaver: issue %s — %s" % (issue_number, message),
                identity=STAGE)
    branch = state.read("AI_BRANCH", "")
    if branch:
        gitx.push(workspace, "origin", branch, identity=STAGE)


def step_log(plan):
    remaining = plan["open"]
    logx.stage_log(STAGE, "step %d/%d of the plan done; %d step(s) remain"
                   % (plan["done"], plan["total"], remaining))
    if remaining == 0:
        logx.stage_log(STAGE, "all %d steps of the plan done — the only line "
                               "the stage prints that calls the stage complete"
                       % plan["total"])


def body(resolved):
    # an empty implementation plan skips the implement step — the stage is
    # skipped with no error and the next stage runs on the empty work
    if state.read("NO_PLAN") == "true":
        stage.finish(STAGE, "skipped", "the implementation plan is empty — "
                                       "the implement step is skipped")
        return
    plan = read_plan(resolved)
    if plan is None:
        stage.finish(STAGE, "skipped", "no plan file — the implement step is "
                                       "skipped on the empty work")
        return
    if plan["open"] == 0:
        # an empty implementation on an already-implemented branch is a
        # no-op, not an error: a re-triggered run finds every step still
        # marked done in the plan file
        stage.finish(STAGE, "complete", "no open step — the branch already "
                                        "carries the implemented work")
        return

    state.record_stage_tip(STAGE)
    cap = int(resolved["max-loops"] or 25)
    threshold = int(resolved["fastmode-threshold"] or 5)
    baseline = state.read("BASELINE_REF", "HEAD")
    iteration = 0
    empty_tolerance = 0
    skipped_logged = set()
    try:
        while True:
            if cap != 0 and iteration >= cap:
                plan = read_plan(resolved) or plan
                raise stage.StageFailure(
                    "the implement loop reached its cap of %d iterations and the "
                    "plan still has open steps" % cap)
            # owner-only / not-code steps never reach pi: they are logged
            # and skipped, and are not the loop's retry target
            for s in plan.get("open_steps") or []:
                if s.get("owner_only") and s["text"] not in skipped_logged:
                    logx.stage_log(STAGE, "skipping owner-only step "
                                           "%r — not handed to pi; left open "
                                           "for the requirements owner" % s["text"])
                    skipped_logged.add(s["text"])
            workable = _workable_open_steps(plan)
            if not workable:
                # every remaining open step is owner-only / not-code /
                # requirements-stage-only: defer the steps to the
                # requirements owner and complete the stage rather than
                # failing the whole run
                step_log(plan)
                logx.stage_log(
                    STAGE, "no workable open step remains — the remaining open "
                             "step(s) are owner-only and are left open for the "
                             "requirements owner; the implement stage completes")
                break
            # a plan below the fastmode threshold is implemented in a single
            # iteration; the stage runs no further per-step iteration for the plan
            if plan["total"] and plan["open"] < threshold:
                all_steps = True
            else:
                all_steps = False
            iteration += 1
            result = work(resolved, plan, all_steps)
            usage.record(STAGE, iteration, result.usage, resolved["llm-model"])
            if result.timed_out:
                logx.stage_log(STAGE, "the pi call was cut off at its time cap "
                                      "(exit 124) — the partial work is committed "
                                      "and judged like any other iteration; the "
                                      "loop retries within its bounded budget")
            elif result.exit_code != 0:
                if not result.output.strip():
                    empty_tolerance += 1
                    if empty_tolerance > 2:
                        # an empty implementation on an empty tree fails cleanly:
                        # the branch carries no diff against the run's baseline
                        # and the implementation plan is not empty and has steps
                        diff = ""
                        try:
                            diff = gitx.git(["diff", "--stat", baseline, "HEAD"])
                        except gitx.GitFailure:
                            diff = ""
                        if not diff.strip():
                            raise stage.StageFailure(
                                "model kept returning empty output — the branch "
                                "carries no diff against the run's baseline and the "
                                "implementation plan is not empty and has steps")
                    continue  # the same iteration is retried without counting
                raise stage.StageFailure(
                    "the implement pi call failed (exit %d)" % result.exit_code)
            new_plan = read_plan(resolved)
            if new_plan is None:
                raise stage.StageFailure("the plan file disappeared during the stage")
            progressed = new_plan["done"] > plan["done"] or new_plan["open"] < plan["open"]
            if not progressed and not result.output.strip():
                empty_tolerance += 1
                if empty_tolerance > 2:
                    diff = ""
                    try:
                        diff = gitx.git(["diff", "--stat", baseline, "HEAD"])
                    except gitx.GitFailure:
                        diff = ""
                    if not diff.strip():
                        raise stage.StageFailure(
                            "model kept returning empty output — the bounded "
                            "retry tolerance is exhausted")
                logx.stage_log(STAGE, "empty response changed no step — the same "
                                      "iteration is retried without counting against "
                                      "the cap (tolerance bounded at 2)")
                plan = new_plan
                continue
            step_log(new_plan)
            # every iteration — fastmode and per-step alike — commits and
            # pushes its completed work before the next iteration starts (or
            # the stage finishes): a completed step whose changes are already
            # on the branch commits nothing — a clean tree is not an error
            # worth failing the stage on. The fastmode commit is plan-level —
            # its first open step may be None when every workable step is
            # done — and the per-step commit names the step it completed.
            _commit_and_push(
                state.read("ISSUE_NUMBER", ""),
                "implement" if all_steps
                else (new_plan["first_open"] or "step")[:60],
                os.environ.get("GITHUB_WORKSPACE"))
            if new_plan["open"] == 0:
                # only when the plan file has no open step left does the stage
                # log the all-steps-done line
                step_log(new_plan)
                break
            plan = new_plan
    finally:
        # the loop's residual work — a fastmode single iteration, or a
        # failure path that left completed work uncommitted — is committed
        # and pushed like every completed step: a terminated run loses no work.
        # The per-iteration commit from the loop makes this a no-op on a clean
        # tree.
        _commit_and_push(state.read("ISSUE_NUMBER", ""), "implement",
                         os.environ.get("GITHUB_WORKSPACE"))
    stage.finish(STAGE, "complete")


def main():
    try:
        stage.run_stage(STAGE, body)
    except stage.StageFailure as e:
        # the failure is recorded beside the run's state: the outcome rides
        # the artefact chain to the report job like every other stage status
        stage.finish(STAGE, "failed", str(e))
        print("implement stage failed: %s" % e)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
