#!/usr/bin/env python3
"""Factory stage 1 — the trigger: what starts the pipeline, and for which issue.

The trigger records the run's state (the issue number and body, whether the
issue carries the bug label, whether the consumer declares the extension-env
provider), resolves the called version (the ref the consumer's `uses:` line
selects) by fetching and parsing the consumer's workflow at the run's base
ref, materialises the runtime tree from the factory repo at that ref into the
runner's temp dir, reuses or re-cuts the issue's AI branch, validates the
run's configuration, and stashes the runtime tree into the trigger's
artifact for every later stage job.

A broken runner pre-requisite fails the trigger stage before any checkout or
issue work, with a precise diagnosis that names the cause.
"""
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from cwlib import config as configx
from cwlib import envx
from cwlib import ghx
from cwlib import gitx
from cwlib import logx
from cwlib import state
from cwlib import stage

STAGE = "trigger"

REQUIRED_TOOLS = ("git", "python3")

CONSUMER_WORKFLOW = ".github/workflows/code-weaver.yml"


def diagnose_prequisites():
    """The trigger's broken-runner diagnoses, checked before any checkout or
    issue work. Returns a list of violations (empty = the runner is ready)."""
    problems = []
    if not (os.environ.get("GH_TOKEN") or "").strip():
        problems.append("the GH_TOKEN secret is empty — set the repo-scoped "
                        "token (a PAT or the built-in GITHUB_TOKEN) as the "
                        "consumer workflow's GH_TOKEN secret")
        return problems  # nothing else can be probed without a token
    for tool in REQUIRED_TOOLS:
        import shutil
        if not shutil.which(tool):
            problems.append("the runner is missing a required tool: %s" % tool)
    try:
        status, body = ghx.get("/repos/%s" % ghx.repo())
        if status == 200 and (body.get("full_name") or "") != ghx.repo():
            problems.append("the GH_TOKEN token authenticates but cannot read "
                            "the repo")
    except ghx.GhFailure as e:
        msg = str(e)
        if "rejected" in msg:
            problems.append("the GH_TOKEN secret holds an expired token — "
                            "the token is rejected by GitHub")
        elif "cannot read" in msg:
            problems.append("the GH_TOKEN token authenticates but cannot read "
                            "the repo")
        else:
            problems.append(msg)
    return problems


def resolve_called_version():
    """Fetch and parse the consumer's workflow at the run's base ref. The
    consumer's `uses:` line is the only pin a run makes: it selects the
    published version — the factory repo and the ref. Returns
    (factory_repo, factory_ref)."""
    base = os.environ.get("GITHUB_BASE_REF") or os.environ.get("GITHUB_REF") or "HEAD"
    base = base.replace("refs/heads/", "").replace("refs/pull/", "").split("/")[0] or "HEAD"
    # a legacy factory-ref relay wins where the consumer declares one
    legacy = ""
    try:
        legacy = configx.resolve("factory-ref")[0]
    except configx.ConfigurationError:
        pass
    if legacy:
        return ("MelvinKl/code-weaver", legacy, None)
    try:
        text = ghx.get_file(base, CONSUMER_WORKFLOW)
    except ghx.GhFailure as e:
        raise stage.StageFailure(
            "cannot resolve the called version: fetching the consumer workflow "
            "%s at the run's base ref %s failed: %s" % (CONSUMER_WORKFLOW, base, e))
    m = re.search(r"uses:\s*([\w.\-]+)/([\w.\-]+)/\.github/workflows/[\w.\-]+@([\w.\-]+)",
                  text)
    if not m:
        raise stage.StageFailure(
            "cannot resolve the called version: the consumer workflow %s at "
            "%s carries no parsable `uses:` ref pin" % (CONSUMER_WORKFLOW, base))
    return (m.group(1) + "/" + m.group(2), m.group(3), text)


def consumer_declares_ext_env(consumer_text=None):
    """Parse the consumer's workflow for its secrets block: the recorded
    state carries the provider-declaration flag — presence only, true where
    the block declares the provider; no value of the provider appears in the
    recorded state (the workflow's text carries the secret's expression,
    never its content). The block is located indent-wise: the `secrets:` key
    and the dedented line that ends the block."""
    if consumer_text is None:
        try:
            base = (os.environ.get("GITHUB_BASE_REF")
                    or os.environ.get("GITHUB_REF_NAME") or "HEAD")
            base = base.replace("refs/heads/", "") or "HEAD"
            consumer_text = ghx.get_file(base, CONSUMER_WORKFLOW)
        except ghx.GhFailure:
            return bool(envx.provider_secret())
    declaring = False
    for line in consumer_text.splitlines():
        stripped = line.strip()
        indent = len(line) - len(line.lstrip(" "))
        if not declaring:
            if stripped.startswith("secrets:") and not stripped.startswith(
                    "secrets-"):
                declaring = True
            continue
        if stripped and indent <= 2:
            declaring = False  # dedented out of the block
            continue
        if indent >= 4 and ":" in stripped:
            if stripped.split(":", 1)[0].strip() == "CW_EXT_ENV":
                return True
    return False


def materialise_runtime_tree(factory_repo, factory_ref):
    """Fetch the called version's runtime tree from the factory repo at the
    called ref into the runner's temp dir — without the fetch failing
    (issue 104: an actions/checkout of a different repo to a path outside the
    workspace is refused; a direct fetch of the hidden tree is not). Returns
    the materialised dir."""
    dest = os.path.join(os.environ.get("RUNNER_TEMP") or "/tmp", "cw-runtime")
    os.makedirs(dest, exist_ok=True)
    src_root = os.path.join(os.environ.get("RUNNER_TEMP") or "/tmp",
                            "cw-factory-%s" % factory_ref)
    env = dict(os.environ)
    env.pop("GITHUB_WORKSPACE", None)
    import subprocess
    # fetch the hidden directory the stage scripts live under
    cmd = ["git", "clone", "--depth", "1", "--branch", factory_ref,
           "--filter=blob:none", "--sparse",
           "https://github.com/%s" % factory_repo, src_root]
    try:
        subprocess.run(cmd, env=env, cwd=os.path.dirname(src_root),
                       stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                       timeout=600, check=True)
        subprocess.run(["git", "-C", src_root, "sparse-checkout", "set", ".github"],
                       stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=300)
    except (OSError, subprocess.SubprocessError, subprocess.CalledProcessError) as e:
        raise stage.StageFailure(
            "the fetch of the called version's runtime tree failed: factory "
            "repo %s at ref %s could not be fetched into the runner's temp dir "
            "(%s)" % (factory_repo, factory_ref, e))
    src_gh = os.path.join(src_root, ".github")
    if not os.path.isdir(src_gh):
        raise stage.StageFailure(
            "the materialised runtime tree is empty: the factory repo %s at "
            "ref %s holds no .github tree" % (factory_repo, factory_ref))
    _copy_tree(src_gh, dest)
    state.write("FACTORY_REPO", factory_repo)
    state.write("FACTORY_REF", factory_ref)
    state.write("RUNTIME_TREE", dest)
    return dest


def _copy_tree(src, dst):
    import shutil
    for root, dirs, files in os.walk(src):
        rel = os.path.relpath(root, src)
        out = os.path.join(dst, rel) if rel != "." else dst
        os.makedirs(out, exist_ok=True)
        for f in files:
            s = os.path.join(root, f)
            d = os.path.join(out, f)
            shutil.copy2(s, d)


def record_trigger_state(resolved):
    event = os.environ.get("GITHUB_EVENT_NAME", "")
    issue_number = ""
    payload = os.environ.get("GITHUB_EVENT_PATH")
    if payload and os.path.isfile(payload):
        try:
            import json
            with open(payload, "r", encoding="utf-8") as f:
                ev = json.load(f)
            if event == "workflow_dispatch":
                issue_number = str(ev.get("inputs", {}).get("issue-number", ""))
            elif event == "issues" and ev.get("action") == "labeled":
                # the trigger label: a labeled event for a label that is not
                # the trigger label leaves the factory idle
                added = (ev.get("label") or {}).get("name", "")
                if added == resolved["label"]:
                    issue_number = str(ev.get("issue", {}).get("number", ""))
                else:
                    issue_number = ""
            elif event == "labeled":
                # the legacy event name (used by the test harness and any
                # pre-harness caller); same semantics as the issues event
                added = (ev.get("label") or {}).get("name", "")
                if added == resolved["label"]:
                    issue_number = str(ev.get("issue", {}).get("number", ""))
                else:
                    issue_number = ""
            else:
                # any other event fails closed: the factory stays idle
                issue_number = ""
        except (ValueError, OSError):
            issue_number = ""
    if not issue_number:
        try:
            issue_number = configx.resolve("issue-number")[0]
        except configx.ConfigurationError:
            issue_number = ""
    label = resolved["label"]
    bug_label = resolved["bug-label"]
    is_bug = "false"
    title = ""
    body = ""
    if issue_number:
        try:
            issue = ghx.get_issue(issue_number)
            title = issue.get("title", "")
            body = issue.get("body", "") or ""
            is_bug = "true" if ghx.issue_has_label(issue_number, bug_label) else "false"
        except ghx.GhFailure as e:
            raise stage.StageFailure("the trigger cannot read issue %s: %s"
                                     % (issue_number, e))
    state.write("ISSUE_NUMBER", issue_number)
    state.write("ISSUE_TITLE", title)
    state.write("ISSUE_BODY", body)
    state.write("IS_BUG", is_bug)
    # the trigger records whether the consumer declares the extension-env
    # provider — presence only, true where the block declares the provider;
    # no value of the provider appears in the recorded state
    # the trigger records the provider's declaration flag — presence only,
    # no value of the provider appears in the recorded state (the values are
    # recorded by setup-pi, whose job environment the consumer's secrets
    # block delivers them to)
    state.write("EXT_ENV_DECLARED",
                "true" if consumer_declares_ext_env() else "false")
    if not consumer_declares_ext_env():
        state.write("EXT_ENV_KEYS", "")
    # the trigger records a baseline git ref for the later guard-rail checks
    base = os.environ.get("GITHUB_BASE_REF") or "HEAD"
    base = base.replace("refs/heads/", "") or "HEAD"
    state.write("BASE_BRANCH", base)
    state.write("BASELINE_REF", base)
    # the baseline is the git diff of the issue's changed files, captured for
    # the extraction stage's context
    diff_file = os.path.join(state.state_dir(), "baseline.diff")
    try:
        out = gitx.git(["diff", "--name-only", base + "...HEAD"])
    except gitx.GitFailure:
        out = ""
    with open(diff_file, "w", encoding="utf-8") as f:
        f.write(out)
    state.write("BASELINE_DIFF_FILE", diff_file)
    return issue_number


def record_brownfield(resolved):
    """Record whether the run is a brownfield run — the flag the plan and
    implement stages read. The trigger's checkout is the target as it stands
    before the run's first stage: where the oracle dir is absent, the run is
    a first-time run — its extraction derives the full requirement set from
    the project's existing code, the plan scopes its steps to adjusting the
    tests to reference the extracted scenarios, and no plan step implements
    code; where the oracle dir is present, the run works the issue's delta
    against the existing requirements."""
    req_dir = resolved["requirements-dir"].rstrip("/")
    ws = os.environ.get("GITHUB_WORKSPACE") or "."
    brownfield = "false"
    if req_dir and not os.path.isdir(os.path.join(ws, req_dir)):
        brownfield = "true"
    state.write("BROWNFIELD", brownfield)
    logx.log("brownfield: the target's requirements dir %s is %s at trigger "
             "time — the run is %sa brownfield run"
             % (req_dir + "/",
                "absent" if brownfield == "true" else "present",
                "" if brownfield == "true" else "not "))
    return brownfield


def resolve_ai_branch(issue_number, resolved):
    """A re-triggered run reuses the issue's existing AI branch without
    re-cutting or deleting it; a fresh cut from the base branch happens only
    when the issue's AI branch does not exist. Re-entrant runs on the same
    issue do not duplicate work — both runs operate on the same branch."""
    branch = "ai/code-weaver/%s" % issue_number
    base = resolved["target-branch"]
    if ghx.branch_exists(branch):
        state.write("AI_BRANCH", branch)
        state.write("AI_BRANCH_STATE", "reused")
        logx.log("reusing the existing AI branch %s" % branch)
        return branch
    ghx.create_branch(branch, base)
    state.write("AI_BRANCH", branch)
    state.write("AI_BRANCH_STATE", "fresh")
    logx.log("cut a fresh AI branch %s from %s" % (branch, base))
    return branch


def body(resolved):
    # a broken runner pre-requisite fails the trigger before any checkout or
    # issue work, with a precise diagnosis
    problems = diagnose_prequisites()
    if problems:
        for p in problems:
            logx.log("trigger pre-requisite: " + p)
        state.write("STAGE_TRIGGER_STATUS", "failed")
        logx.stage_summary(STAGE, "trigger: failed — " + problems[0])
        raise stage.StageFailure("; ".join(problems))

    issue_number = record_trigger_state(resolved)
    record_brownfield(resolved)
    if not issue_number:
        # no resolvable issue: the factory stays idle (a labeled event for a
        # label that is not the trigger label, or a dispatch with no number)
        stage.finish(STAGE, "skipped", "no issue resolved — the factory stays idle")
        return

    # resolve the called version and materialise the runtime tree
    factory_repo, factory_ref, _consumer_text = resolve_called_version()
    materialise_runtime_tree(factory_repo, factory_ref)

    ai_branch = resolve_ai_branch(issue_number, resolved)

    # validate the run's configuration: a declared timeout that fails ends the
    # run before any stage runs
    violations = configx.validate(resolved)
    if violations:
        for v in violations:
            logx.log("configuration: " + v)
        stage.finish(STAGE, "failed", "the run's configuration is invalid: " + violations[0])
        raise stage.StageFailure("the run's configuration is invalid: "
                                 + "; ".join(violations))

    state.write("TARGET_BRANCH", resolved["target-branch"])
    state.write("RUN_RESULT", "running")
    stage.finish(STAGE, "complete")


def main():
    try:
        stage.run_stage(STAGE, body, required_settings=("llm-model",))
    except stage.StageFailure as e:
        print("trigger stage failed: %s" % e)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
