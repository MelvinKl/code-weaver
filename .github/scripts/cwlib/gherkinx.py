"""The Gherkin oracle: access and the official parser port.

The oracle is the target project's requirements, structured by topic: each
feature file owns a topic, and a search for a topic targets that topic's
files, not every Gherkin file. The oracle reaches the extractor as its
directory — pi decides for itself which oracle files the delta touches.

Generated feature files contain only Gherkin the official parser accepts:
every line is a Gherkin keyword line or blank; no markdown, prose or
scratchpad text is present. Where the parser port is absent from the
interpreter, the oracle is skipped-not-failed.
"""
import os
import re

from . import state


def requirements_dir():
    return state.read("REQUIREMENTS_DIR", "requirements/").strip() or "requirements/"


def list_oracle():
    """The oracle's feature files under the configured requirements dir."""
    d = requirements_dir()
    if not os.path.isdir(d):
        return []
    return sorted(
        os.path.join(d, f) for f in os.listdir(d)
        if f.endswith(".feature") and os.path.isfile(os.path.join(d, f))
    )


def parser():
    """The official Gherkin parser port — None where it is absent."""
    try:
        from gherkin.parser import Parser
        return Parser()
    except ImportError:
        return None


def parse_features(files=None):
    """Parse the oracle (or the named files) with the official parser.
    Returns (features, errors, skipped): errors is a list of
    (file, line, message) — the parser's complaint, fed back into the next
    attempt; skipped is True where the parser port is absent (the oracle is
    skipped-not-failed)."""
    if files is None:
        files = list_oracle()
    p = parser()
    if p is None:
        return [], [], True
    features = []
    errors = []
    for f in files:
        try:
            with open(f, "r", encoding="utf-8") as fh:
                text = fh.read()
        except OSError as e:
            errors.append((f, 0, "unreadable: %s" % e))
            continue
        try:
            tree = p.parse(text)
        except Exception as e:
            line = 0
            m = re.search(r"line (\d+)", str(e))
            if m:
                line = int(m.group(1))
            errors.append((f, line, str(e).splitlines()[0] if str(e) else "parse error"))
            continue
        feat = tree.get("feature") if isinstance(tree, dict) else None
        if feat is None and isinstance(tree, dict):
            for child in tree.get("rules", []) or []:
                rf = child.get("feature") or child
                if isinstance(rf, dict) and "children" in rf:
                    feat = rf
                    break
        if feat is not None:
            features.append({"file": f, "feature": feat})
    return features, errors, False


def scenario_names(feature):
    """Every scenario name the feature holds (scenarios and examples'
    parent scenarios alike — the names the suite wires)."""
    names = []
    for child in feature.get("children", []):
        sc = child.get("scenario")
        if sc is not None:
            names.append(sc.get("name", ""))
    return names


def changed_oracle_files(baseline):
    """The requirement files that changed since the baseline, and what those
    files changed — the delta the plan must cover."""
    from . import gitx
    d = requirements_dir()
    changed = []
    deltas = []
    try:
        out = gitx.git(["diff", "--name-only", baseline, "HEAD"])
        for line in out.splitlines():
            line = line.strip()
            if line and line.startswith(d.rstrip("/")):
                changed.append(line)
        for f in changed:
            try:
                deltas.append(gitx.git(["diff", "-U3", baseline, "HEAD", "--", f]))
            except gitx.GitFailure:
                deltas.append("")
    except gitx.GitFailure:
        pass
    # the working tree's uncommitted oracle changes join the set
    try:
        out = gitx.git(["status", "--porcelain"])
        seen = set(changed)
        for line in out.splitlines():
            m = re.match(r"^\s*\w\w?\s+(.+)$", line)
            if not m:
                continue
            f = m.group(1).strip()
            if f.startswith(d.rstrip("/")) and f not in seen:
                seen.add(f)
                changed.append(f)
                deltas.append("(uncommitted working-tree change)")
    except gitx.GitFailure:
        pass
    return changed, deltas
