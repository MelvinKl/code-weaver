"""The suite's fakes.

Tests never invoke the real git binary: the factory's python routes every
git call through one mockable function (the single git entry point in
cwlib.gitx), and the suite mocks that one function with an in-test fake. The
suite never reads the runner's git configuration and can never touch a real
repository's state.
"""
import json
import os
import shutil
import subprocess
import tempfile

from _harness import monkeypatch, envpatch


class FakeGit(object):
    """An in-memory stand-in for the repository the stage scripts' git calls
    address: a working tree, a commit log, and named refs. Supports the
    command surface the factory uses: rev-parse, status --porcelain, diff
    (name-only/stat/unified, --diff-filter=U), add -A, commit, push, fetch,
    merge (fast-forward / in-memory merge / conflict entry), checkout <ref>
    -- <path>, config --get, log, tag, ls-remote, ls-files -u, branch."""

    def __init__(self, workspace, initial_files=None, author=("Runner", "runner@target")):
        self.call_envs = []
        self.stale_lock_once = False
        self._stale_lock_done = False
        self.fail_commit_identity = False
        info = os.path.join(workspace, ".git", "info")
        os.makedirs(info, exist_ok=True)
        exc = os.path.join(info, "exclude")
        if not os.path.isfile(exc):
            with open(exc, "w", encoding="utf-8") as f:
                f.write("# fake worktree's local exclude\n")
        self.workspace = workspace
        self.author = author
        self.commits = {}
        self.head = None
        self.current_branch = "main"
        self.branches = {"main": None}
        self.remotes = {}
        self.remote_refs = {}   # "origin/<name>" -> {"sha": ..., "parent": ...}
        self.fetched = []        # [(remote, ref), ...]
        self.conflicted = set()  # paths in the unmerged state after a conflicted merge
        self.config = {}
        self.calls = []
        if initial_files:
            self._commit("baseline", initial_files)

    def _exclude_patterns(self):
        p = os.path.join(self.workspace, ".git", "info", "exclude")
        pats = []
        if os.path.isfile(p):
            for line in open(p, "r", encoding="utf-8"):
                line = line.strip()
                if line.startswith("/") and not line.startswith("#"):
                    pats.append(line[1:])
        return pats

    @staticmethod
    def _excluded(rel, patterns):
        import fnmatch
        for pat in patterns:
            if rel.startswith(pat) or fnmatch.fnmatch(rel, pat):
                return True
        return False

    def _make_commit(self, message, files, author=None, parent=None):
        sha = "sha-%04d" % (len(self.commits) + 1)
        self.commits[sha] = {"message": message, "files": dict(files),
                             "author": author or ("%s <%s>" % self.author),
                             "parent": parent}
        return sha

    def _commit(self, message, files, author=None, parent=None):
        sha = self._make_commit(message, files, author=author, parent=parent)
        self.head = sha
        # the current branch advances with its commits
        self.branches[self.current_branch] = sha
        return sha

    def _resolve(self, ref):
        if ref in self.commits:
            return ref
        if ref in self.remote_refs:
            return self.remote_refs[ref]["sha"]
        if ref in self.branches and self.branches[ref]:
            return self.branches[ref]
        for cand in ("refs/heads/" + ref, "heads/" + ref):
            if cand in self.branches and self.branches[cand]:
                return self.branches[cand]
        return None

    def tree(self, ref):
        sha = self._resolve(ref) or self.head
        if sha is None:
            return {}
        return self.commits[sha]["files"]

    def add_remote_branch(self, name, files, message="target branch update",
                          parent=None):
        """Seed an in-memory remote ref (e.g. the target branch) the fake
        fetch records and the fake merge merges into the current branch.
        `files` is the target branch tip's tree; the commit rides the fake's
        own commit log with `parent` defaulting to the current head (the
        merge base — the two sides fork from the same tip)."""
        parent = parent if parent is not None else self.head
        sha = self._make_commit(message, dict(files), parent=parent)
        self.remote_refs["origin/%s" % name] = {"sha": sha, "parent": parent}
        return sha

    def _merge_base(self, a, b):
        if not a or not b:
            return None
        seen = set()
        cur = a
        while cur and cur not in seen:
            seen.add(cur)
            cur = self.commits[cur].get("parent")
        cur = b
        while cur:
            if cur in seen:
                return cur
            cur = self.commits[cur].get("parent")
        return None

    def _write_tree(self, tree, old=None):
        # write the merged tree back into the workspace (overwriting), and
        # drop workspace files the merged tree does not carry
        old = dict(old) if old is not None else (self.tree(self.head) if self.head else {})
        for path in sorted(set(tree) | set(old)):
            if path in tree:
                p = os.path.join(self.workspace, path)
                if os.path.dirname(p):
                    os.makedirs(os.path.dirname(p), exist_ok=True)
                with open(p, "w", encoding="utf-8") as f:
                    f.write(tree[path])

    def _merge(self, a):
        # `git merge --no-edit origin/<target>`
        ref = [x for x in a[1:] if not x.startswith("-")]
        ref = ref[-1] if ref else ""
        target_sha = self._resolve(ref)
        if target_sha is None:
            raise _FakeGitFailure(a, 1,
                                  "fatal: '%s' does not point to a real commit" % ref)
        if target_sha == self.head:
            return "Already up to date.\n"
        target_tree = self.commits[target_sha]["files"]
        base = self._merge_base(self.head, target_sha)
        base_tree = self.tree(base) if base else {}
        ai_tree = self.tree(self.head)
        ai_changed = {p for p in set(ai_tree) | set(base_tree)
                      if ai_tree.get(p) != base_tree.get(p)}
        tgt_changed = {p for p in set(target_tree) | set(base_tree)
                       if target_tree.get(p) != base_tree.get(p)}
        if base == target_sha:
            # the target is already an ancestor of the AI branch — nothing
            # to take
            return "Already up to date.\n"
        if ai_tree == target_tree:
            # identical trees on both sides — nothing to merge
            return "Already up to date.\n"
        conflicts = set()
        for p in ai_changed & tgt_changed:
            if ai_tree.get(p) != target_tree.get(p):
                conflicts.add(p)
        if conflicts:
            # the conflicting files enter the unmerged state; pi re-resolves
            self.conflicted = set(conflicts)
            for p in sorted(conflicts):
                p_full = os.path.join(self.workspace, p)
                if os.path.dirname(p_full):
                    os.makedirs(os.path.dirname(p_full), exist_ok=True)
                ai_content = ai_tree.get(p, "")
                tgt_content = target_tree.get(p, "")
                with open(p_full, "w", encoding="utf-8") as f:
                    f.write("<<<<<<< HEAD\n%s\n=======\n%s\n>>>>>>> %s\n"
                            % (ai_content, tgt_content, ref))
            raise _FakeGitFailure(
                a, 1,
                "Automatic merge failed; fix conflicts and then commit the result.")
        merged_tree = dict(base_tree)
        for p in ai_changed:
            if ai_tree.get(p) is None:
                merged_tree.pop(p, None)
            else:
                merged_tree[p] = ai_tree.get(p)
        for p in tgt_changed:
            if target_tree.get(p) is None:
                merged_tree.pop(p, None)
            else:
                merged_tree[p] = target_tree.get(p)
        merged_tree = {p: c for p, c in merged_tree.items()
                       if c is not None}
        if base == self.head:
            # fast-forward: the AI branch is an ancestor of the target
            self.head = target_sha
            self.branches[self.current_branch] = target_sha
            self.conflicted = set()
            self._write_tree(merged_tree, old=ai_tree)
            return "Fast-forward\n"
        sha = self._make_commit(
            "Merge branch '%s' into %s" % (ref, self.current_branch),
            files=dict(merged_tree), parent=self.head)
        self.head = sha
        self.branches[self.current_branch] = sha
        self.conflicted = set()
        self._write_tree(merged_tree, old=ai_tree)
        return "Merge branch '%s' into %s\n" % (ref, self.current_branch)

    def run(self, argv):
        # every invocation records its environment too — the pending env set
        # by the single entry point's fake (install_fake_git) rides the call;
        # a direct invocation carries none
        pending = getattr(self, "_pending_env", None)
        self._pending_env = None
        self.calls.append(list(argv))
        self.call_envs.append(pending)
        a = list(argv)
        if a and a[0] == "git":
            a = a[1:]
        if a and a[0] == "rev-parse":
            if a[1:2] == ["HEAD"]:
                if self.head is None:
                    raise _FakeGitFailure(["rev-parse", "HEAD"], 128,
                                          "unknown revision HEAD")
                return self.head + "\n"
            raise _FakeGitFailure(a, 128, "unsupported rev-parse %r" % a[1:])
        if a and a[0] == "status":
            return self._status()
        if a and a[0] == "diff":
            msg = getattr(self, "fail_diff_msg", None)
            if msg is not None:
                raise _FakeGitFailure(["diff"] + a[1:], 128, msg)
            return self._diff(a[1:])
        if a and a[0] == "add":
            # `git add -A` lands the resolved state: the unmerged marker for
            # every path is cleared (the files themselves are already written)
            self.conflicted = set()
            return ""
        if a and a[0] == "commit":
            if self.stale_lock_once and not self._stale_lock_done:
                self._stale_lock_done = True
                lock = os.path.join(self.workspace, ".git", "index.lock")
                os.makedirs(os.path.dirname(lock), exist_ok=True)
                with open(lock, "w", encoding="utf-8") as lf:
                    lf.write("held by a finished child\n")
                raise _FakeGitFailure(
                    a, 128,
                    "fatal: Unable to create '%s': file exists\n"
                    "fatal: There is a lock on the index" % lock)
            lock = os.path.join(self.workspace, ".git", "index.lock")
            if self.stale_lock_once and os.path.exists(lock):
                os.remove(lock)
            msg = getattr(self, "fail_commit_msg", None)
            if msg is not None:
                raise _FakeGitFailure(a, 128, msg)
            if self.fail_commit_identity:
                raise _FakeGitFailure(
                    a, 128,
                    "fatal: unable to auto-detect email address "
                    "(got '(unset)') — tell me who you are")
            excludes = self._exclude_patterns()
            files = {}
            for path in os.listdir(self.workspace):
                if path == ".git":
                    continue
                p = os.path.join(self.workspace, path)
                if os.path.isfile(p):
                    if not self._excluded(path, excludes):
                        files[path] = open(p, "r", encoding="utf-8").read()
                elif os.path.isdir(p):
                    for root, _dirs, fs in os.walk(p):
                        for f in fs:
                            full = os.path.join(root, f)
                            rel = os.path.relpath(full, self.workspace)
                            if self._excluded(rel, excludes):
                                continue
                            files[rel] = open(full, "r", encoding="utf-8").read()
            msg = ""
            if "-m" in a:
                i = a.index("-m")
                if i + 1 < len(a):
                    msg = a[i + 1]
            elif len(a) >= 2 and not a[1].startswith("-"):
                msg = a[1]
            author = None
            if "--author" in a:
                i = a.index("--author")
                if i + 1 < len(a):
                    author = a[i + 1]
            sha = self._commit(msg, files, author)
            for name, target in list(self.branches.items()):
                if target == self.head:
                    self.branches[name] = sha
            if self.head in self.branches.values() and "main" in self.branches:
                pass
            return "[branch %s %s] 1 file changed\n" % ("main", sha)
        if a and a[0] == "push":
            # the remote mirror of the branch the push names
            if len(a) >= 3:
                self.remotes["%s/%s" % (a[1], a[2])] = self._resolve(a[2]) or self.head
            return "pushed\n"
        if a and a[0] == "fetch":
            # `git fetch origin <target-branch>` — record the fetched remote
            # ref; a ref the test did not seed rides a synthetic no-op target
            # branch commit at the current head (nothing to take)
            remote = a[1] if len(a) >= 2 else "origin"
            ref = a[2] if len(a) >= 3 else ""
            self.fetched.append((remote, ref))
            key = "%s/%s" % (remote, ref)
            if key not in self.remote_refs:
                base = self.tree(self.head) if self.head else {}
                sha = self._make_commit("target branch update", dict(base),
                                        parent=self.head)
                self.remote_refs[key] = {"sha": sha, "parent": self.head}
            return ""
        if a and a[0] == "merge":
            return self._merge(a)
        if a and a[0] == "ls-files":
            # `git ls-files -u` — the unmerged paths, one stage line each
            if "-u" in a:
                return "".join("100644 %s\t%s\n" % ("0" * 40, p)
                               for p in sorted(self.conflicted))
            return ""
        if a and a[0] == "checkout":
            # `git checkout <ref> -- <path>`: restore the baseline's content
            if "--" in a:
                i = a.index("--")
                ref, path = a[i - 1], a[i + 1]
                if path in getattr(self, "fail_checkout_paths", set()):
                    raise _FakeGitFailure(a, 255,
                                           "fatal: could not restore %s" % path)
                tree = self.tree(ref)
                if path in tree:
                    p = os.path.join(self.workspace, path)
                    os.makedirs(os.path.dirname(p), exist_ok=True)
                    with open(p, "w", encoding="utf-8") as f:
                        f.write(tree[path])
                else:
                    p = os.path.join(self.workspace, path)
                    if os.path.exists(p):
                        os.unlink(p)
                return ""
            if len(a) >= 3 and a[1:2] == ["-b"]:
                # create and switch: the new branch starts at the current head
                self.branches[a[2]] = self.head
                self.current_branch = a[2]
                return ""
            if len(a) >= 2:
                sha = self._resolve(a[1])
                if sha is None:
                    raise _FakeGitFailure(a, 1, "pathspec '%s' did not match" % a[1])
                self.head = sha
                if len(a) >= 4 and a[2:3] == ["-b"]:
                    self.branches[a[3]] = sha
                    self.current_branch = a[3]
                else:
                    for name, target in self.branches.items():
                        if target == sha:
                            self.current_branch = name
                            break
                return ""
            raise _FakeGitFailure(a, 1, "usage: git checkout <ref>[-b <branch>]")
        if a and a[:2] == ["config", "--get"]:
            return (self.config.get(a[2], "") + "\n") if a[2] in self.config else ""
        if a and a[:2] == ["config", "--global"]:
            # `git config --global safe.directory <dir>` (trust_workspace) —
            # lands in the runner user's own temp home, recorded for the test
            if len(a) >= 4 and a[2] == "safe.directory":
                self.config.setdefault("safe.directory", a[3])
            return ""
        if a and a[0] == "log":
            return "".join("%s %s\n" % (s, c["message"])
                           for s, c in reversed(list(self.commits.items())))
        if a and a[0] == "tag":
            if a[1:2] == ["-l"]:
                return "".join(t + "\n" for t in self.tags)
            if a[1:2] == ["--points-at"]:
                return "".join(t + "\n" for t in self.tags
                               if self.tag_shas.get(t) == (a[2] if len(a) > 2 else self.head))
            self.tags = getattr(self, "tags", {})
            self.tags[a[1]] = self.head
            self.tag_shas = self.tags
            return ""
        if a and a[0] == "ls-remote":
            return ""
        raise _FakeGitFailure(a, 129, "the fake git does not implement %r" % (a,))

    tags = {}

    def _status(self):
        head_tree = self.tree(self.head) if self.head else {}
        lines = []
        work = {}
        patterns = self._exclude_patterns()
        for path in os.listdir(self.workspace):
            p = os.path.join(self.workspace, path)
            if os.path.isfile(p):
                if not self._excluded(path, patterns):
                    work[path] = open(p, "r", encoding="utf-8").read()
            elif os.path.isdir(p) and not path.startswith("."):
                for root, _dirs, fs in os.walk(p):
                    for f in fs:
                        full = os.path.join(root, f)
                        rel = os.path.relpath(full, self.workspace)
                        if self._excluded(rel, patterns):
                            continue
                        work[rel] = open(full, "r", encoding="utf-8").read()
        for path in sorted(set(work) | set(head_tree)):
            if path in work and path not in head_tree:
                lines.append("?? %s" % path)
            elif path in head_tree and path not in work:
                lines.append(" D %s" % path)
            elif path in work and work[path] != head_tree[path]:
                lines.append(" M %s" % path)
        return "\n".join(lines) + ("\n" if lines else "")

    def _diff(self, a):
        # `git diff --name-only --diff-filter=U` — the paths in the unmerged state
        if "--diff-filter=U" in a:
            return "".join(p + "\n" for p in sorted(self.conflicted))
        # a range arg (`base...HEAD`) splits into the two refs, wherever it
        # sits among the flags (`git diff --name-only base...HEAD`)
        for _i, _x in enumerate(a):
            if isinstance(_x, str) and ("..." in _x or ".." in _x):
                sep = "..." if "..." in _x else ".."
                a = a[:_i] + list(_x.split(sep, 1)) + a[_i + 1:]
                break
        if a and a[0] == "--name-only" and len(a) >= 3:
            ta, tb = self.tree(a[1]), self.tree(a[2])
            names = sorted(set(ta) | set(tb)
                           for _ in [0]) if False else sorted(set(ta) | set(tb))
            out = [n for n in names if ta.get(n) != tb.get(n)]
            return "".join(n + "\n" for n in out)
        if a and a[0] == "--stat" and len(a) >= 3:
            ta, tb = self.tree(a[1]), self.tree(a[2])
            out = []
            for n in sorted(set(ta) | set(tb)):
                if ta.get(n) != tb.get(n):
                    out.append(" %s | 1 +" % n)
            return "".join(l + "\n" for l in out)
        if a and a[0] == "-U3" and len(a) >= 3 and "--" in a:
            i = a.index("--")
            ref_a, ref_b = a[1], a[2]
            paths = a[i + 1:]
            ta, tb = self.tree(ref_a), self.tree(ref_b)
            out = []
            for p in paths:
                la = ta.get(p, "").splitlines()
                lb = tb.get(p, "").splitlines()
                if ta.get(p) != tb.get(p):
                    out.append("diff --git a/%s b/%s" % (p, p))
                    out.append("--- a/%s" % p)
                    out.append("+++ b/%s" % p)
                    n = min(len(la), len(lb))
                    for k in range(n):
                        if la[k] != lb[k]:
                            out.append("-%s" % la[k])
                            out.append("+%s" % lb[k])
                    for k in range(n, len(la)):
                        out.append("-%s" % la[k])
                    for k in range(n, len(lb)):
                        out.append("+%s" % lb[k])
            return "\n".join(out) + ("\n" if out else "")
        if a and len(a) >= 2 and a[0] not in ("--name-only", "--stat", "-U3"):
            ta, tb = self.tree(a[0]), self.tree(a[1])
            out = []
            for n in sorted(set(ta) | set(tb)):
                if ta.get(n) != tb.get(n):
                    out.append("%s changed between %s and %s" % (n, a[0], a[1]))
            return "".join(l + "\n" for l in out)
        return ""


class _FakeGitFailure(Exception):
    def __init__(self, args, code, stderr):
        super(_FakeGitFailure, self).__init__(stderr)
        self.args = args
        self.code = code
        self.stderr = stderr


class _FakeSubprocess(object):
    """The subprocess seam for gitx's raw (non-git()) calls — e.g.
    trust_workspace's `git config --global`. Routed to the same fake so no
    test spawns the real git executable."""

    class SubprocessError(Exception):
        pass

    class CalledProcessError(SubprocessError):
        pass

    DEVNULL = None
    PIPE = "pipe"
    STDOUT = "stdout"

    def __init__(self, fake):
        self._fake = fake

    def run(self, argv, *a, **kw):
        try:
            out = self._fake.run(list(argv))
        except _FakeGitFailure as e:
            raise self.SubprocessError(e.stderr)
        class _Completed(object):
            returncode = 0
            stderr = ""
        r = _Completed()
        r.stdout = out if isinstance(out, str) else ""
        return r


def install_fake_git(fake):
    """Mock the single git entry point with the in-test fake — no test
    spawns the real git executable (the raw subprocess seam included)."""
    import cwlib.gitx as gitx

    def fake_run(argv, cwd=None, env=None, input_text=None, timeout=300):
        fake._pending_env = dict(env) if env is not None else None
        try:
            return fake.run(argv)
        except _FakeGitFailure as e:
            raise gitx.GitFailure(e.args, e.code, e.stderr)

    return _MultiCtx([monkeypatch(gitx, "git", fake_run),
                      monkeypatch(gitx, "subprocess", _FakeSubprocess(fake))])


class _MultiCtx(object):
    """A single context that enters/exits several monkeypatches at once."""

    def __init__(self, ctxs):
        self.ctxs = list(ctxs)

    def __enter__(self):
        self.entered = []
        for c in self.ctxs:
            c.__enter__()
            self.entered.append(c)
        return self

    def __exit__(self, exc_type, exc, tb):
        for c in reversed(self.entered):
            c.__exit__(exc_type, exc, tb)
        return False


class FakeGh(object):
    """A canned GitHub API: repos, issues (with labels), branches, PRs, runs,
    file contents, comments, and the consumer workflow at a ref."""

    def __init__(self, repo="acme/target", issues=None, branches=None, pulls=None,
                 runs=None, files=None, reject_token=False,
                 file_404s=(), default_branch="main"):
        self.repo = repo
        self.issues = dict(issues or {})
        self.branches = dict(branches or {})
        # the repo's default branch always exists
        self.branches.setdefault(default_branch, "sha-0")
        self.pulls = list(pulls or [])
        self.runs = list(runs or [])
        self.files = dict(files or {})
        self.reject_token = reject_token
        self.file_404s = set(file_404s)
        self.calls = []
        self.comments = {}
        self.closed = {}
        self.refs = {}
        self.releases = []

    def api(self, method, path, query=None, body=None, token=None,
            timeout=30, accept="application/vnd.github+json"):
        self.calls.append((method, path, dict(query or {}), body))
        from cwlib import ghx
        if self.reject_token:
            raise ghx.GhFailure("the token is rejected by GitHub (HTTP 401 on %s)" % path, 401)
        p = path
        if p == "/user":
            return 200, {"login": "runner"}
        if p == "/repos/%s" % self.repo:
            if body is not None and method in ("POST", "PATCH"):
                return 200, {}
            return 200, {"full_name": self.repo}
        if "/git/refs" in p and method == "POST":
            self.refs[body["ref"]] = body["sha"]
            return 201, {"ref": body["ref"], "object": {"sha": body["sha"]}}
        if p.endswith("/git/refs/tags/" + p.rsplit("/", 1)[-1]) and method == "GET":
            n = p.rsplit("/", 1)[-1]
            if "refs/tags/" + n in self.refs:
                return 200, {"ref": "refs/tags/" + n,
                             "object": {"sha": self.refs["refs/tags/" + n]}}
            raise ghx.GhFailure("404 on %s" % p, 404)
        if "/git/ref/" in p:
            ref = p.rsplit("/", 1)[-1]
            import urllib.parse
            ref = urllib.parse.unquote(ref)
            if ref in self.branches and self.branches[ref] is not None:
                return 200, {"ref": "refs/heads/" + ref,
                             "object": {"sha": self.branches[ref]}}
            if "refs/tags/" + str(p.rsplit("/", 1)[-1].replace("refs/tags/", "")) in self.refs:
                return 200, {"ref": p.rsplit("refs/", 1)[-1],
                             "object": {"sha": self.refs.get(p.rsplit("refs/", 1)[-1], "sha-0")}}
            raise ghx.GhFailure("404 on %s" % p, 404)
        if "/branches/" in p:
            name = p.rsplit("/branches/", 1)[-1]
            import urllib.parse
            name = urllib.parse.unquote(name)
            if self.branches.get(name):
                return 200, {"name": name, "commit": {"sha": self.branches[name]}}
            raise ghx.GhFailure("404 on %s" % p, 404)
        m = None
        import re
        m = re.match(r"^/repos/[^/]+/[^/]+/issues/(\d+)$", p)
        if m:
            n = m.group(1)
            if n in self.issues:
                if method == "PATCH" and body and \
                        body.get("state") == "closed":
                    self.issues[n]["state"] = "closed"
                    self.issues[n]["state_reason"] = \
                        body.get("state_reason", "completed")
                    self.closed[n] = body.get("state_reason", "completed")
                return 200, self.issues[n]
            raise ghx.GhFailure("404 on %s" % p, 404)
        m = re.match(r"^/repos/[^/]+/[^/]+/issues/(\d+)/labels$", p)
        if m:
            n = m.group(1)
            issue = self.issues.get(n, {})
            return 200, [{"name": l} for l in issue.get("labels", [])]
        m = re.match(r"^/repos/[^/]+/[^/]+/issues/(\d+)/comments$", p)
        if m:
            n = m.group(1)
            self.comments.setdefault(n, []).append(body.get("body", ""))
            return 201, {"id": 1}
        m = re.match(r"^/repos/[^/]+/[^/]+/pulls$", p)
        if m:
            if method == "POST":
                number = len(self.pulls) + 1
                pull = {"number": number,
                        "title": body.get("title", ""),
                        "head": {"ref": body.get("head", ""),
                                 "sha": "headsha-%04d" % number},
                        "base": {"ref": body.get("base", "main")},
                        "html_url": "https://github.example/%s/pull/%d" % (self.repo, number),
                        "body": body.get("body", ""),
                        "state": "open"}
                self.pulls.append(pull)
                return 201, pull
            head = (query or {}).get("head")
            want = (query or {}).get("state", "all")
            out = [pr for pr in self.pulls
                   if (not head or pr["head"]["ref"] == head)
                   and (want == "all" or pr.get("state", "open") == want)]
            page = int((query or {}).get("page", 1))
            per = int((query or {}).get("per_page", 100))
            return 200, out[(page - 1) * per: page * per]
        m = re.match(r"^/repos/[^/]+/[^/]+/pulls/(\d+)$", p)
        if m:
            n = int(m.group(1))
            for pr in self.pulls:
                if pr["number"] == n:
                    if method == "PATCH":
                        if body and body.get("body") is not None:
                            pr["body"] = body["body"]
                        if body and body.get("title") is not None:
                            pr["title"] = body["title"]
                        if body and body.get("state") is not None:
                            pr["state"] = body["state"]
                        if body and body.get("state_reason") is not None:
                            pr["state_reason"] = body["state_reason"]
                        return 200, pr
                    return 200, pr
            raise ghx.GhFailure("the PR state is missing from the run's artefact or the API call 404s on %s — the head sha cannot be resolved" % p, 404)
        if re.match(r"^/repos/[^/]+/[^/]+/actions/runs/[^/]+/logs$", p):
            return 200, "step 1 failed: the workflow's red step\n"
        if re.match(r"^/repos/[^/]+/[^/]+/releases$", p) and method == "POST":
            self.releases.append(body)
            return 201, body
        if "/contents/" in p:
            import urllib.parse
            path = urllib.parse.unquote(p.split("/contents/", 1)[-1])
            ref = (query or {}).get("ref", "HEAD")
            # both key forms are accepted: "ref:path" (the test-facing form)
            # and the (ref, path) tuple
            content = self.files.get("%s:%s" % (ref, path),
                                     self.files.get((ref, path)))
            if content is not None:
                import base64
                return 200, {"content": base64.b64encode(content.encode()).decode()}
            if path in self.file_404s:
                raise ghx.GhFailure("404 on %s" % p, 404)
        # the runs list (the gate's polling surface)
        if re.match(r"^/repos/[^/]+/[^/]+/actions/runs$", p):
            head_sha = (query or {}).get("head_sha")
            page = int((query or {}).get("page", 1))
            per = int((query or {}).get("per_page", 100))
            out = [r for r in self.runs if r.get("head_sha") == head_sha] \
                if head_sha else list(self.runs)
            # the REST API answers with the same envelope shape the real call gets
            return 200, {"total_count": len(out),
                         "workflow_runs": out[(page - 1) * per: page * per]}
        raise ghx.GhFailure("the fake gh does not serve %s %s" % (method, p), 404)

    # the raw surface ghx's own helpers route through
    def get(self, path, **kw):
        return self.api("GET", path, **kw)

    def post(self, path, body=None, **kw):
        return self.api("POST", path, body=body, **kw)

    def patch(self, path, body=None, **kw):
        return self.api("PATCH", path, body=body, **kw)

    def repo(self):
        return self.repo

    def get_issue(self, n):
        return self.api("GET", "/repos/%s/issues/%s" % (self.repo, n))[1]

    def issue_has_label(self, n, label):
        issue = self.api("GET", "/repos/%s/issues/%s" % (self.repo, n))[1]
        return any(l.get("name") == label for l in issue.get("labels", []))

    def list_issue_labels(self, n):
        return [l.get("name") for l in
                self.api("GET", "/repos/%s/issues/%s/labels" % (self.repo, n))[1]]

    def branch_exists(self, name):
        from cwlib import ghx
        try:
            status, _b = self.api("GET", "/repos/%s/branches/%s" % (self.repo, name))
            return status == 200
        except ghx.GhFailure as e:
            if e.code == 404:
                return False
            raise

    def create_branch(self, name, base_ref):
        import urllib.parse
        _s, base = self.api("GET", "/repos/%s/git/ref/heads/%s"
                            % (self.repo, urllib.parse.quote(base_ref, safe="")))
        sha = base.get("object", {}).get("sha")
        if not sha:
            from cwlib import ghx
            raise ghx.GhFailure("the base ref %s cannot be resolved" % base_ref)
        self.branches[name] = sha
        self.api("POST", "/repos/%s/git/refs" % self.repo,
                 body={"ref": "refs/heads/" + name, "sha": sha})
        return sha

    def create_pr(self, title, head, base, body):
        return self.api("POST", "/repos/%s/pulls" % self.repo,
                        body={"title": title, "head": head, "base": base, "body": body})[1]

    def list_prs(self, head=None, state="all"):
        query = {"state": state, "per_page": 100, "page": 1}
        if head:
            query["head"] = head
        items, page = [], 1
        while True:
            _s, batch = self.api("GET", "/repos/%s/pulls" % self.repo, query=dict(query, page=page))
            items.extend(batch)
            if len(batch) < 100:
                return items
            page += 1

    def update_pr(self, number, body=None, title=None, state=None):
        payload = {}
        if body is not None:
            payload["body"] = body
        if title is not None:
            payload["title"] = title
        if state is not None:
            payload["state"] = state
        return self.api("PATCH", "/repos/%s/pulls/%s" % (self.repo, number), body=payload)[1]

    def comment_issue(self, n, body):
        self.api("POST", "/repos/%s/issues/%s/comments" % (self.repo, n),
                 body={"body": body})

    def close_issue(self, n):
        self.api("PATCH", "/repos/%s/issues/%s" % (self.repo, n),
                 body={"state": "closed", "state_reason": "completed"})

    def list_runs(self, head_sha):
        items, page = [], 1
        while True:
            _s, batch = self.api("GET", "/repos/%s/actions/runs" % self.repo,
                                 query={"head_sha": head_sha, "per_page": 100, "page": page})
            runs = (batch or {}).get("workflow_runs") if isinstance(batch, dict) else (batch or [])
            items.extend(runs)
            if len(runs) < 100:
                return items
            page += 1

    def get_file(self, ref, path):
        import base64
        _s, b = self.api("GET", "/repos/%s/contents/%s" % (self.repo, path),
                         query={"ref": ref})
        return base64.b64decode(b.get("content", "")).decode("utf-8", "replace")


def install_fake_gh(fake):
    import cwlib.ghx as ghx
    names = ("repo", "api", "get", "post", "patch", "get_issue",
             "issue_has_label", "list_issue_labels", "branch_exists",
             "create_branch", "create_pr", "list_prs", "update_pr",
             "comment_issue", "close_issue", "list_runs", "get_file")
    binds = {name: getattr(fake, name) for name in names}
    binds["repo"] = lambda: fake.repo
    return _MultiCtx([monkeypatch(ghx, name, binds[name]) for name in names])


class FakePi(object):
    """A fake pi executable: it honours the scripted spec in CW_PI_FAKE
    (reply text, exit code, sleep, files to write, usage for the session
    record), captures its own command line (prompt, @-files, flags) into
    CW_PI_CAPTURE, writes a session file with the scripted usage into the
    --session-dir, and exits with the scripted code. The stage scripts' real
    pi invocation machinery (timeout → 124, usage capture, @-file validation)
    runs against it unmodified."""

    SCRIPT = r'''#!/usr/bin/env python3
import json, os, sys
spec = {}
raw = os.environ.get("CW_PI_FAKE", "")
if raw:
    try:
        spec = json.loads(raw)
    except ValueError:
        spec = {}
_callno = os.environ.get("CW_PI_CALL", "1")
def _do_write(w):
    for path, content in w.items():
        p = os.path.join(os.getcwd(), path)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "w", encoding="utf-8") as f:
            f.write(content)
if spec.get("write_before_sleep"):
    # the call lands partial work before it is cut off at the time cap
    _do_write(spec.get("write", {}))
import time
sleep = spec.get("sleep", 0)
if sleep:
    time.sleep(sleep)
args = sys.argv[1:]
session_dir = None
if "--session-dir" in args:
    i = args.index("--session-dir")
    session_dir = args[i + 1]
prompt = None
files = []
if "--" in args:
    head, files = args[:args.index("--")], args[args.index("--") + 1:]
else:
    head, files = args, []
_i = 0
while _i < len(head):
    a = head[_i]
    if a in ("--model", "--session-dir", "--system-prompt",
             "--append-system-prompt"):
        _i += 2
        continue
    if a.startswith("--") or a == "-p" or a == "-nt":
        _i += 1
        continue
    prompt = a
    break
capture = os.environ.get("CW_PI_CAPTURE", "")
if capture:
    os.makedirs(os.path.dirname(capture), exist_ok=True)
    with open(capture, "w", encoding="utf-8") as f:
        json.dump({"args": args, "prompt": prompt, "files": files}, f)
cap_dir = os.environ.get("CW_PI_CAPTURE_DIR", "")
if cap_dir:
    os.makedirs(cap_dir, exist_ok=True)
    with open(os.path.join(cap_dir, "cwpi-captures.jsonl"), "a",
              encoding="utf-8") as f:
        f.write(json.dumps({"call": _callno, "args": args,
                             "prompt": prompt, "files": files}) + "\n")
reply = spec.get("reply", "")
if reply:
    sys.stdout.write(reply + "\n")
if not spec.get("write_before_sleep"):
    _do_write(spec.get("write", {}))
if session_dir:
    os.makedirs(session_dir, exist_ok=True)
    usage = spec.get("usage")
    doc = {"type": "message", "message": {"role": "assistant",
            "content": [{"type": "text", "text": reply}],
            "usage": usage if usage is not None else {
                "input": 10, "output": 5, "cacheRead": 0, "cacheWrite": 0,
                "totalTokens": 15,
                "cost": {"input": 0, "output": 0, "cacheRead": 0,
                        "cacheWrite": 0, "total": 0}}}}
    with open(os.path.join(session_dir, "session.jsonl"), "w", encoding="utf-8") as f:
        f.write(json.dumps(doc) + "\n")
sys.exit(int(spec.get("exit", 0)))
'''

    def __init__(self, tmpdir):
        self.dir = os.path.join(tmpdir, "fakepi")
        os.makedirs(self.dir, exist_ok=True)
        self.bin = os.path.join(self.dir, "pi")
        with open(self.bin, "w", encoding="utf-8") as f:
            f.write(self.SCRIPT)
        os.chmod(self.bin, 0o755)

    def spec(self, runner, **kw):
        runner.write_state("CW_PI_BIN", self.bin)
        import json
        os.environ["CW_PI_FAKE"] = json.dumps(kw)
        return kw


class ScriptedPi(FakePi):
    """A fake pi that honours a sequence of per-call specs: call N honours
    specs[N] (the last spec repeats for every later call). A counter file
    records how many calls the stage made — the loop-budget assertions read
    it. The stage scripts' real pi invocation machinery runs against it
    unmodified."""

    SCRIPT = r"""#!/usr/bin/env python3
import json, os, sys

specfile = os.environ.get("CW_PI_SPECFILE", "")
callfile = os.environ.get("CW_PI_CALLFILE", "")
specs = []
if specfile and os.path.isfile(specfile):
    try:
        with open(specfile, "r", encoding="utf-8") as f:
            specs = json.load(f)
    except ValueError:
        specs = []
i = 0
if callfile and os.path.isfile(callfile):
    try:
        i = int(open(callfile).read().strip() or 0)
    except ValueError:
        i = 0
if callfile:
    os.makedirs(os.path.dirname(callfile), exist_ok=True)
    open(callfile, "w").write(str(i + 1))
spec = specs[i] if i < len(specs) else (specs[-1] if specs else {})

import time
sleep = spec.get("sleep", 0)
if sleep:
    time.sleep(sleep)
args = sys.argv[1:]
session_dir = None
if "--session-dir" in args:
    i2 = args.index("--session-dir")
    session_dir = args[i2 + 1]
prompt = None
files = []
if "--" in args:
    head, files = args[:args.index("--")], args[args.index("--") + 1:]
else:
    head, files = args, []
_i = 0
while _i < len(head):
    a = head[_i]
    if a in ("--model", "--session-dir", "--system-prompt",
             "--append-system-prompt"):
        _i += 2
        continue
    if a.startswith("--") or a == "-p" or a == "-nt":
        _i += 1
        continue
    prompt = a
    break
capture = os.environ.get("CW_PI_CAPTURE", "")
if capture:
    os.makedirs(os.path.dirname(capture), exist_ok=True)
    with open(capture, "w", encoding="utf-8") as f:
        json.dump({"args": args, "prompt": prompt, "files": files,
                   "call": i + 1}, f)
cap_dir = os.environ.get("CW_PI_CAPTURE_DIR", "")
if cap_dir:
    os.makedirs(cap_dir, exist_ok=True)
    with open(os.path.join(cap_dir, "cwpi-captures.jsonl"), "a",
              encoding="utf-8") as f:
        f.write(json.dumps({"call": i + 1, "args": args,
                             "prompt": prompt, "files": files,
                             "output": (spec.get("reply", "") or "")[:20000]})
                + "\n")
reply = spec.get("reply", "")
if reply:
    sys.stdout.write(reply + "\n")
for path, content in spec.get("write", {}).items():
    p = os.path.join(os.getcwd(), path)
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p, "w", encoding="utf-8") as f:
        f.write(content)
if session_dir:
    os.makedirs(session_dir, exist_ok=True)
    usage = spec.get("usage")
    doc = {"type": "message", "message": {"role": "assistant",
            "content": [{"type": "text", "text": reply}],
            "usage": usage if usage is not None else
            {"input": 10, "output": 5, "cacheRead": 0, "cacheWrite": 0,
             "totalTokens": 15,
             "cost": {"input": 0, "output": 0, "cacheRead": 0,
                     "cacheWrite": 0, "total": 0}}}}
    with open(os.path.join(session_dir, "session.jsonl"), "w",
              encoding="utf-8") as f:
        f.write(json.dumps(doc) + "\n")
sys.exit(int(spec.get("exit", 0)))
"""

    def spec(self, runner, specs):
        """Program the call sequence (a list of spec dicts)."""
        import json
        self.callfile = os.path.join(runner.tmp, "cwpi-calls")
        open(self.callfile, "w").write("0")
        specfile = os.path.join(runner.tmp, "cwpi-specs.json")
        with open(specfile, "w", encoding="utf-8") as f:
            json.dump(specs, f)
        runner.write_state("CW_PI_BIN", self.bin)
        os.environ["CW_PI_SPECFILE"] = specfile
        os.environ["CW_PI_CALLFILE"] = self.callfile
        os.environ.pop("CW_PI_FAKE", None)
        return specs

    def calls(self):
        cf = getattr(self, "callfile", None)
        if cf is None:
            return 0
        try:
            return int(open(cf).read().strip() or 0)
        except (OSError, ValueError):
            return 0
