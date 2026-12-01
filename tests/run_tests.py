#!/usr/bin/env python3
"""The suite's runner: a stdlib-only script in the tree.

It runs on the runner's default python interpreter without a pytest module
and without a venv or ensurepip to install one. It drives `make test`:
every Gherkin scenario under requirements/ is executed by the suite and
reported as pass or fail (a test that wires a scenario is the scenario's
executable form; a scenario no test wires is reported unfulfilled). Where
the parser port is absent, the oracle is skipped-not-failed. No file under
test-results/ is committed to the repo — the results stay in the git-ignored
test-results/ dir.
"""
import importlib
import json
import os
import sys
import time
import traceback

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(HERE, "..", ".github", "scripts"))

# The suite is hermetic: scrub the ambient CW_*/INPUT_* settings carried by
# the host process (the suite may itself run inside a live factory run whose
# job environment sets them), so every test resolves its configuration from
# the fixtures it declares, never from the shell it was launched from.
for _key in [k for k in list(os.environ)
             if k.startswith("CW_") or k.startswith("INPUT_")]:
    os.environ.pop(_key, None)
# the state-dir fallback reads RUNNER_TEMP/TEMP: without a runner's temp dir
# the suite resolves state from an empty directory, never from the host
# run's real state chain.
os.environ.pop("RUNNER_TEMP", None)
os.environ.pop("RUNNER_HOME", None)

import _index  # noqa: E402
from _harness import Skip  # noqa: E402


def load_test_modules():
    mods = []
    for f in sorted(os.listdir(HERE)):
        if f.startswith("test_") and f.endswith(".py"):
            mods.append(importlib.import_module(f[:-3]))
    return mods


def run_all(mods, verbose=True):
    results = []
    for mod in mods:
        for name in sorted(dir(mod)):
            if not name.startswith("test_"):
                continue
            fn = getattr(mod, name)
            if not callable(fn):
                continue
            label = "%s.%s" % (mod.__name__.split(".")[-1], name)
            t0 = time.time()
            try:
                fn()
                results.append({"test": label, "status": "pass",
                                "secs": round(time.time() - t0, 3)})
            except Skip as s:
                results.append({"test": label, "status": "skip",
                                "reason": str(s.reason),
                                "secs": round(time.time() - t0, 3)})
            except Exception as e:
                results.append({"test": label, "status": "fail",
                                "reason": "%s: %s" % (type(e).__name__, e),
                                "trace": traceback.format_exc(),
                                "secs": round(time.time() - t0, 3)})
            if verbose:
                r = results[-1]
                print("%-4s %s" % (r["status"].upper(), label))
                if r["status"] == "fail":
                    print("     %s" % r["reason"])
    return results


def scenario_report(scenarios, wired, results):
    """Every Scenario under requirements/ is executed by the suite and
    reported as pass or fail."""
    by_test = {r["test"]: r for r in results}
    report = []
    for key in sorted(scenarios):
        sc = scenarios[key]
        tests = wired.get(key, [])
        if not tests:
            report.append({"scenario": key, "status": "unwired",
                           "note": "no test wires this scenario"})
            continue
        statuses = [by_test.get(t, {}).get("status", "fail") for t in tests]
        if "fail" in statuses:
            status, note = "fail", "wired test(s) failed: %s" % ",".join(tests)
        elif all(s == "skip" for s in statuses):
            status, note = "skip", "wired test(s) skipped"
        else:
            status, note = "pass", "wired test(s): %s" % ",".join(tests)
        report.append({"scenario": key, "status": status, "note": note,
                       "tags": sc["tags"]})
    return report


def main(argv):
    if "--oracle-counts" in argv:
        files, count, skipped = _index.oracle_counts()
        print("feature files: %d" % files)
        print("scenarios: %d%s" % (count, " (skipped — parser port absent)"
                                   if skipped else ""))
        return 0
    repo = os.path.dirname(HERE)
    results_dir = os.path.join(repo, "test-results")
    os.makedirs(results_dir, exist_ok=True)
    # the results are written to test-results/ — never committed to the repo
    try:
        with open(os.path.join(repo, ".git", "info", "exclude"), "a",
                  encoding="utf-8") as f:
            f.write("\n/test-results/\n")
    except OSError:
        pass

    scenarios, files_count, skipped = _index.discover_scenarios()
    mods = load_test_modules()
    results = run_all(mods)
    wired, correct_only = _index.build_test_index(mods)
    report = scenario_report(scenarios, wired, results) if not skipped else []

    fails = [r for r in results if r["status"] == "fail"]
    unfulfilled = [r for r in report if r["status"] == "fail"]
    passed = [r for r in report if r["status"] == "pass"]
    skips = [r for r in report if r["status"] == "skip"]

    with open(os.path.join(results_dir, "results.json"), "w", encoding="utf-8") as f:
        json.dump({"tests": results, "scenarios": report,
                   "oracle": {"feature_files": files_count,
                              "scenarios": len(scenarios),
                              "parser_port_absent": skipped}}, f, indent=1)
    with open(os.path.join(results_dir, "results.txt"), "w", encoding="utf-8") as f:
        f.write("test suite results\n")
        for r in results:
            line = "%-4s %s" % (r["status"].upper(), r["test"])
            if r["status"] == "fail":
                line += "  — " + r["reason"]
            f.write(line + "\n")
        f.write("\nscenario verdicts (%d scenarios)\n" % len(report))
        for r in report:
            f.write("%-8s %s\n" % (r["status"].upper(), r["scenario"]))

    print()
    print("== suite: %d tests — %d pass, %d fail, %d skip"
          % (len(results), len(results) - len(fails) -
             sum(1 for r in results if r["status"] == "skip"),
             len(fails), sum(1 for r in results if r["status"] == "skip")))
    if skipped:
        print("== oracle: the parser port is absent — the oracle is "
              "skipped-not-failed")
    else:
        print("== oracle: %d feature files, %d scenarios — %d pass, %d fail, "
              "%d skip, %d unwired"
              % (files_count, len(scenarios), len(passed), len(unfulfilled),
                 len(skips),
                 len([r for r in report if r["status"] == "unwired"
                        or "no test wires" in r["note"]
                      and "no test" in r["note"]])))
    for r in unfulfilled:
        print("   UNFULFILLED %s" % r["scenario"])
    return 1 if (fails or unfulfilled) else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
