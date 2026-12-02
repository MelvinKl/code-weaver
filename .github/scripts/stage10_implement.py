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
remain" — and no "stage complete" is printed while any step remains open.

Only the plan file's **Steps** checklist counts as the plan — the acceptance
criteria (and any other checklist sections) carried by the same file are
context, never steps. A completed step whose changes are already on the
branch (the tree is clean) commits nothing rather than crashing on the
empty commit.
"""
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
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
    open_steps = len(OPEN.findall(section))
    done_steps = len(DONE.findall(section))
    first_open = None
    for line in section.splitlines():
        if line.startswith("- [ ] "):
            first_open = line[6:]
            break
    return {"path": pf, "text": text, "total": total,
            "open": open_steps, "done": done_steps, "first_open": first_open}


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


def work(resolved, plan, all_steps):
    """One pi call of the implement stage: it works the plan's next open
    step (or every step, where the plan is below the fastmode threshold)
    and marks it done in the plan file when finished. The plan files and the
    system prompt are the only project files handed to pi in full; everything
    else is referenced by path."""
    issue_number = state.read("ISSUE_NUMBER", "")
    req_dir = resolved["requirements-dir"].rstrip("/")
    doc_dir = resolved["doc-dir"].rstrip("/")
    threshold = int(resolved["fastmode-threshold"] or 5)
    fastmode = plan["total"] and plan["open"] < threshold

    if fastmode:
        directive = ("work EVERY open step of the plan in this single "
                     "iteration and mark every step done (`- [x]`) when "
                     "finished — the plan is below the fastmode threshold of "
                     "%d steps" % threshold)
    else:
        directive = ("work exactly ONE open step — the first open step reading "
                     "from the top of the Steps checklist — and mark that "
                     "step done (`- [x]`) in the plan file when finished")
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
    cap = int(resolved["max-loops"] or 100)
    threshold = int(resolved["fastmode-threshold"] or 5)
    baseline = state.read("BASELINE_REF", "HEAD")
    iteration = 0
    empty_tolerance = 0
    while True:
        if cap != 0 and iteration >= cap:
            plan = read_plan(resolved) or plan
            raise stage.StageFailure(
                "the implement loop reached its cap of %d iterations and the "
                "plan still has open steps" % cap)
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
                    # the branch carries no diff against the run's baseline and
                    # the implementation plan is not empty and has steps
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
        if all_steps:
            step_log(new_plan)
        else:
            step_log(new_plan)
            # every completed implementation step is committed and pushed on
            # the AI branch before the next step starts — a completed step
            # whose changes are already on the branch commits nothing: a
            # clean tree is not an error worth failing the stage on
            try:
                dirty = gitx.git(["status", "--porcelain"],
                                 cwd=os.environ.get("GITHUB_WORKSPACE")).strip()
            except gitx.GitFailure:
                dirty = ""
            if dirty:
                gitx.commit(os.environ.get("GITHUB_WORKSPACE"),
                            "code-weaver: issue %s — %s"
                            % (state.read("ISSUE_NUMBER", ""),
                               (new_plan["first_open"] or "step")[:60]),
                            identity=STAGE)
                branch = state.read("AI_BRANCH", "")
                if branch:
                    gitx.push(os.environ.get("GITHUB_WORKSPACE"), "origin", branch,
                              identity=STAGE)
            else:
                logx.stage_log(STAGE, "no working-tree changes to commit — "
                                      "the per-step commit is skipped")
        if new_plan["open"] == 0:
            # only when the plan file has no open step left does the stage log
            # the all-steps-done line
            step_log(new_plan)
            break
        plan = new_plan
    # the loop's residual work (a fastmode single iteration) is committed and
    # pushed like every completed step: a terminated run loses no work
    try:
        dirty = gitx.git(["status", "--porcelain"]).strip()
    except gitx.GitFailure:
        dirty = ""
    if dirty:
        gitx.commit(os.environ.get("GITHUB_WORKSPACE"),
                    "code-weaver: issue %s — implement"
                    % state.read("ISSUE_NUMBER", ""), identity=STAGE)
        branch = state.read("AI_BRANCH", "")
        if branch:
            gitx.push(os.environ.get("GITHUB_WORKSPACE"), "origin", branch,
                      identity=STAGE)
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
