# 1 Introduction and objectives

code-weaver is a reusable GitHub Actions factory. It turns a labelled issue
into a reviewable pull request: it derives the delta requirements, plans the
work, implements it on an AI branch, tests it against the Gherkin
requirements, opens a PR, and reports what it did and what it cost. Merging
stays a human decision.

## The requirements oracle

The factory's own requirements — the Gherkin scenarios it holds itself to —
live in `requirements/`: **18 feature files** holding **222 scenarios**,
structured by topic (each feature file owns a topic, so a search for a topic
targets that topic's files, not every Gherkin file). Every scenario is wired
into the test suite under `tests/` and runs as an executable acceptance test
via `make test`. The README states these same counts.

## AI activity

- run for issue 175: result **success**; usage input tokens: 0 · output tokens: 0 · total cost: $0.0000

## AI activity

- run for issue 198: result **failure** — the run stopped at implement: stage implement crashed: GitFailure: git commit --author Melvin Klein <70433111+MelvinKl@users.noreply.github.com> -m code-weaver: issue 198 — Scenario: "The pipeline runs the tests on a change to the ma exited 1; usage input tokens: 6626 · output tokens: 3660 · total cost: $0.9003

## AI activity

- run for issue 198: result **failure** — the run stopped at plan: ; usage input tokens: 1716 · output tokens: 1293 · total cost: $0.3247

## AI activity

- run for issue 198: result **success**; usage input tokens: 6228 · output tokens: 2406 · total cost: $0.5954

## AI activity

- run for issue 198: result **success**; usage input tokens: 8050 · output tokens: 3013 · total cost: $0.7430

## AI activity

- run for issue 203: result **failure** — the run stopped at implement: the implement loop reached its cap of 25 iterations and the plan still has open steps; usage input tokens: 22770 · output tokens: 22909 · total cost: $5.5817

## AI activity

- run for issue 203: result **failure** — the run stopped at implement: model kept returning empty output — the branch carries no diff against the run's baseline and the implementation plan is not empty and has steps; usage input tokens: 56982 · output tokens: 15635 · total cost: $4.3953

## AI activity

- run for issue 203: result **success**; usage input tokens: 10741 · output tokens: 4621 · total cost: $1.1341

## AI activity

- run for issue 206: result **success**; usage input tokens: 34078 · output tokens: 8784 · total cost: $2.3659

## AI activity

- run for issue 212: result **success**; usage input tokens: 13628 · output tokens: 6860 · total cost: $1.6786

## AI activity

- run for issue 213: result **success**; usage input tokens: 8177 · output tokens: 6668 · total cost: $1.6319

## AI activity

- run for issue 217: result **success**; usage input tokens: 13630 · output tokens: 5939 · total cost: $1.4546

## AI activity

- run for issue 218: result **success**; usage input tokens: 29991 · output tokens: 5236 · total cost: $1.5762

## AI activity

- run for issue 222: result **success**; usage input tokens: 27635 · output tokens: 5578 · total cost: $1.6837

## AI activity

- run for issue 225: result **failure** — the run stopped at extract: model kept returning empty output — the bounded retry tolerance (2) is exhausted — pi stderr: 500: {"message":"unspecific error: upstream command exited prematurely","type":"server_error","param":null,"code":"internal_error"}; usage input tokens: 165 · output tokens: 29 · total cost: $0.0071

## AI activity

- run for issue 225: result **success**; usage input tokens: 19960 · output tokens: 7796 · total cost: $1.8960
