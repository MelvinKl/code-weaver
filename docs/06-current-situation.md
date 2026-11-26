# 6 Current situation

A target project holds its requirements as Gherkin feature files (the
oracle), its architecture as arc42 markdown, and its tests under `tests/`
driven by `make test`. The factory reads all three from the target repo and
writes its work back only to the issue's AI branch, so the target's main
branch and its existing artefacts are never corrupted by a broken stage.
