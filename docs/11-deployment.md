# 11 Deployment and operations

## The run's pi harness: providers

The run's pi harness is provided per run — all pi configurations are set by
env vars. Each harness element's provider is the run's environment variables:
the GitHub secrets the consumer workflow's `secrets` block carries. A named
repo file is no longer a provider of any harness element.

| Provider (GitHub secret) | Harness element | Empty or absent |
|--------------------------|-----------------|-----------------|
| `CW_MODELS` | The model configuration (the models file) | The setup stage fails clearly — the run's pi configuration is incomplete |
| `CW_SETTINGS` | The additional packages | An empty or absent settings provider leaves pi without additional packages |
| `CW_MCP` | The MCP configuration | The run proceeds without MCP servers |
| `CW_EXT_ENV` | The extension's environment variables (`.env` style) | The run sets no variable and is unchanged |

`GH_TOKEN` is a repo-scoped PAT (or the built-in `GITHUB_TOKEN`) with at
least `issues:write`, `pull-requests:write` and `contents:write`, stored as
a GitHub secret — never in the repo.

## The setup stage (stage 2)

The setup-pi stage installs the latest version of pi for this workflow run
and configures it for the run. No pre-installed or pre-configured pi is a
pre-requisite of the runner environment: the stage installs pi, writes the
provided harness into the agent directory the run's pi invocations resolve
(the runner's pre-existing user-level configuration is replaced for the run,
not what the invocation resolves), and verifies the installed pi with a
headless smoke check against the selected model before any later stage runs.

## The project's dependencies

The factory installs pi itself (the setup-pi stage) but carries no step that
installs the target project's own dependencies unless the target declares
one. A target adds the pipeline step that installs the project's dependencies
by declaring the `deps-install-cmd` input in its consumer workflow's `with:`
block; the run's pipeline executes the declared step before the stages that
consume the dependencies (the implementation stage and the test-and-review
stage's suite run). A target that declares no dependency-install step runs
unchanged.

Separately, the dependency-upgrade stage (stage 9) upgrades the target
project's pinned dependencies to the latest versions — default on, configurable
off via the `dependency-upgrade` input — runs before the implementation stage,
and keeps the project's current functionality intact (the project's test suite
still passes against the upgraded dependencies). It runs the ecosystem's own
upgrade command for each detected pin manifest (pip/npm/go/bundle/pipenv/
setup.py), then re-runs the target-declared dependency-install step so the
environment is installed against the upgraded pins.

The pip-kind commands (`requirements.txt`, `pyproject.toml`/`setup.py`) never
run as a bare pip against the system interpreter by default: the stage creates
a disposable venv in the workspace (`.venv-deps-upgrade`) and runs the pip
command inside it, removing the venv at stage end. A bare pip invocation
against the system interpreter happens only with an explicit opt-in —
`deps-upgrade-break-system-packages: "true"` — which appends
`--break-system-packages`. A failing ecosystem upgrade never fails the run by
default: the stage logs the degradation and leaves the pins put, records
`DEPS_UPGRADED=false`, and continues past the stage; `DEPS_UPGRADED=true` is
recorded only when every attempted command succeeded. A target that wants the
hard-fail behaviour explicitly opts in with `deps-upgrade-fail-on-error:
"true"`, which stops the run at stage 9. The target-declared
`deps-install-cmd` re-run after the upgrade is unchanged and remains fatal.

## The runtime tree and the release flow

The factory code lives in this repo and is referenced by ref: the reusable
workflow (self-contained — its stage steps are inlined in the workflow file)
and the runtime tree its steps execute (the `.github` scripts, the stage
scripts, the pi prompt templates) are one published version. A change that
lands on the `main` branch publishes the next version automatically as a
GitHub release — a single increasing number, never semver, never a duplicate
(one tag per commit). A push whose only changed file is the consumer
workflow publishes no release, and a structurally broken factory workflow
file fails the release's structure gate with the exact cause, before the tag.
