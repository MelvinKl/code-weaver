"""GitHub API access for the run: one entry point, redacted diagnostics.

The token is GH_TOKEN — a repo-scoped PAT or the built-in GITHUB_TOKEN,
stored as a GitHub secret, never in the repo. The diagnostics this module
raises are the trigger stage's precise diagnoses:
- the secret is empty;
- the token is rejected by GitHub;
- the token authenticates but cannot read the repo.
"""
import json
import os
import urllib.error
import urllib.parse
import urllib.request


class GhFailure(Exception):
    def __init__(self, message, code=None):
        super(GhFailure, self).__init__(message)
        self.code = code


def api_url():
    return os.environ.get("GITHUB_API_URL", "https://api.github.com")


def repo():
    return os.environ.get("GITHUB_REPOSITORY", "")


def token():
    t = os.environ.get("GH_TOKEN") or os.environ.get("GITHUB_TOKEN") or ""
    return t


def redact(text):
    t = token()
    if t and t in text:
        text = text.replace(t, "<redacted>")
    return text


def api(method, path, query=None, body=None, token_override=None, timeout=30,
        accept="application/vnd.github+json"):
    """One API call. Returns (status, parsed-body-or-text). Raises GhFailure
    with a precise diagnosis; the token is redacted out of everything that
    can leak."""
    tok = token_override if token_override is not None else token()
    url = api_url() + path
    if query:
        url += "?" + urllib.parse.urlencode(query)
    data = None
    if body is not None:
        data = json.dumps(body).encode("utf-8")
    req = urllib.request.Request(url, data=data, method=method)
    req.add_header("Accept", accept)
    req.add_header("User-Agent", "code-weaver-factory")
    if tok:
        req.add_header("Authorization", "token " + tok)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            raw = r.read().decode("utf-8", "replace")
            status = r.getcode()
    except urllib.error.HTTPError as e:
        raw = e.read().decode("utf-8", "replace") if e.fp else ""
        status = e.code
        low = redact(raw).lower()
        if status == 401:
            raise GhFailure(
                "the token is rejected by GitHub (HTTP 401 on %s)" % path, 401)
        if status == 403:
            if "rate limit" in low:
                raise GhFailure("the API rate limit is exhausted", 403)
            raise GhFailure(
                "the token authenticates but cannot read the repo (HTTP 403 on %s)"
                % path, 403)
        if status == 404:
            if path.endswith("/pulls") or "/pulls/" in path:
                raise GhFailure(
                    "the PR state is missing from the run's artefact or the API "
                    "call 404s on %s — the head sha cannot be resolved" % path, 404)
            raise GhFailure(
                "the API call 404s on %s — the token authenticates but cannot "
                "read the repo" % path, 404)
        raise GhFailure("the API call %s %s failed with HTTP %d"
                        % (method, path, status), status)
    except urllib.error.URLError as e:
        raise GhFailure("the API is unreachable (%s): %s" % (api_url(), e.reason))
    except Exception as e:
        raise GhFailure("the API call %s %s failed: %s" % (method, path, e))
    if not raw:
        return status, None
    try:
        return status, json.loads(raw)
    except ValueError:
        return status, redact(raw)


def get(path, **kw):
    return api("GET", path, **kw)


def post(path, body=None, **kw):
    return api("POST", path, body=body, **kw)


def patch(path, body=None, **kw):
    return api("PATCH", path, body=body, **kw)


def get_issue(n):
    status, body = get("/repos/%s/issues/%s" % (repo(), n))
    return body or {}


def issue_has_label(n, label):
    _status, body = get("/repos/%s/issues/%s" % (repo(), n))
    return any(l.get("name") == label for l in (body or {}).get("labels", []))


def list_issue_labels(n):
    _status, body = get("/repos/%s/issues/%s/labels" % (repo(), n))
    return [l.get("name") for l in (body or [])]


def branch_exists(name):
    try:
        status, _body = get("/repos/%s/branches/%s" % (repo(), urllib.parse.quote(name)))
        return status == 200
    except GhFailure as e:
        if e.code == 404:
            return False
        raise


def create_branch(name, base_ref):
    _status, base = get("/repos/%s/git/ref/heads/%s" % (repo(), urllib.parse.quote(base_ref, safe="")))
    sha = base.get("object", {}).get("sha")
    if not sha:
        raise GhFailure("the base ref %s cannot be resolved" % base_ref)
    post("/repos/%s/git/refs" % repo(), body={"ref": "refs/heads/" + name, "sha": sha})
    return sha


def create_pr(title, head, base, body):
    _status, pr = post("/repos/%s/pulls" % repo(),
                       body={"title": title, "head": head, "base": base, "body": body})
    return pr


def list_prs(head=None, state="all"):
    query = {"state": state, "per_page": 100, "page": 1}
    if head:
        query["head"] = head
    items, page = [], 1
    while True:
        _status, batch = get("/repos/%s/pulls" % repo(), query=dict(query, page=page))
        batch = batch or []
        items.extend(batch)
        if len(batch) < 100:
            return items
        page += 1


def update_pr(number, body=None, title=None, state=None):
    payload = {}
    if body is not None:
        payload["body"] = body
    if title is not None:
        payload["title"] = title
    if state is not None:
        payload["state"] = state
    _status, pr = patch("/repos/%s/pulls/%s" % (repo(), number), body=payload)
    return pr


def comment_issue(n, body):
    post("/repos/%s/issues/%s/comments" % (repo(), n), body={"body": body})


def close_issue(n):
    patch("/repos/%s/issues/%s" % (repo(), n), body={"state": "closed", "state_reason": "completed"})


def list_runs(head_sha):
    """Every run triggered on the head — paginated: the target repo may have
    more than one hundred recent workflow runs and the gate still finds every
    run triggered on that head."""
    items, page = [], 1
    while True:
        _status, batch = get("/repos/%s/actions/runs" % repo(),
                             query={"head_sha": head_sha, "per_page": 100, "page": page})
        # the REST API answers with an envelope ({total_count, workflow_runs})
        runs = (batch or {}).get("workflow_runs") if isinstance(batch, dict) else (batch or [])
        items.extend(runs)
        if len(runs) < 100:
            return items
        page += 1


def get_file(ref, path):
    """Fetch a file of the repo at a ref (the consumer workflow at the run's
    base ref, for the resolve-the-called-version step)."""
    _status, body = get("/repos/%s/contents/%s" % (repo(), urllib.parse.quote(path)),
                        query={"ref": ref})
    import base64
    return base64.b64decode((body or {}).get("content", "")).decode("utf-8", "replace")
