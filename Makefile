# The target repo's test suite is driven by `make test`. The suite's runner
# is a stdlib-only script in the tree: it runs on an interpreter without
# pytest, without a venv or ensurepip. No file under test-results/ is ever
# committed to the repo (the results are written to the git-ignored
# test-results/ dir, and the run's state lives outside the tree).

PY ?= python3

.PHONY: test gate oracle-counts

test:
	$(PY) tests/run_tests.py

gate:
	$(PY) .github/scripts/release_gate.py .github/workflows/factory.yml

oracle-counts:
	$(PY) tests/run_tests.py --oracle-counts
