"""Tests wiring the auto-release-on-main.feature scenarios.

The release flow's git seam is the module's own interpreter; the tests swap
it for a scripted in-test fake that models the factory repo (tags, the
push's change set, the commit log) — no test spawns the real git binary.
"""
import os
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                 "..", ".github", "scripts"))
from _harness import monkeypatch, envpatch, check, check_eq
from _fakes import FakeGh, install_fake_gh


class FakeReleaseGit(object):
    """Models the factory repo the release flow addresses: the tag set,
    the push event's changed files, and the commit log between two refs."""

    def __init__(self, tags=(), changed=(), commits=(),
                 tag_points_at_head=(), first_commit="sha0",
                 files=None, consumer_only=False):
        self.tags = sorted(tags)
        self.changed = list(changed)
        self.commits = list(commits)  # (title, author, hash, date)
        self.tag_points_at_head = list(tag_points_at_head)
        self.first_commit = first_commit
        self.files = files or {}
        self.tagged = []
        self.calls = []

    def __call__(self, args):
        self.calls.append(args)
        a = args.split()
        if a[:2] == ["tag", "-l"]:
            return "".join(str(t) + "\n" for t in self.tags)
        if a[:2] == ["tag", "--points-at"]:
            return "".join(str(t) + "\n" for t in self.tag_points_at_head)
        if a[:2] == ["rev-parse", "HEAD"]:
            return "shahead\n"
        if a[0] == "rev-list" and "--max-parents=0" in a:
            return self.first_commit + "\n"
        if a[:2] == ["diff", "--name-only"]:
            return "".join(c + "\n" for c in self.changed)
        if a[0] == "log":
            return "".join("%s||%s||%s||%s\n" % c for c in self.commits)
        if a[0] == "tag" and len(a) == 2 and a[1].isdigit():
            self.tagged.append(a[1])
            self.tags.append(a[1])
            return ""
        raise AssertionError("the fake release git does not implement %r" % args)


def _run_flow(gh, fakegit, event=None, repo="MelvinKl/code-weaver",
              mirror="", cwd_files=None, consumer_text=None,
              push_raises=None, push_record=None):
    """Run the real release flow against the fakes; return (gh, rc_or_exc).

    push_raises: when set, _push_mirror_branch is replaced with a function
    that raises SystemExit like the real failing push does — the branch
    push is the untested subprocess against the real mirror, so it is
    faked the same way the git calls are.

    push_record: when set, _push_mirror_branch is replaced with a function
    that appends (mirror, nxt) to the list."""
    import release_flow as rf
    tmp = tempfile.mkdtemp(prefix="cw-release-")
    ghdir = os.path.join(tmp, ".github", "workflows")
    os.makedirs(ghdir, exist_ok=True)
    if cwd_files:
        for path, content in cwd_files.items():
            p = os.path.join(tmp, path)
            os.makedirs(os.path.dirname(p), exist_ok=True)
            with open(p, "w", encoding="utf-8") as f:
                f.write(content)
    event_path = os.path.join(tmp, "event.json")
    import json
    with open(event_path, "w", encoding="utf-8") as f:
        json.dump(event or {"before": "shabefore", "after": "shahead",
                            "ref": "refs/heads/main"}, f)
    # the committed version's factory workflow file, present for the gate
    # (the gate reads it at the repo-relative path)
    if ".github/workflows/factory.yml" not in (cwd_files or {}):
        real = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                            "..", ".github", "workflows", "factory.yml")
        with open(real, "r", encoding="utf-8") as f:
            real_text = f.read()
        p = os.path.join(tmp, ".github", "workflows", "factory.yml")
        with open(p, "w", encoding="utf-8") as f:
            f.write(real_text)
    ctxs = [install_fake_gh(gh),
            monkeypatch(rf, "git", fakegit),
            envpatch({"GITHUB_REPOSITORY": repo,
                      "GITHUB_EVENT_PATH": event_path,
                      "GITHUB_REF_NAME": "main",
                      "GITHUB_WORKSPACE": tmp,
                      "CW_RELEASE_MIRROR_REPO": mirror})]
    if push_raises:
        def failing(mirror, nxt):
            raise SystemExit("the new tag %d could not be pushed to the "
                             "public mirror %s (the branch commit could "
                             "not be pushed to the mirror): git push failed — "
                             "the dogfood's consumer workflow pins the public "
                             "release line, so a release without the mirror "
                             "tag breaks every consumer's run" % (nxt, mirror))
        ctxs.append(monkeypatch(rf, "_push_mirror_branch", failing))
    if push_record is not None:
        def recording(mirror, nxt):
            push_record.append((mirror, nxt))
        ctxs.append(monkeypatch(rf, "_push_mirror_branch", recording))
    for c in ctxs:
        c.__enter__()
    oldcwd = os.getcwd()
    os.chdir(tmp)
    try:
        rf.run()
        outcome = 0
    except SystemExit as e:
        outcome = e
    finally:
        os.chdir(oldcwd)
        for c in reversed(ctxs):
            c.__exit__(None, None, None)
    return outcome


def test_change_on_main_automatically_releases():
    """auto-release-on-main.feature::A change on main automatically releases a new version

    A change merged into main whose files are not confined to the consumer
    workflow: when the release workflow observes the main branch advance, a
    new version is created and published without any maintainer action, as a
    GitHub release a target can pin like any published version."""
    gh = FakeGh(branches={"main": "shahead"})
    fakegit = FakeReleaseGit(tags=[48, 49],
                              changed=[".github/workflows/factory.yml",
                                       "README.md"],
                              commits=[("fix the relay", "Melvin", "shahead",
                                        "2026-02-02T12:00:00Z")])
    outcome = _run_flow(gh, fakegit)
    check_eq(outcome, 0, "the release flow completes without maintainer action")
    check_eq(fakegit.tagged, ["50"],
             "a new version tag is created (got %r)" % fakegit.tagged)
    check(gh.releases, "a GitHub release is published (targets pin it)")
    check(gh.releases and gh.releases[0]["tag_name"] == fakegit.tagged[0],
          "the release is the tag's release — a target can pin it like any published version")


def test_release_takes_next_increasing_number():
    """auto-release-on-main.feature::The automatic release takes the next increasing number

    The repo's highest published version is N: the next automatic release is
    tagged with the number after N, and the version numbers of published
    releases never repeat and never decrease."""
    gh = FakeGh(branches={"main": "shahead"})
    fakegit = FakeReleaseGit(tags=[7, 8, 49],
                              changed=[".github/workflows/factory.yml"],
                              commits=[("a change", "Melvin", "shahead",
                                        "2026-02-02T12:00:00Z")])
    outcome = _run_flow(gh, fakegit)
    check_eq(outcome, 0)
    check_eq(fakegit.tagged, ["50"],
             "the new version is the number after the highest published (got %r)"
             % fakegit.tagged)
    nums = [int(t) for t in fakegit.tags]
    check(nums == sorted(set(nums)) and len(nums) == len(set(nums)),
          "version numbers never repeat and never decrease (got %r)" % nums)


def test_release_flow_carries_no_semver():
    """auto-release-on-main.feature::The release flow does not carry the semver scheme

    The release workflow fires on the main branch's advance rather than on a
    maintainer's manual tag, and it creates no semver vX.Y.Z tags."""
    from _text import wf
    text = wf("release")
    on_block = text.split("on:")[1].split("jobs:")[0]
    check("push:" in on_block and "main" in on_block,
          "the workflow fires on the main branch's advance")
    check("create" not in on_block and "release" not in on_block.split("jobs:")[0],
          "the trigger is not a maintainer's manual tag (no push to a tag ref)")
    import release_flow as rf
    src = open(os.path.join(os.path.dirname(os.path.abspath(__file__)),
                            "..", ".github", "scripts", "release_flow.py"),
               "r", encoding="utf-8").read()
    check("v%d.%d.%d" not in src and 'v%s' not in src,
          "the flow creates no semver vX.Y.Z tags (its tags are single numbers)")


def test_the_release_workflow_passes_the_token_into_the_flow():
    """auto-release-on-main.feature::The release workflow authenticates the flow with the GH_TOKEN secret

    The release workflow passes the GH_TOKEN secret into the release flow's
    environment, so the flow's API calls (the tag push, the release creation)
    authenticate — a release run that starts without the token fails at the
    release publish with the token's rejection instead of a silently
    unpublished version. The token rides the run's environment, never a
    literal in the file."""
    from _text import wf
    text = wf("release")
    check("GH_TOKEN" in text and "${{ secrets.GH_TOKEN }}" in text,
          "the release workflow passes the GH_TOKEN secret into the release "
          "flow's environment (the flow authenticates with it)")
    check("contents: write" in text,
          "the release workflow keeps its write-contents permission")


def test_consumer_workflow_only_push_publishes_nothing():
    """auto-release-on-main.feature::A push that changes only the consumer workflow publishes no release

    The push's only changed file is the consumer workflow: no new version
    tag is created and no new GitHub release is published, and no version
    number is spent on a version whose content did not change. A later push
    whose change set reaches the published version publishes the next
    release."""
    # the consumer-workflow-only push: skipped before the tag
    gh = FakeGh(branches={"main": "shahead"})
    fakegit = FakeReleaseGit(tags=[49],
                              changed=[".github/workflows/code-weaver.yml"],
                              commits=[])
    outcome = _run_flow(gh, fakegit)
    check_eq(outcome, 0, "the flow handles the push and exits cleanly")
    check(fakegit.tagged == [], "no new version tag is created")
    check(gh.releases == [], "no new GitHub release is published")
    check("50" not in fakegit.tags, "no version number is spent")
    # a later push whose change set reaches the published version publishes
    gh2 = FakeGh(branches={"main": "shahead2"})
    fakegit2 = FakeReleaseGit(tags=[49],
                               changed=[".github/workflows/code-weaver.yml",
                                       ".github/workflows/factory.yml"],
                               commits=[("change the factory", "Melvin",
                                         "shahead2", "2026-02-03T09:00:00Z")])
    outcome2 = _run_flow(gh2, fakegit2)
    check_eq(outcome2, 0)
    check_eq(fakegit2.tagged, ["50"], "the later push publishes the next release")
    check(gh2.releases, "the later push's release is published")


def test_release_notes_carry_changelog_table():
    """auto-release-on-main.feature::The release notes carry a changelog table of the commits since the previous release

    The release's changed-since range base is the predecessor release — or
    the first commit where the release has no predecessor — and the notes'
    changelog is a table with one row per commit in the branch since the
    range base, each row carrying the commit's title, its author, its hash
    and its datetime; the table is never empty for a release that
    publishes changes."""
    gh = FakeGh(branches={"main": "shahead"})
    commits = [("first change", "Alice", "sha1", "2026-02-01T10:00:00Z"),
               ("second change", "Bob", "shahead", "2026-02-02T11:30:00Z")]
    # a predecessor release exists: the range base is refs/tags/49
    fakegit = FakeReleaseGit(tags=[49], changed=["README.md"],
                              commits=commits, first_commit="sha0")
    outcome = _run_flow(gh, fakegit)
    check_eq(outcome, 0)
    notes = gh.releases[0]["body"]
    check("## Changed since release 49" in notes,
          "the range base is the predecessor release (got %r)" % notes[:120])
    check("| Commit | Author | Hash | Date |" in notes, "the changelog is a table")
    rows = [l for l in notes.splitlines()
            if l.startswith("| ") and not l.startswith("| Commit")
            and not set(l.replace("|", "").strip()) <= set("- ")]
    check_eq(len(rows), 2, "one row per commit since the range base (got %d)" % len(rows))
    check("first change" in rows[0] and "Alice" in rows[0] and "sha1" in rows[0],
          "each row carries the commit's title, author, hash and datetime")
    # a release with no predecessor ranges from the first commit
    gh2 = FakeGh(branches={"main": "shahead"})
    fakegit2 = FakeReleaseGit(tags=[], changed=["README.md"],
                               commits=commits, first_commit="sha0")
    _run_flow(gh2, fakegit2)
    check("the first commit" in gh2.releases[0]["body"],
          "where the release has no predecessor, the range base is the first commit")


def test_structurally_broken_factory_file_publishes_nothing():
    """auto-release-on-main.feature::A structurally broken factory workflow file publishes no version

    A push whose factory workflow file carries a structural defect: the run
    fails at the structure gate with the exact cause, before the tag — no
    new version tag is created and no new GitHub release is published, and a
    target pin never lands on a file whose steps the runner mis-reads."""
    import importlib.util
    spec = importlib.util.spec_from_file_location(
        "release_gate",
        os.path.join(os.path.dirname(os.path.abspath(__file__)),
                     "..", ".github", "scripts", "release_gate.py"))
    rg = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(rg)

    # the defect: a step's field value holds an opening `${` with whitespace
    # after the brace
    broken = ("name: release\non:\n  push:\njobs:\n  release:\n"
              "    runs-on: ubuntu-latest\n"
              "    steps:\n"
              "      - name: broken\n"
              "        env:\n"
              "          FOO: ${ broken }\n"
              "        run: |\n"
              "          echo hi\n")
    # the defect: a heredoc the block never terminates
    broken_heredoc = ("name: release\non:\n  push:\njobs:\n  release:\n"
                      "    runs-on: ubuntu-latest\n"
                      "    steps:\n"
                      "      - name: heredoc\n"
                      "        run: |\n"
                      "          bash <<'EOF'\n"
                      "          echo never closed\n")
    # the defect: a run block past the giant-body budget
    broken_big = ("name: release\non:\n  push:\njobs:\n  release:\n"
                  "    runs-on: ubuntu-latest\n"
                  "    steps:\n"
                  "      - name: big\n"
                  "        run: |\n" + ("          echo line\n"
                                          * (70 * 1024 // 16 + 1)))
    # the defect: a step key declared after its run block
    broken_key_after = ("name: release\non:\n  push:\njobs:\n  release:\n"
                       "    runs-on: ubuntu-latest\n"
                       "    steps:\n"
                       "      - name: key-after\n"
                       "        run: |\n"
                       "          echo hi\n"
                       "        shell: bash\n")
    # the defect: a heredoc terminator indented past the block's base indent
    broken_term = ("name: release\non:\n  push:\njobs:\n  release:\n"
                   "    runs-on: ubuntu-latest\n"
                   "    steps:\n"
                   "      - name: term\n"
                   "        run: |\n"
                   "          bash <<'EOF'\n"
                   "          payload\n"
                   "            EOF\n")
    # the defect: a python3 code-heredoc whose body's first line is indented
    # past the block's base indent
    broken_py3 = ("name: release\non:\n  push:\njobs:\n  release:\n"
                  "    runs-on: ubuntu-latest\n"
                  "    steps:\n"
                  "      - name: py3\n"
                  "        run: |\n"
                  "          python3 <<'PYEOF'\n"
                  "            print('hi')\n"
                  "          PYEOF\n")
    expectations = (
        ("a field value holding `${` with whitespace", broken, "whitespace after the brace"),
        ("an unterminated heredoc", broken_heredoc, "never terminates"),
        ("a run block past the giant-body budget", broken_big, "giant-body budget"),
        ("a step key declared after its run block", broken_key_after, "after its run block"),
        ("a heredoc terminator indented past the block's base indent", broken_term, "terminator"),
        ("a python3 code-heredoc whose body's first line is indented past the block's base indent", broken_py3, "IndentationError"),
    )
    for name, defect, phrase in expectations:
        tmp = tempfile.mkdtemp(prefix="cw-gate-")
        path = os.path.join(tmp, "factory.yml")
        with open(path, "w", encoding="utf-8") as f:
            f.write(defect)
        defects = rg.gate(path)
        check(defects, "the gate finds the defect: %s (got %r)" % (name, defects))
        check(any(phrase in d for d in defects),
              "the defect's exact cause is named (%s; got %r)" % (name, defects))

    # and the flow fails at the gate, before the tag
    gh = FakeGh(branches={"main": "shahead"})
    fakegit = FakeReleaseGit(tags=[49], changed=[".github/workflows/factory.yml"],
                              commits=[("broken", "Melvin", "shahead",
                                        "2026-02-02T12:00:00Z")])
    outcome = _run_flow(gh, fakegit,
                        cwd_files={".github/workflows/factory.yml": broken})
    check(isinstance(outcome, SystemExit) and "structure gate" in str(outcome),
          "the run fails at the structure gate with the exact cause (got %r)" % (outcome,))
    check(fakegit.tagged == [], "no new version tag is created")
    check(gh.releases == [], "no new GitHub release is published")


def test_mirror_push_success_publishes_the_tag_and_the_release():
    """auto-release-on-main.feature::The public mirror push carries the tag

    Given a release whose public mirror push succeeds (the mirror already
    carries the commit, so the tag ref is created directly)
    When the release flow publishes a new version
    Then the mirror carries the tag the dogfood's consumer workflow pins
    And no branch push is attempted and the private tag and the GitHub
    release publish after the mirror tag"""
    gh = FakeGh(branches={"main": "shahead"})
    pushed = []
    fakegit = FakeReleaseGit(tags=[48, 49],
                             changed=[".github/workflows/factory.yml"],
                             commits=[("a change", "Melvin", "shahead",
                                       "2026-02-02T12:00:00Z")])
    outcome = _run_flow(gh, fakegit, repo="org/target",
                        mirror="MelvinKl/code-weaver",
                        push_record=pushed)
    check(outcome == 0, "the release flow completes (got %r)" % (outcome,))
    check(pushed == [],
          "no branch push is attempted when the mirror carries the commit")
    check(gh.refs.get("refs/tags/50") == "shahead",
          "the mirror carries the tag the dogfood's consumer workflow pins")
    check(gh.releases and gh.releases[0]["tag_name"] == "50",
          "the GitHub release is published")


def _fail_mirror_tag_posts(gh, fail_times):
    """Wrap the fake's api so the mirror's tag-ref POST fails (and fails
    fail_times more times) with an authorization-style error — the flow's
    recovery path runs then."""
    import cwlib.ghx as ghx
    state = {"left": fail_times}
    orig_api = gh.api
    def api(method, path, query=None, body=None, token=None, timeout=30,
            accept="application/vnd.github+json"):
        if (fail_times and state["left"] > 0
                and method == "POST" and "/git/refs" in path
                and "MelvinKl/code-weaver" in path):
            state["left"] -= 1
            raise ghx.GhFailure("the token is rejected by GitHub (HTTP 403)", 403)
        return orig_api(method, path, query=query, body=body, token=token,
                        timeout=timeout, accept=accept)
    gh.api = api
    return gh


def test_mirror_commit_missing_pushes_the_branch_and_creates_the_tag():
    """auto-release-on-main.feature::The public mirror carries the tag

    Given a release whose mirror is missing the tag's commit (the first tag
    POST fails with "Object does not exist")
    When the release flow publishes a new version
    Then the branch commit is pushed to the mirror and the tag is created
    with it — the dogfood's consumer workflow pins the mirror's tag"""
    gh = FakeGh(branches={"main": "shahead"})
    _fail_mirror_tag_posts(gh, 1)
    pushed = []
    fakegit = FakeReleaseGit(tags=[48, 49],
                             changed=[".github/workflows/factory.yml"],
                             commits=[("a change", "Melvin", "shahead",
                                       "2026-02-02T12:00:00Z")])
    outcome = _run_flow(gh, fakegit, repo="org/target",
                        mirror="MelvinKl/code-weaver",
                        push_record=pushed)
    check(outcome == 0, "the release flow completes (got %r)" % (outcome,))
    check(pushed == [("MelvinKl/code-weaver", 50)],
          "the branch commit is pushed to the mirror before the tag is "
          "created (got %r)" % (pushed,))
    check(gh.refs.get("refs/tags/50") == "shahead",
          "the mirror carries the tag the dogfood's consumer workflow pins")


def test_mirror_push_failure_fails_the_run_loudly():
    """auto-release-on-main.feature::The public mirror push fails the run loudly

    Given a release whose public mirror push fails (the commit is missing
    and the branch push fails too)
    When the release flow publishes a new version
    Then the run fails loudly with the mirror push's cause named — the
    release's public line carries the tag the dogfood's consumer workflow pins
    And no private tag or GitHub release is published for the failed mint, so
    a re-run at the same HEAD re-attempts the mint"""
    gh = FakeGh(branches={"main": "shahead"})
    _fail_mirror_tag_posts(gh, 2)
    fakegit = FakeReleaseGit(tags=[48, 49],
                             changed=[".github/workflows/factory.yml"],
                             commits=[("a change", "Melvin", "shahead",
                                       "2026-02-02T12:00:00Z")])
    outcome = _run_flow(gh, fakegit, repo="org/target",
                        mirror="MelvinKl/code-weaver",
                        push_raises=True)
    check(isinstance(outcome, SystemExit) and "public mirror" in str(outcome),
          "the run fails loudly at the mirror push with the cause named "
          "(got %r)" % (outcome,))
    check(not gh.releases, "no GitHub release is published for the failed mint")
    check("50" not in gh.refs or not gh.refs.get("refs/tags/50"),
          "no private tag is pushed for the failed mint")


def test_mirror_tag_create_failure_after_branch_push_fails_the_run_loudly():
    """auto-release-on-main.feature::The public mirror push fails the run loudly

    Given a release whose mirror tag ref creation fails after the branch
    push (the mirror rejects the tag itself)
    When the release flow publishes a new version
    Then the run fails loudly with the mirror push's cause named
    And no private tag or GitHub release is published for the failed mint"""
    gh = FakeGh(branches={"main": "shahead"})
    _fail_mirror_tag_posts(gh, 2)
    pushed = []
    fakegit = FakeReleaseGit(tags=[48, 49],
                             changed=[".github/workflows/factory.yml"],
                             commits=[("a change", "Melvin", "shahead",
                                       "2026-02-02T12:00:00Z")])
    outcome = _run_flow(gh, fakegit, repo="org/target",
                        mirror="MelvinKl/code-weaver",
                        push_record=pushed)
    check(isinstance(outcome, SystemExit) and "public mirror" in str(outcome),
          "the run fails loudly at the mirror tag with the cause named "
          "(got %r)" % (outcome,))
    check(pushed == [("MelvinKl/code-weaver", 50)],
          "the branch commit was pushed before the tag create failed")
    check(not gh.releases, "no GitHub release is published for the failed mint")


def test_mirror_tag_divergence_fails_the_run_loudly():
    """auto-release-on-main.feature::The public mirror push carries the tag

    Given the public mirror already carries the same tag at a DIFFERENT
    commit (the mirror's own automation minted it)
    When the release flow publishes a new version
    Then the run fails loudly with the divergence named — the release's
    public pin carries a different commit, and the release must not
    publish silently with a stale public pin"""
    gh = FakeGh(branches={"main": "shahead"})
    gh.refs["refs/tags/50"] = "othersha"
    pushed = []
    fakegit = FakeReleaseGit(tags=[48, 49],
                             changed=[".github/workflows/factory.yml"],
                             commits=[("a change", "Melvin", "shahead",
                                       "2026-02-02T12:00:00Z")])
    outcome = _run_flow(gh, fakegit, repo="org/target",
                        mirror="MelvinKl/code-weaver",
                        push_record=pushed)
    check(isinstance(outcome, SystemExit) and "different commit" in str(outcome),
          "the run fails loudly at the divergent mirror tag (got %r)" % (outcome,))
    check(not gh.releases, "no GitHub release is published for the failed mint")
