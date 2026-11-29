"""Tests wiring the test-pipeline.feature scenarios."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from _harness import check, check_eq
from _text import wf


def test_push_to_main_runs_tests():
    """test-pipeline.feature::The pipeline runs the tests on a change to the main branch

    The workflow declares a push trigger filtered to the main branch and its
    job runs the test suite (`make test` or `tests/run_tests.py`)."""
    text = wf("test-pipeline")
    check("push:" in text, "the workflow declares a push trigger")
    check("- main" in text.split("jobs:")[0], "the push trigger filters to the main branch")
    check("make test" in text or "tests/run_tests.py" in text,
          "the job runs the test suite")


def test_pr_against_main_runs_tests():
    """test-pipeline.feature::The pipeline runs the tests on a PR against main

    The workflow declares a pull_request trigger targeting the main branch
    (default types: opened / synchronize / reopened) and its job runs the
    test suite."""
    text = wf("test-pipeline")
    check("pull_request:" in text, "the workflow declares a pull_request trigger")
    on_block = text.split("on:")[1].split("jobs:")[0]
    check("- main" in on_block, "the pull_request trigger targets the main branch")
    check("make test" in text or "tests/run_tests.py" in text,
          "the job runs the test suite")


def test_jobs_run_on_linux_runner_tag():
    """test-pipeline.feature::The pipeline runs on the "Linux" runner tag

    Every runs-on line in the workflow equals Linux."""
    text = wf("test-pipeline")
    runs_on = [line.split("runs-on:", 1)[1].strip()
               for line in text.splitlines() if "runs-on:" in line]
    check(runs_on, "the workflow carries at least one runs-on line")
    for tag in runs_on:
        check_eq(tag, "Linux", "the job runs on the Linux runner tag (got %r)" % tag)
