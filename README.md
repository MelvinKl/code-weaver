> ## ⚠️ Read this first
>
> **Use the code-weaver workflow only in a private repo.**
>
> Everyone who can create or tag issues in the target repo can create a
> workflow run of the factory: adding the trigger label to an issue (or
> dispatching the workflow) starts a run. Such a run drives LLM calls — it
> consumes tokens and creates cost for the repo. Anyone with issue rights
> can start spending your tokens. Install the factory only where issue
> rights are as narrow as you want the spend to be: a private repo.

# code-weaver

A reusable GitHub Actions factory that turns a labelled issue into a
reviewable pull request. You tag an issue with the trigger label; the
factory derives the delta requirements, plans the work, implements it on an
AI branch, tests it against the Gherkin requirements, opens a PR, and
reports what it did and what it cost. Merging stays a human decision.

## The pipeline

| # | Stage | What it does |
|---|-------|--------------|
| 1 | trigger | Resolves the issue and the run's configuration; records the run's state (issue number and body, the bug label, the brownfield flag, the extension-env provider declaration, the called version, the baseline ref and diff) into the cumulative run artifact; reuses or cuts the issue's AI branch; validates the declared timeouts before any stage runs |
| 2 | setup-pi | Installs the latest version of pi for this workflow run and configures it for the run: the run's pi harness — models, additional packages, MCP, the extension's environment — is provided per run via the GitHub secrets the consumer workflow's secrets block carries, all set by env vars. No pre-installed or pre-configured pi is a pre-requisite of the runner environment; the stage verifies the installed pi with a headless smoke check against the selected model |
| 3 | requirement-extraction | Derives the delta requirements from the target project itself (arc42 docs + baseline diff + docs/README); the oracle reaches the extractor as its directory — pi picks the relevant files; writes Gherkin `.feature` files under the requirements dir, validated by the official Gherkin parser; a bug-labelled run skips this stage |
| 4 | requirement-check | The shared guard: only the requirements dir may have changed; a leak is repaired by a pi call (bounded by the loop cap) |
| 5 | update | Updates all requirements to the newest version unless a Gherkin requirement prohibits it (optional — the `auto-update` setting, on by default) |
| 6 | update-check | The shared guard for the update stage |
| 7 | plan | Writes one Jira-ticket-style plan per issue at `plans/<issue>.md`: the planner is told which requirement files changed and what those changes are; the plan covers every changed requirement as an ordered, atomic Steps checklist; it may return without creating the plan file when there is nothing to do |
| 8 | plan-check | The shared guard: only the issue's own plan file may have changed |
| 9 | dependency-upgrade | Upgrades the target project's pinned dependencies to the latest versions through the project's own dependency machinery — the ecosystem's own upgrade command per detected manifest (pip/npm/go/bundle/pipenv/setup.py), pip-kind commands run inside a disposable venv in the workspace rather than a bare pip against the system interpreter — then re-runs the target-declared dependency-install step so the environment is installed against the upgraded pins, before the implementation stage; the project's functionality is verified later by the test-and-review stage's suite run (default on — configurable off) |
| 10 | implement | Works the plan one step at a time — or all steps in a single iteration where the plan's open step count is below the fastmode threshold — committing and pushing after each completed step (fastmode iterations included), even when a later step fails; steps explicitly marked owner-only or not-code are excluded from the loop instead of being handed to pi, and a run whose only remaining open steps are owner-only defers them to the requirements owner — the stage completes with a clear log line rather than failing the run — instead of spinning to the cap; generates tests that cite the Gherkin scenario they arose from, keeps the arc42 docs complete and the README current; never edits requirements; for bug-labelled runs whose extraction stage is skipped, the stage's pi context carries the issue — its number, title and body — as what the implementation must cover, alongside any requirement changes (if any) |
| 11 | implement-check | The shared guard, running inverted-allow: the requirements dir and the plan dir are the denied set, with exactly the current issue's plan file and pycache re-allowed |
| 12 | test-and-review | Runs the target's suite (`make test`) — every Gherkin scenario under the requirements dir is wired into the suite — and pi marks each scenario of the changed feature files fulfilled or unfulfilled; a self-correcting fix loop (bounded by `max-loops`) fixes and re-reviews until zero problems remain |
| 13 | pr-open | Updates the AI branch with the configured target branch before opening the PR — the job checks out full history, the stage fetches the target branch and merges it into the AI branch (never a rebase, never a PR merge) — the merge child runs with the run's resolved commit identity in its environment (the declared git-author-name / git-author-email inputs first, then the extension-env provider's certified identity, then the runner's own git configuration), so a diverged-branch merge lands as a commit rather than failing on an unknown committer; merge conflicts are resolved by pi over the conflicted files (bounded by `max-loops`), the resolved merge lands as a commit and the AI branch is pushed before the PR is opened, and a resolution that cannot land fails the stage loudly rather than opening a PR over an unresolved merge; the PR title is the factory's own title for the run — `🏭 code-weaver: <issue title>` (a deterministic fallback keeps the issue name), and the PR body is a structured document generated by pi from the issue, the plan and the review (with a template fallback): the issue title, what the issue asked for, the requirement delta, what the plan set out to build, how the review went, and the target branch and merging — no stage-outcome dump and no resolved-configuration dump |
| 14 | pr-gates | Waits for every PR-triggered workflow to go green, fixing failures in a bounded loop |
| 15 | report | The PR itself is the final status report: a compact "Run status" footer — the result, any skipped stage and the run's total input/output tokens and cost, plus the deduplicated delivery picture — appended to the rich body the pr-open stage wrote; comments the source issue with the same usage numbers; closes the issue on success, leaves it open on failure; appends an AI-activity section to the arc42 docs |

## Configuration

Every setting has a default and can be overridden per target repo via the
reusable workflow's `with:` inputs. Secrets are never plain inputs: the
token and the run's pi harness providers pass via the reusable workflow's
`secrets` block, and no secret value appears in `with:` inputs or committed
files.

| Input | Default | Meaning |
|-------|---------|---------|
| `issue-number` | — | The issue the run works (from the labeled event, or the dispatch input) |
| `label` | `code-weaver` | The trigger label |
| `bug-label` | `bug` | The label that marks an issue as a bug issue |
| `target-branch` | `main` | The branch the PR is opened against |
| `git-author-name` / `git-author-email` | — | Recorded in the resolved configuration; the declared inputs are the first-class source for the run's commit identity — the identity the run's commits carry — preferred over the extension env provider's certified identity and over the runner's own git configuration. Where a declared input is empty or absent, the resolution falls back to the extension env provider's certified identity, then to the runner's own git configuration |
| `requirements-dir` | `requirements/` | The oracle directory |
| `plan-dir` | `plans/` | The per-issue plan directory |
| `doc-dir` | `docs/` | The arc42 documentation directory |
| `llm-model` | `Qwen3.8` | Which configured model the run's pi calls use |
| `max-loops` | `25` | The iteration cap of every bounded loop; `0` means no cap |
| `pi-timeout` | `21600` | The pi call time cap, in seconds |
| `job-timeout` | `480` | The job-level timeout backstop (minutes) declared on the extract, update, plan, implement and test-and-review jobs — the stage jobs the factory declares under the input |
| `fastmode-threshold` | `5` | A plan with fewer open steps than this threshold is implemented in a single iteration |
| `dependency-upgrade` | `true` | Run the dependency-upgrade stage |
| `auto-update` | `true` | Run the update stage |
| `deps-install-cmd` | — | The target-declared step that installs the project's dependencies |
| `deps-upgrade-break-system-packages` | `false` | Run the pip ecosystem upgrade against the system interpreter with `--break-system-packages` (explicit opt-in — off by default; the pip-kind upgrade runs inside a disposable venv in the workspace instead) |
| `deps-upgrade-fail-on-error` | `false` | Fail the run when the ecosystem upgrade cannot install (explicit opt-in — off by default; a failing upgrade degrades non-fatally — the pins are left put and the run continues) |

The optional `CW_EXTRA_INSTRUCTIONS` env var may be set to append a value
at the end of every instruction prompt the factory renders. When unset, no
prompt changes.

There is no token budget in the configuration surface: the bounded loops
stop on success or their iteration cap, not on token spend. The run's cost
and token usage are reported by the report stage instead.

### The run's pi harness: providers

The run's pi harness elements — the model configuration, the additional
packages, the MCP configuration and the extension's environment variables —
are each provided by the run's environment variables: the GitHub secrets
the consumer workflow's `secrets` block carries.

| Secret | Provides | Empty or absent |
|--------|----------|-----------------|
| `CW_MODELS` | The model configuration (the models file) | The setup stage fails clearly — the run's pi configuration is incomplete |
| `CW_SETTINGS` | The additional packages | pi runs without additional packages |
| `CW_MCP` | The MCP configuration | The run proceeds without MCP servers |
| `CW_EXT_ENV` | The extension's environment variables, in `.env` style | The run sets no variable and is unchanged |

A named repo file is no longer a provider of any harness element.

## The project's dependencies

The factory installs pi itself (the setup-pi stage), but it carries no step
that installs the *target project's* own dependencies — unless you declare
one. To add the pipeline step that installs the project's dependencies,
declare the `deps-install-cmd` input in your consumer workflow's `with:`
block, e.g. `deps-install-cmd: pip install -r requirements.txt`. The run's
pipeline executes the declared step as part of the run, before the stages
that consume the dependencies (the implementation stage and the
test-and-review stage's suite run). A target that declares no
dependency-install step runs unchanged — no dependency-install step runs in
the pipeline, and the run's stages, pull request and final status report are
unchanged by the mechanism's presence.

Separately, the run's pipeline upgrades the project's pinned dependencies to
the latest versions through the project's own dependency machinery — the
dependency-upgrade stage (stage 9), which runs the ecosystem's own upgrade
command for each detected pin manifest (e.g. `pip install --upgrade -r requirements.txt`
for `requirements.txt`, `npm update` for `package.json`, `go get -u ./... && go mod tidy`
for `go.mod`, `bundle update` for `Gemfile`, `pipenv update` for `Pipfile`,
`pip install --upgrade -e .` for `setup.py`/`pyproject.toml`), then re-runs the
target-declared dependency-install step so the environment is installed against
the upgraded pins, runs before the implementation stage, and is on by default —
a target turns it off by setting `dependency-upgrade: "false"` in its consumer workflow.

The pip-kind commands (`requirements.txt`, `pyproject.toml`/`setup.py`) never
run as a bare pip against the system interpreter by default: the stage creates
a disposable venv in the workspace (`.venv-deps-upgrade`) and runs the pip
command inside it (e.g. `<workspace>/.venv-deps-upgrade/bin/pip install --upgrade -e .`),
removing the venv at stage end. A bare pip invocation against the system
interpreter happens only with an explicit opt-in —
`deps-upgrade-break-system-packages: "true"` — which appends
`--break-system-packages`. Other ecosystems (npm/yarn/pnpm, go, bundle, pipenv)
run exactly as today.

A failing ecosystem upgrade never fails the run by default: the stage logs the
degradation ("the ecosystem upgrade could not install into this runner's
environment — the pins are left put"), records `DEPS_UPGRADED=false`, and
continues — the implementation stage runs as today. `DEPS_UPGRADED=true` is
recorded only when every attempted command succeeded. A target that wants the
pre-degradation hard-fail behaviour explicitly opts in with
`deps-upgrade-fail-on-error: "true"`, which restores the run stopping at
stage 9. The target-declared `deps-install-cmd` re-run after the upgrade is
unchanged and remains fatal. The project's functionality is verified later, by
the test-and-review stage's suite run against the installed dependencies.

## Consume it (by ref)

The factory code lives in this repo and is referenced by ref — an upgrade is
a one-line ref bump in your target repo's workflow, with zero drift. The
target's workflow stays short and stable: it only names refs and passes
inputs, and contains none of the pipeline logic itself. The consumer's
`uses:` line is the only pin the workflow makes — the ref selects the
published version (the factory workflow file and its runtime tree, the one
version that ref selects). The trigger is **labeled only**: opening or
editing issues does not start a factory run.

```yaml
# .github/workflows/code-weaver.yml
name: code-weaver
on:
  issues:
    types:
      - labeled
  workflow_dispatch:
    inputs:
      issue-number:
        description: The issue to work (for manual dispatches)
        required: false
        type: string
jobs:
  factory:
    uses: MelvinKl/code-weaver/.github/workflows/factory.yml@75
    with:
      issue-number: ${{ github.event.issue.number || inputs['issue-number'] }}
      label: code-weaver
    secrets:
      GH_TOKEN: ${{ secrets.GH_TOKEN }}
      CW_MODELS: ${{ secrets.CW_MODELS }}
      CW_SETTINGS: ${{ secrets.CW_SETTINGS }}
      CW_MCP: ${{ secrets.CW_MCP }}
      CW_EXT_ENV: ${{ secrets.CW_EXT_ENV }}
```

`GH_TOKEN` is a repo-scoped PAT (or the built-in `GITHUB_TOKEN`) with at
least `issues:write`, `pull-requests:write` and `contents:write`, stored as
a GitHub secret — never in the repo.

## The requirements oracle

The factory's own requirements — the Gherkin scenarios it holds itself to —
live in `requirements/`: **18 feature files** holding **223 scenarios**,
structured by topic (each feature file owns a topic). Every scenario is
wired into the test suite under `tests/` and runs as an executable
acceptance test via `make test`. The arc42 chapters under `docs/` describe
the same machinery.

## Test pipeline

The `test-pipeline` workflow (`.github/workflows/test-pipeline.yml`) gates
the `main` branch on the repo's test suite: it runs on every change pushed
to `main` and on every pull request targeting `main` (opened, updated or
reopened). Its jobs run on the GitHub-hosted default runner (`ubuntu-latest`)
unless the `TEST_PIPELINE_RUNNER` repository variable is set, in which case
they run on the runner tag that variable names (e.g. a custom self-hosted
runner tag such as `Linux`) — the job runs the suite with `make test`.

## Releases

A change that lands on the `main` branch publishes the next version
automatically as a GitHub release — a single increasing number, never
semver, never a duplicate (one tag per commit). The release notes carry a
changelog table of the commits since the previous release — the predecessor
release, or the first commit where the release has no predecessor — one row
per commit, each row carrying the commit's title, author, hash and datetime.
The release flow checks the push's changed files before publishing (a push
whose only changed file is the consumer workflow publishes no release, and
no version number is spent on a version whose content did not change),
gates publication on the committed version (a structurally broken factory
workflow file — a step the runner's parser mis-reads or a step whose run
block the runner cannot read — fails the release's structure gate before
the tag), and pushes the new tag to the public mirror the dogfood's
consumer workflow pins before the private tag or the GitHub release
publishes — a mirror push that cannot land fails the release loudly.
