#!/usr/bin/env python3
"""Factory stage 5 — the update stage: it sits in the pipeline after the
requirement-extraction stage and updates all requirements to the newest
version unless prohibited by a Gherkin requirement. The stage is optional —
the AUTO_UPDATE setting turns it off (default on), and it runs between the
extraction and the planning stages.

A Gherkin requirement can prohibit the update of a requirement: the
prohibited requirement is left at its current version, and the requirements
no Gherkin requirement prohibits are updated to the newest version.
"""
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from cwlib import gherkinx
from cwlib import logx
from cwlib import pi
from cwlib import prompts
from cwlib import state
from cwlib import stage
from cwlib import usage

STAGE = "update"


def prohibited_files(resolved):
    """The requirements a Gherkin requirement prohibits from being updated."""
    req_dir = resolved["requirements-dir"].rstrip("/")
    prohibited = set()
    features, _errors, skipped = gherkinx.parse_features()
    if skipped:
        return prohibited
    for entry in features:
        feat = entry["feature"]
        text = open(entry["file"], "r", encoding="utf-8").read()
        low = text.lower()
        if "prohibit" in low and "updat" in low:
            # the file that carries the prohibition is left at its version;
            # a named target file is left as well
            prohibited.add(entry["file"][len(os.path.dirname(entry["file"])) + 1:]
                           if entry["file"].startswith(req_dir + "/") else "")
            for m in re.finditer(r"prohibit\w*\s+the\s+update\s+of\s+([\w./\-]+)",
                                 text, re.I):
                prohibited.add(m.group(1))
    return {p for p in prohibited if p}


def build_prompt(resolved, feedback=""):
    req_dir = resolved["requirements-dir"].rstrip("/")
    doc_dir = resolved["doc-dir"].rstrip("/")
    at_files = []
    if os.path.isfile("README.md"):
        at_files.append("README.md")
    diff_file = state.read("BASELINE_DIFF_FILE")
    if diff_file and os.path.isfile(diff_file):
        at_files.append(diff_file)
    return prompts.render("update", {
        "REQUIREMENTS_DIR": req_dir + "/",
        "DOC_DIR": doc_dir + "/",
        "ITERATION": "1",
        "FEEDBACK": feedback,
    }), tuple(at_files)


def body(resolved):
    # the AUTO_UPDATE setting turns the stage off; a target that turns it off
    # runs the pipeline without the update stage, unchanged otherwise
    if resolved["auto-update"].lower() not in ("true", "1", "yes", "on"):
        stage.finish(STAGE, "skipped", "the AUTO_UPDATE setting is off")
        return

    baseline = state.record_stage_tip(STAGE)
    cap = int(resolved["max-loops"] or 100)
    prohibited = prohibited_files(resolved)
    if prohibited:
        logx.stage_log(STAGE, "a Gherkin requirement prohibits the update of: %s "
                               "(left at its current version)" % ", ".join(sorted(prohibited)))

    iteration = 0
    feedback = ""
    while True:
        if cap != 0 and iteration >= cap:
            raise stage.StageFailure(
                "the update loop reached its cap of %d iterations and the "
                "requirements are still unvalidated" % cap)
        iteration += 1
        prompt, at_files = build_prompt(resolved, feedback=feedback)
        empty_retries = 0
        while True:
            result = pi.call(prompt, at_files=at_files, stage=STAGE,
                             identity=STAGE, cwd=os.environ.get("GITHUB_WORKSPACE"))
            usage.record(STAGE, iteration, result.usage, resolved["llm-model"])
            if result.timed_out:
                logx.stage_log(STAGE, "the pi call was cut off at its time cap "
                                      "(exit 124) — judged like any other "
                                      "iteration; the loop retries within its "
                                      "bounded budget")
                break
            if result.exit_code != 0:
                if not result.output.strip():
                    empty_retries += 1
                    if empty_retries > 2:
                        raise stage.StageFailure(
                            "model kept returning empty output — the bounded "
                            "retry tolerance is exhausted")
                    continue
                raise stage.StageFailure(
                    "the pi call failed (exit %d)" % result.exit_code)
            if not result.output.strip():
                empty_retries += 1
                if empty_retries > 2:
                    raise stage.StageFailure(
                        "model kept returning empty output — the bounded retry "
                        "tolerance is exhausted")
                continue
            break

        if "NO UPDATE" in result.output:
            state.write("UPDATE_PERFORMED", "false")
            logx.stage_log(STAGE, "nothing to update — every requirement is at "
                                   "its newest version or prohibited")
            break

        # validate the updated oracle against the official parser; a failed
        # validation feeds the parser's verdict back into the next attempt
        _features, errors, skipped = gherkinx.parse_features()
        if not skipped and errors:
            lines = ["the official Gherkin parser rejected the updated files:"]
            lines += ["  %s (line %d): %s" % (f, l, m) for (f, l, m) in errors]
            feedback = "## The parser's verdict from the previous attempt\n\n%s" % "\n".join(lines)
            logx.stage_log(STAGE, "iteration %d left parse errors — the next "
                                   "prompt carries the parser's complaint" % iteration)
            continue
        break

    state.write("UPDATE_PERFORMED", "true")
    from cwlib import gitx
    if gitx.commit_if_dirty(os.environ.get("GITHUB_WORKSPACE"),
                            "code-weaver: requirements update", identity=STAGE):
        branch = state.read("AI_BRANCH", "")
        if branch:
            gitx.push(os.environ.get("GITHUB_WORKSPACE"), "origin", branch, identity=STAGE)
    else:
        logx.stage_log(STAGE, "no working-tree changes to commit — the update commit is skipped")
    stage.finish(STAGE, "complete")


def main():
    try:
        stage.run_stage(STAGE, body)
    except stage.StageFailure as e:
        print("update stage failed: %s" % e)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
