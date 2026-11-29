"""Tests wiring the test-pipeline.feature scenarios."""
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from _harness import check, check_eq
from _text import wf


def _on_block(text):
    """The trigger block: from the top-level `on:` to the top-level `jobs:`."""
    m = re.search(r"^on:\n(.*?)^jobs:", text, re.M | re.S)
    assert m, "the workflow carries an on: block"
    return m.group(1)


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
    check("- main" in _on_block(text), "the pull_request trigger targets the main branch")
    check("make test" in text or "tests/run_tests.py" in text,
          "the job runs the test suite")


def test_jobs_run_on_the_github_hosted_runner_by_default():
    """test-pipeline.feature::The pipeline runs on the GitHub-hosted runner by default

    The runs-on line reads the TEST_PIPELINE_RUNNER repository variable and
    falls back to the GitHub-hosted default runner tag when the variable does
    not exist or is unset."""
    text = wf("test-pipeline")
    runs_on = [line for line in text.splitlines() if "runs-on:" in line]
    check(runs_on, "the workflow carries at least one runs-on line")
    for line in runs_on:
        check("vars.TEST_PIPELINE_RUNNER" in line,
              "the runs-on line reads the TEST_PIPELINE_RUNNER variable (%r)" % line)
        check("ubuntu-latest" in line,
              "the runs-on line falls back to the GitHub-hosted runner tag (%r)" % line)


def test_the_pipeline_runs_on_a_custom_runner_where_the_variable_is_set():
    """test-pipeline.feature::The pipeline runs on a custom runner where the repository variable is set

    The workflow reads the runner tag from the TEST_PIPELINE_RUNNER
    repository variable; a set variable — not a default — names the jobs'
    runner tag."""
    text = wf("test-pipeline")
    check("TEST_PIPELINE_RUNNER" in text,
          "the workflow names the runner repository variable")
    runs_on = [line for line in text.splitlines() if "runs-on:" in line]
    for line in runs_on:
        check("vars.TEST_PIPELINE_RUNNER" in line,
              "the runner tag comes from the repository variable (%r)" % line)
