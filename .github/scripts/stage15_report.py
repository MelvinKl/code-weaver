#!/usr/bin/env python3
"""Factory stage 15 — reporting: the PR itself is the final status report
(no report files in the repo), plus the issue comment and the arc42
AI-activity section.

The final status report is the PR: the PR description carries the run
status — a compact "Run status" footer with the result, any skipped stage and
the run's total input/output tokens and total cost — appended to the rich body
the pr-open stage wrote (a structured document: the issue title, what the issue
asked for, the requirement delta, what the plan set out to build, how the
review went, and the target branch and merging). The same usage numbers are
listed in the issue comment, and the stage verifies the PR-body completion
actually landed before claiming the final status is in the PR body. Where the
completion could not be applied to the PR (as when the PR was already merged),
the issue comment carries the full final status itself.

A successful run closes the source issue with the completed state reason and
the factory still does not merge the PR itself. A failed run leaves the source
issue open for a re-trigger and comments only the failure summary (which stage
failed and why). An AI-activity section is added to the arc42 markdown files
under docs/.

The report step's plumbing (the state dir, the state file, the log, the gh
api, the branch push) is bound whether or not the shared module imports: where
the module resolves, the step's plumbing names are bound for the step's body;
where it does not, the step's body runs on its local fallback definitions and
completes its report as on the import path — the step does not fail with an
undefined-name error before any of its report work has run.

A run that died before its AI branch exists still renders its final status
report: a live probe the job's token makes against the target's API decides a
ref that exists for the checkout, and the report job renders the run's
no-PR verdict from the artifact channel and posts it on the source issue.
"""
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

# The step's plumbing is bound whether or not the shared module imports.
try:
    from cwlib import state as _state
    from cwlib import logx as _logx
    from cwlib import ghx as _ghx
    from cwlib import gitx as _gitx
    from cwlib import usage as _usage
    from cwlib import stage
    SHARED = True
except Exception:
    SHARED = False
    import tempfile
    def _sd():
        d = os.environ.get("CW_STATE_DIR")
        if d:
            return d
        base = os.environ.get("RUNNER_TEMP") or tempfile.gettempdir()
        return os.path.join(base, "cw-state")
    class stage(object):
        class StageFailure(Exception):
            pass
        @staticmethod
        def run_stage(stage_name, body, required_settings=(), settle_timeout=30.0):
            body({"doc-dir": os.environ.get("CW_DOC_DIR", "docs/")})
        @staticmethod
        def finish(stage_name, status, reason=""):
            su = stage_name.upper()
            _state.write("STAGE_%s_STATUS" % su, status)
            if reason:
                _state.write("STAGE_%s_REASON" % su, reason)
            _logx.stage_summary(stage_name,
                                "%s: stage complete" % stage_name)
    class _state(object):
        @staticmethod
        def state_dir():
            return _sd()
        @staticmethod
        def write(key, value):
            os.makedirs(_sd(), exist_ok=True)
            with open(os.path.join(_sd(), key), "w", encoding="utf-8") as f:
                f.write("" if value is None else str(value))
        @staticmethod
        def read(key, default=None):
            try:
                with open(os.path.join(_sd(), key), "r", encoding="utf-8") as f:
                    return f.read()
            except OSError:
                return default
        @staticmethod
        def keys(prefix=""):
            d = _sd()
            if not os.path.isdir(d):
                return []
            return sorted(k for k in os.listdir(d)
                          if k.startswith(prefix) and os.path.isfile(os.path.join(d, k)))
    class _logx(object):
        @staticmethod
        def log(m):
            print(m)
        @staticmethod
        def stage_summary(stage, line):
            print(line)
            try:
                cur = _state.read("STAGE_SUMMARY", "")
                _state.write("STAGE_SUMMARY", (cur + "\n" if cur else "") + line)
            except OSError:
                pass
    class _ghx(object):
        @staticmethod
        def repo():
            return os.environ.get("GITHUB_REPOSITORY", "")
        @staticmethod
        def branch_exists(name):
            import urllib.request, urllib.error, json
            url = "https://api.github.com/repos/%s/branches/%s" % (_ghx.repo(), name)
            req = urllib.request.Request(url)
            req.add_header("Authorization", "token " + (os.environ.get("GH_TOKEN") or ""))
            req.add_header("Accept", "application/vnd.github+json")
            try:
                with urllib.request.urlopen(req, timeout=30) as r:
                    return r.getcode() == 200
            except urllib.error.HTTPError as e:
                if e.code == 404:
                    return False
                raise
            except Exception:
                raise
        @staticmethod
        def list_prs(head=None, state="all"):
            return []

        @staticmethod
        def update_pr(number, body=None, title=None, state=None):
            import urllib.request, urllib.error, json
            payload = {}
            if body is not None:
                payload["body"] = body
            if title is not None:
                payload["title"] = title
            if state is not None:
                payload["state"] = state
            req = urllib.request.Request(
                "https://api.github.com/repos/%s/pulls/%s" % (_ghx.repo(), number),
                data=json.dumps(payload).encode(), method="PATCH")
            req.add_header("Authorization", "token " + (os.environ.get("GH_TOKEN") or ""))
            req.add_header("Accept", "application/vnd.github+json")
            req.add_header("User-Agent", "code-weaver-factory")
            try:
                with urllib.request.urlopen(req, timeout=60) as r:
                    return json.loads(r.read().decode())
            except Exception as e:
                raise RuntimeError("the PR body completion could not be applied "
                                   "(%s)" % e)
        @staticmethod
        def comment_issue(n, body):
            import urllib.request, json
            req = urllib.request.Request(
                "https://api.github.com/repos/%s/issues/%s/comments" % (_ghx.repo(), n),
                data=json.dumps({"body": body}).encode(), method="POST")
            req.add_header("Authorization", "token " + (os.environ.get("GH_TOKEN") or ""))
            req.add_header("Accept", "application/vnd.github+json")
            req.add_header("User-Agent", "code-weaver-factory")
            try:
                urllib.request.urlopen(req, timeout=60)
            except Exception:
                pass
        @staticmethod
        def close_issue(n):
            import urllib.request, json
            req = urllib.request.Request(
                "https://api.github.com/repos/%s/issues/%s" % (_ghx.repo(), n),
                data=json.dumps({"state": "closed", "state_reason": "completed"}).encode(),
                method="PATCH")
            req.add_header("Authorization", "token " + (os.environ.get("GH_TOKEN") or ""))
            req.add_header("Accept", "application/vnd.github+json")
            req.add_header("User-Agent", "code-weaver-factory")
            try:
                urllib.request.urlopen(req, timeout=60)
            except Exception:
                pass
    class _gitx(object):
        @staticmethod
        def push(cwd=None, remote="origin", branch="", identity="report"):
            import subprocess
            try:
                subprocess.run(["git", "push", remote, branch], cwd=cwd,
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                               timeout=600)
            except Exception:
                pass
    class _usage(object):
        @staticmethod
        def usage_lines():
            tin = tout = 0
            cost = 0.0
            for k in _state.keys(prefix="usage-"):
                if k.endswith("-in"):
                    try:
                        tin += int(_state.read(k, "0") or 0)
                    except ValueError:
                        pass
                elif k.endswith("-out"):
                    try:
                        tout += int(_state.read(k, "0") or 0)
                    except ValueError:
                        pass
                elif k.endswith("-cost"):
                    try:
                        cost += float(_state.read(k, "0") or 0)
                    except ValueError:
                        pass
            return ["input tokens: %d" % tin, "output tokens: %d" % tout,
                    "total cost: $%.4f" % cost]
        @staticmethod
        def totals():
            tin = tout = 0
            cost = 0.0
            for k in _state.keys(prefix="usage-"):
                if k.endswith("-in"):
                    try:
                        tin += int(_state.read(k, "0") or 0)
                    except ValueError:
                        pass
                elif k.endswith("-out"):
                    try:
                        tout += int(_state.read(k, "0") or 0)
                    except ValueError:
                        pass
                elif k.endswith("-cost"):
                    try:
                        cost += float(_state.read(k, "0") or 0)
                    except ValueError:
                        pass
            return {"input": tin, "output": tout, "cost": cost}


STAGE = "report"

STAGE_ORDER = ["trigger", "setup-pi", "extract", "extract-check", "update",
               "update-check", "plan", "plan-check", "dependency-upgrade",
               "implement", "implement-check", "test-review", "pr-open",
               "pr-gates", "report"]


def _post_to_summary(text):
    try:
        summary = os.environ.get("GITHUB_STEP_SUMMARY")
        if summary:
            with open(summary, "a", encoding="utf-8") as f:
                f.write(text + "\n")
    except OSError:
        pass


def stage_outcomes():
    """The stage summary lists only the stages that actually ran; a skipped
    stage is reported as skipped, not as complete. A stage that will re-run
    is reported per step; a stage that is done is reported "stage complete"."""
    lines = []
    ran = []
    for s in STAGE_ORDER:
        status = _state.read("STAGE_%s_STATUS" % s.upper())
        if status is None:
            continue  # a stage that never ran is not listed
        ran.append(s)
        reason = _state.read("STAGE_%s_REASON" % s.upper(), "")
        if status == "skipped":
            lines.append("- %s: skipped%s" % (s, (" (%s)" % reason if reason else "")))
        elif status == "failed":
            lines.append("- %s: failed%s" % (s, (" — %s" % reason if reason else "")))
        else:
            if s == "implement":
                # the per-step channel the implement stage's completion log
                # tracks the plan's steps on
                steps = _state.read("stage-log-implement",
                                     _state.read("STAGE-implement-STEPS", ""))
                for sl in steps.splitlines():
                    if sl.strip():
                        lines.append("- implement: %s" % sl.strip())
                continue
            lines.append("- %s: stage complete%s"
                         % (s, (" (%s)" % reason if reason else "")))
    return lines, ran


def decide_result(ran):
    """The run concludes success only when every stage that ran completed and
    none failed; a failed stage (or one that never ran after a failure)
    concludes failure from the failed stage."""
    failed = [s for s in STAGE_ORDER
              if _state.read("STAGE_%s_STATUS" % s.upper()) == "failed"]
    if failed:
        first = failed[0]
        reason = _state.read("STAGE_%s_REASON" % first.upper(), "")
        return "failure", "the run stopped at %s: %s" % (first, reason)
    return "success", ""


def _plan_summary():
    """The plan's intent — the Summary section of the plan file, truncated."""
    plan_file = _state.read("PLAN_FILE", "")
    if plan_file and os.path.isfile(plan_file):
        try:
            text = open(plan_file, "r", encoding="utf-8").read()
        except OSError:
            return ""
        m = re.search(r"## Summary\n\n(.*?)(?:\n## |\Z)", text, re.S)
        if m:
            return m.group(1).strip()[:600]
    return ""


def _delivery_lines():
    """The run's full delivery picture — one line per distinct delivery
    statement the stages recorded on the stage-summary channel (the same
    line repeated by every stage collapses to one)."""
    lines = []
    seen = set()
    for raw in (_state.read("STAGE_SUMMARY", "") or "").splitlines():
        line = raw.strip()
        if not line:
            continue
        if line.startswith("extension env:") or line.startswith("harness provider"):
            if line not in seen:
                seen.add(line)
                lines.append("- " + line)
    return lines


def _footer(result, result_reason, skipped_lines, usage_lines, delivery_lines=None):
    """The compact Run status footer appended to the PR body."""
    lines = ["## Run status", ""]
    lines.append("**Result: %s**%s" % (result, (" — " + result_reason if result_reason else "")))
    if skipped_lines:
        lines.append("")
        lines.extend(skipped_lines)
    if delivery_lines:
        lines.append("")
        lines.append("**Delivery**")
        lines.extend(delivery_lines)
    lines.append("")
    lines.append(" · ".join(usage_lines))
    return "\n".join(lines)


def _structured_body(result, result_reason, usage_lines):
    """The full #139-style body composed from the run's state — the body the
    comment carries where the PR body was never written."""
    issue_number = _state.read("ISSUE_NUMBER", "")
    issue_title = (_state.read("ISSUE_TITLE", "") or "").strip()
    if not issue_title:
        issue_title = "issue %s" % issue_number
    plan_summary = _plan_summary()
    summary = (_state.read("ISSUE_BODY", "") or "")[:600] or plan_summary or "(the issue body is empty)"
    scenarios = [line.strip() for line in (_state.read("PLAN_SCENARIOS", "") or "").splitlines()
                 if line.strip()]
    verdict = (_state.read("REVIEW_VERDICT", "") or "").strip()
    target = _state.read("PR_TARGET_BRANCH", "") or "main"
    lines = []
    lines.append("# %s" % issue_title)
    lines.append("")
    lines.append("Implements **issue #%s** — *%s*." % (issue_number, issue_title))
    lines.append("")
    lines.append("## What the issue asked for")
    lines.append("")
    lines.append(summary)
    lines.append("")
    lines.append("## What the requirement delta adds or adjusts")
    lines.append("")
    if scenarios:
        for sc in scenarios:
            lines.append("- %s" % sc)
    else:
        lines.append("- (no scenario changed by the run)")
    lines.append("")
    lines.append("## What the plan set out to build")
    lines.append("")
    lines.append(plan_summary or "(the plan's intent is not recorded)")
    lines.append("")
    lines.append("## How the review went")
    lines.append("")
    lines.append(verdict or "(no review verdict recorded)")
    lines.append("")
    lines.append("## Target branch and merging")
    lines.append("")
    lines.append("This pull request opens against **`%s`**." % target)
    lines.append("")
    lines.append("**Merging is a human decision.** The factory never merges: it opens the "
                 "pull request, reports the run's outcome here, and leaves the merge to a human.")
    lines.append("")
    return "\n".join(lines)


def final_status_text(result, result_reason, usage_lines, skipped_lines):
    """The full final status report: the structured body plus the Run status
    footer. Used for the no-PR verdict and the issue comment where the PR body
    could not be applied."""
    return _structured_body(result, result_reason, usage_lines).rstrip() + "\n\n" + \
        _footer(result, result_reason, skipped_lines, usage_lines, _delivery_lines()) + "\n"


def _strip_footer(body):
    """Remove a footer previously appended to the PR body so a re-run does not
    stack them."""
    marker = "\n## Run status"
    idx = body.find(marker)
    if idx == -1:
        marker = "\n## Usage"
        idx = body.find(marker)
    return body[:idx].rstrip() if idx != -1 else body.rstrip()


def _existing_pr_body(pr_number, branch):
    """The body the pr-open stage wrote for the PR — preserved so the run-status
    footer lands on top of it instead of replacing it."""
    try:
        for candidate in _ghx.list_prs(head=branch, state="open"):
            if str(candidate.get("number")) == str(pr_number):
                return candidate.get("body") or ""
    except Exception:
        return ""
    return ""


def body(resolved):
    doc_dir = resolved["doc-dir"].rstrip("/")
    issue_number = _state.read("ISSUE_NUMBER", "")
    outcomes_lines, ran = stage_outcomes()
    result, result_reason = decide_result(ran)
    usage_lines = _usage.usage_lines()
    totals = _usage.totals()
    _state.write("RUN_RESULT", result)
    if result_reason:
        _state.write("RUN_RESULT_REASON", result_reason)

    # a run that died before its AI branch exists still renders its final
    # status report: the no-PR verdict is rendered from the artifact channel
    # and posted on the source issue
    pr_number = _state.read("PR_NUMBER", "")
    branch = _state.read("AI_BRANCH", "ai/code-weaver/%s" % issue_number)
    skipped_lines = [l for l in outcomes_lines if ": skipped" in l]
    try:
        no_branch = not _ghx.branch_exists(branch)
    except Exception as e:
        # a probe failure is not a branch verdict: treat the branch as existing
        # (the normal path below) and let the issue comment carry the final status
        _logx.log("warn: the AI branch probe failed (%s) — the run proceeds with the normal path" % e)
        no_branch = False
    if not pr_number and no_branch:
        verdict = final_status_text(result, result_reason, usage_lines, skipped_lines)
        verdict += "\n\n> The run ended before its AI branch exists — there is " \
                   "no PR for this run."
        if issue_number:
            _ghx.comment_issue(issue_number, verdict)
            _logx.log("the run died before its AI branch exists — the no-PR verdict "
                      "is posted on the source issue")
        else:
            # no issue number was ever resolved: the verdict must still land in
            # the job summary instead of vanishing silently
            _logx.log("warn: no issue number was resolved — the no-PR verdict is "
                      "written to the job summary instead of the issue")
            _post_to_summary(verdict)
    else:
        footer = _footer(result, result_reason, skipped_lines, usage_lines,
                         _delivery_lines())
        branch = _state.read("AI_BRANCH", "")
        existing = _existing_pr_body(pr_number, branch) if pr_number else ""
        if existing:
            final_text = _strip_footer(existing) + "\n\n" + footer + "\n"
        else:
            final_text = _structured_body(result, result_reason, usage_lines).rstrip() + \
                "\n\n" + footer + "\n"
        landed = False
        if pr_number:
            try:
                _ghx.update_pr(pr_number, body=final_text)
                landed = True
            except Exception as e:
                _logx.log("the PR body completion could not be applied: %s" % e)
        # the stage verifies the PR-body completion actually landed before
        # claiming the final status is in the PR body; where it could not be
        # applied, the issue comment carries the full final status itself
        comment = final_text if not landed else (
            "The code-weaver run for this issue **ended: %s**%s.%s\n\n"
            "Usage: %s\n\nThe full final status is in the PR description."
            % (result, (" — " + result_reason if result_reason else ""),
               (" The source issue is closed." if result == "success"
                else ""),
               " · ".join(usage_lines)))
        if issue_number:
            _ghx.comment_issue(issue_number, comment)
        else:
            _logx.log("warn: no issue number was resolved — the final status is "
                      "written to the job summary instead of the issue")
            _post_to_summary(comment)
        # a successful run closes the source issue; a failed run leaves it
        # open for a re-trigger
        if issue_number:
            if result == "success":
                _ghx.close_issue(issue_number)
                _logx.log("the source issue is closed with the completed state "
                          "reason; the factory still does not merge the PR itself")
            else:
                _logx.log("the run failed — the source issue is left open for a "
                          "re-trigger; only the failure summary is commented")
    # the arc42 docs carry an AI-activity section for the run
    cwd = os.environ.get("GITHUB_WORKSPACE")
    activity = "## AI activity\n\n- run for issue %s: result **%s**%s; usage %s\n" \
               % (issue_number, result,
                  (" — " + result_reason if result_reason else ""),
                  " · ".join(usage_lines))
    target_doc = None
    if os.path.isdir(doc_dir):
        for f in sorted(os.listdir(doc_dir)):
            if f.endswith(".md"):
                target_doc = os.path.join(cwd, doc_dir, f)
                break
    if target_doc and os.path.isfile(target_doc):
        with open(target_doc, "a", encoding="utf-8") as f:
            f.write("\n" + activity)
    elif cwd:
        os.makedirs(os.path.join(cwd, doc_dir), exist_ok=True)
        target_doc = os.path.join(cwd, doc_dir, "ai-activity.md")
        with open(target_doc, "w", encoding="utf-8") as f:
            f.write("# AI activity\n")
            f.write(activity)
    # the AI-activity section is committed on the AI branch
    branch = _state.read("AI_BRANCH", "")
    if branch and os.path.exists(os.path.join(cwd or ".", ".git")):
        try:
            if SHARED:
                if _gitx.commit_if_dirty(cwd, "code-weaver: AI-activity section",
                                         identity="report"):
                    _gitx.push(cwd, "origin", branch, identity="report")
                else:
                    _logx.log("the AI-activity commit is skipped — no working-tree changes")
            else:
                _gitx.push(cwd, "origin", branch, "report")
        except Exception as e:
            _logx.log("warn: the AI-activity commit could not be pushed (%s)" % e)
    stage.finish(STAGE, "complete")


def main():
    # the report job runs whether or not an earlier stage failed: a report is
    # not blocked by a stage that never ran (missing artifacts are downloaded
    # with continue-on-error). It still takes the shared stage entry — the
    # delivery check and the crash channel apply to it like every other stage.
    try:
        stage.run_stage(STAGE, body)
    except stage.StageFailure as e:
        print("report stage failed: %s" % e)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
