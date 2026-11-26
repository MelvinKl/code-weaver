"""The scenario index: every Gherkin scenario under requirements/, and the
mapping from scenario to the suite tests that wire it.

Every Gherkin scenario under requirements/ is wired into the test suite; a
test that implements a Gherkin scenario carries a reference to the scenario
it arose from, in its docstring as `<feature file>::<scenario name>`. A test
that is only for correctness carries no such reference.
"""
import os
import re

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
REQUIREMENTS_DIR = os.path.join(REPO, "requirements")


def discover_scenarios():
    """Parse the oracle with the official Gherkin parser (the suite's
    parser port). Returns ({scenario_key: {file, name, tags, line}},
    files_count, skipped): scenario_key is `<basename>.feature::<name>`;
    skipped is True where the parser port is absent (the oracle is
    skipped-not-failed)."""
    try:
        from gherkin.parser import Parser
        parser = Parser()
    except ImportError:
        parser = None
    scenarios = {}
    files = sorted(
        f for f in os.listdir(REQUIREMENTS_DIR) if f.endswith(".feature"))
    if parser is None:
        # a fallback walk where the parser port is absent: the coverage
        # check is skipped-not-failed, but the index still needs the names
        for f in files:
            for m in re.finditer(r"^\s*(?:Scenario|Scenario Outline)\s*:\s*(.+)$",
                                  open(os.path.join(REQUIREMENTS_DIR, f),
                                       encoding="utf-8").read(), re.M):
                key = "%s::%s" % (f, m.group(1).strip())
                scenarios[key] = {"file": f, "name": m.group(1).strip(),
                                  "tags": [], "line": 0}
        return scenarios, len(files), True
    for f in files:
        text = open(os.path.join(REQUIREMENTS_DIR, f), encoding="utf-8").read()
        tree = parser.parse(text)
        feat = tree.get("feature") if isinstance(tree, dict) else None
        if feat is None:
            for rule in tree.get("rules", []) or []:
                if isinstance(rule, dict) and "children" in rule:
                    feat = rule
                    break
        if feat is None:
            continue
        tags = [t.get("name", "") for t in feat.get("tags", [])]
        for child in feat.get("children", []):
            sc = child.get("scenario")
            if sc is None:
                continue
            name = sc.get("name", "")
            stags = list(tags) + [t.get("name", "") for t in sc.get("tags", [])]
            scenarios["%s::%s" % (f, name)] = {
                "file": f, "name": name, "tags": stags,
                "line": sc.get("location", {}).get("line", 0)}
    return scenarios, len(files), False


CITATION_RE = re.compile(r"(?:requirements/)?([\w\-]+\.feature)::([^\n`]+)")


def citations_from_docstring(doc):
    if not doc:
        return []
    out = []
    for m in CITATION_RE.finditer(doc):
        name = m.group(2).strip().rstrip(".")
        out.append("%s::%s" % (m.group(1), name))
    return out


def build_test_index(test_modules):
    """Map scenario_key -> [test function names] from the tests' docstring
    citations; also return the tests that are only for correctness (no
    citation)."""
    wired = {}
    correct_only = []
    for mod in test_modules:
        for name in dir(mod):
            if not name.startswith("test_"):
                continue
            fn = getattr(mod, name)
            if not callable(fn):
                continue
            cites = citations_from_docstring(fn.__doc__ or "")
            if not cites:
                correct_only.append("%s.%s" % (mod.__name__.split(".")[-1], name))
            for c in cites:
                wired.setdefault(c, []).append(
                    "%s.%s" % (mod.__name__.split(".")[-1], name))
    return wired, correct_only


def oracle_counts():
    scenarios, files, skipped = discover_scenarios()
    return files, len(scenarios), skipped
