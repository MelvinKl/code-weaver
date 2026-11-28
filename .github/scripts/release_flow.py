#!/usr/bin/env python3
"""Automatic release on main branch changes.

A change that lands on the main branch publishes the next version as a
GitHub release, and that next version is the next single increasing number
(the release flow carries no semver scheme): targets never wait on a manual
tag to pick up a factory change. The release flow:
- checks the push's changed files before publishing: a push whose only
  changed file is the consumer workflow .github/workflows/code-weaver.yml
  changed nothing a published version carries — no new version tag is
  created, no new GitHub release is published, no version number is spent
  on a version whose content did not change; a later push whose change set
  reaches the published version publishes the next release;
- gates publication on the committed version: a structurally broken factory
  workflow file fails the run at the structure gate with the exact cause,
  before the tag, and a target pin never lands on a file whose steps the
  runner mis-reads;
- takes the next increasing number: the version numbers of published
  releases never repeat and never decrease; a re-run of the release at an
  unchanged HEAD publishes nothing — one tag per commit, so a number is
  never spent on a duplicate;
- writes the release notes' changelog as a table with one row per commit in
  the branch since the range base — the predecessor release, or the first
  commit where the release has no predecessor — each row carrying the
  commit's title, its author, its hash and its datetime; the table is never
  empty for a release that publishes changes;
- pushes the new tag to the public mirror the dogfood's consumer workflow
  pins — before the private tag or the GitHub release publishes — and fails
  loudly if the push fails: the consumer pins the mirror line, so a mirror
  push that fails would otherwise publish a release whose public line is
  missing the tag, and every consumer's run would then fail with a workflow
  file issue (the zero-jobs failure).
"""
import json
import os
import re
import shlex
import subprocess
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from cwlib import ghx
from cwlib import logx

CONSUMER_WORKFLOW = ".github/workflows/code-weaver.yml"
CONSUMER_NAME = os.path.basename(CONSUMER_WORKFLOW)


def git(args):
    # call sites pass a command line as one string (e.g. "diff --name-only
    # <before> <after>"); shlex-split it so the real runner executes each
    # argument as a separate argv entry, never the string as a single arg
    if isinstance(args, str):
        args = shlex.split(args)
    return subprocess.run(["git"] + list(args), stdout=subprocess.PIPE,
                          stderr=subprocess.STDOUT, check=True
                          ).stdout.decode("utf-8", "replace")


def _mirror_carry_tag(mirror, nxt, sha):
    """Create the new tag on the public mirror, idempotently.

    The dogfood consumer workflow pins the public release line: the mirror
    must carry the tag the consumer pins. If the mirror already carries the
    tag at this commit — the tag exists and points at the right commit —
    nothing is done. If the mirror carries the tag at a DIFFERENT commit the
    two lines are divergent and the flow fails loudly with the cause named.
    Otherwise the mirror carries the commit if it is missing: the ref
    creation is retried after pushing the branch whose HEAD is the tag's
    commit (a fast-forward — the release commit is the tip of main)."""
    tag_ref = {"ref": "refs/tags/%d" % nxt, "sha": sha}
    try:
        _status, body = ghx.api("GET", "/repos/%s/git/refs/tags/%d" % (mirror, nxt))
        existing = (body or {}).get("object", {}).get("sha")
    except ghx.GhFailure:
        existing = None
    if existing is not None and existing != sha:
        raise SystemExit(
            "the public mirror %s already carries tag %d at %s — a different "
            "commit than this release (%s). The two lines are divergent and "
            "the mirror's tag the dogfood's consumer workflow pins carries a "
            "different commit; resolving that needs a manual decision on the "
            "mirror (re-tag it at the private commit or bump the consumer's "
            "pin) — refusing to publish a release whose public pin is "
            "stale" % (mirror, nxt, existing, sha))
    if existing == sha:
        logx.log("the public mirror %s already carries tag %d at this commit"
                 % (mirror, nxt))
        return
    try:
        ghx.api("POST", "/repos/%s/git/refs" % mirror, body=tag_ref)
        logx.log("the new tag %d was pushed to the public mirror %s" % (nxt, mirror))
        return
    except ghx.GhFailure as e:
        # fall through: the commit may not be in the mirror (the tag ref
        # creation answers "Object does not exist")
        logx.log("the tag ref was not created (%s) — syncing the mirror's "
                 "branch with the commit" % e)
    _push_mirror_branch(mirror, nxt)
    try:
        ghx.api("POST", "/repos/%s/git/refs" % mirror, body=tag_ref)
        logx.log("the new tag %d was pushed to the public mirror %s" % (nxt, mirror))
    except ghx.GhFailure as e:
        raise SystemExit("the new tag %d could not be pushed to the public "
                         "mirror %s (%s) — the dogfood's consumer workflow "
                         "pins the public release line, and a release "
                         "without the mirror tag breaks every consumer's "
                         "run" % (nxt, mirror, e))


def _push_mirror_branch(mirror, nxt):
    """Push the branch whose HEAD is the new tag's commit to the public
    mirror: a tag ref cannot be created for a commit the mirror never
    received (the API answers "Object does not exist"). The mirror carries
    the factory's commits, not only the tags the dogfood pins. Fails loudly
    so a release's public line can never silently miss the tag."""
    token = os.environ.get("GH_TOKEN") or os.environ.get("GITHUB_TOKEN") or ""
    url = "https://x-access-token:%s@github.com/%s.git" % (token, mirror)
    try:
        subprocess.run(["git", "push", url, "HEAD:main"],
                       stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                       timeout=600, check=True)
    except (OSError, subprocess.SubprocessError,
            subprocess.CalledProcessError) as e:
        output = getattr(e, "output", b"") or b""
        if isinstance(output, bytes):
            output = output.decode("utf-8", "replace")
        raise SystemExit("the new tag %d could not be pushed to the "
                         "public mirror %s (the branch commit could "
                         "not be pushed to the mirror): %s — the "
                         "dogfood's consumer workflow pins the public "
                         "release line, so a release without the mirror "
                         "tag breaks every consumer's run" % (nxt, mirror, (output or str(e)).strip()[-400:]))


def numeric_tags():
    """The published versions: single increasing numbers."""
    out = git("tag -l")
    tags = []
    for line in out.splitlines():
        line = line.strip()
        if line.isdigit():
            tags.append(int(line))
    return sorted(set(tags))


def changed_files(before, after):
    if not before or before == after:
        return []
    try:
        out = git("diff --name-only %s %s" % (before, after))
    except subprocess.CalledProcessError:
        # a first push has no before: the whole tree is new
        first = git("rev-list --max-parents=0 HEAD").split()[0]
        out = git("diff --name-only %s %s" % (first, after))
    return [l.strip() for l in out.splitlines() if l.strip()]


def changelog_table(base_ref, head_ref):
    """One row per commit in the branch since the range base — the
    predecessor release, or the first commit where the release has no
    predecessor — each row carrying the commit's title, its author, its hash
    and its datetime."""
    first_commit = git("rev-list --max-parents=0 HEAD").split()[0]
    base = base_ref or first_commit
    out = git("log --format=%%s||%%an||%%h||%%ad --date=iso %s..%s" % (base, head_ref))
    lines = ["| Commit | Author | Hash | Date |", "| --- | --- | --- | --- |"]
    for line in out.splitlines():
        if not line.strip():
            continue
        parts = [p.strip() for p in line.split("||")]
        while len(parts) < 4:
            parts.append("")
        title, author, sha, date = parts[0], parts[1], parts[2], parts[3]
        lines.append("| %s | %s | %s | %s |" % (title, author, sha, date))
    return "\n".join(lines)


def run():
    repo = os.environ.get("GITHUB_REPOSITORY", "")
    event_path = os.environ.get("GITHUB_EVENT_PATH", "")
    before = after = ""
    if event_path and os.path.isfile(event_path):
        try:
            with open(event_path, "r", encoding="utf-8") as f:
                ev = json.load(f)
            before = ev.get("before", "")
            after = ev.get("after", "")
        except (ValueError, OSError):
            before = after = ""
    after = after or git("rev-parse HEAD").strip()
    head = after

    # the release flow checks the push's changed files before publishing
    changed = changed_files(before, after) if before else []
    if changed and set(changed) <= {CONSUMER_WORKFLOW}:
        logx.log("the push's only changed file is the consumer workflow %s — it "
                 "changed nothing a published version carries; no release is "
                 "published and no version number is spent" % CONSUMER_WORKFLOW)
        return 0

    # the release flow gates publication on the committed version
    import importlib.util
    gate_path = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                             "release_gate.py")
    spec = importlib.util.spec_from_file_location("release_gate", gate_path)
    rg = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(rg)
    defects = rg.gate(os.path.join(".github", "workflows", "factory.yml"))
    if defects:
        for d in defects:
            logx.log("the structure gate found: %s" % d)
        raise SystemExit(
            "the release machinery gates publication on the committed version: "
            "the run fails at the structure gate with the exact cause, before "
            "the tag — no new version tag is created and no new GitHub release "
            "is published")

    # one tag per commit: a re-run of the release at an unchanged HEAD
    # publishes nothing, so a number is never spent on a duplicate
    existing = git("tag --points-at HEAD").split()
    if any(t.isdigit() for t in existing):
        logx.log("this commit already carries a version tag — a re-run at an "
                 "unchanged HEAD publishes nothing (one tag per commit)")
        return 0

    tags = numeric_tags()
    nxt = (tags[-1] + 1) if tags else 1
    pred = tags[-1] if tags else None

    notes = "## Changed since %s\n\n%s\n" % (
        ("release %d" % pred) if pred else "the first commit",
        changelog_table(("refs/tags/%d" % pred) if pred else None, head))

    # the new version is tagged with the number after the highest published
    # version: the version numbers never repeat and never decrease
    git("tag %d" % nxt)
    sha = git("rev-parse HEAD").strip()

    # The dogfood consumer workflow pins the public release line (the
    # MelvinKl line): the release flow pushes the new tag to the public
    # mirror before the private tag or the GitHub release publishes, and
    # fails loudly if the push fails. A silent best-effort drop would
    # publish a release whose public line is missing the tag — the
    # consumer pins a version that does not exist, and every consumer's run
    # fails with a workflow file issue (the zero-jobs failure). Pushing
    # the mirror first also keeps recovery possible: a failed mint leaves
    # no private tag or release behind, so a re-run at the same HEAD
    # re-attempts the mint.
    mirror = os.environ.get("CW_RELEASE_MIRROR_REPO", "")
    if mirror:
        _mirror_carry_tag(mirror, nxt, sha)

    try:
        ghx.api("POST", "/repos/%s/git/refs" % repo,
                body={"ref": "refs/tags/%d" % nxt, "sha": sha})
    except ghx.GhFailure as e:
        logx.log("warn: the tag could not be pushed to the remote (%s)" % e)
    try:
        ghx.api("POST", "/repos/%s/releases" % repo,
                body={"tag_name": str(nxt),
                      "name": "release %d" % nxt,
                      "body": notes,
                      "target_commitish": os.environ.get("GITHUB_REF_NAME", "main")})
    except ghx.GhFailure as e:
        raise SystemExit("the GitHub release could not be published: %s" % e)
    logx.log("published release %d (the next single increasing number after "
             "%s)" % (nxt, pred if pred is not None else "no predecessor"))
    return 0


if __name__ == "__main__":
    sys.exit(run())
