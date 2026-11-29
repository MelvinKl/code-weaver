# 1 Introduction and objectives

code-weaver is a reusable GitHub Actions factory. It turns a labelled issue
into a reviewable pull request: it derives the delta requirements, plans the
work, implements it on an AI branch, tests it against the Gherkin
requirements, opens a PR, and reports what it did and what it cost. Merging
stays a human decision.

## The requirements oracle

The factory's own requirements — the Gherkin scenarios it holds itself to —
live in `requirements/`: **17 feature files** holding **203 scenarios**,
structured by topic (each feature file owns a topic, so a search for a topic
targets that topic's files, not every Gherkin file). Every scenario is wired
into the test suite under `tests/` and runs as an executable acceptance test
via `make test`. The README states these same counts.

## AI activity

- run for issue 175: result **success**; usage input tokens: 0 · output tokens: 0 · total cost: $0.0000
