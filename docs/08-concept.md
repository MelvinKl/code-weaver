# 8 Concept

The run is a line of stage jobs, each a separate GitHub Actions job. The
jobs talk only through the cumulative run-state artifact: the trigger job
records the run's state (the issue number and body, the bug label, whether
the run is a brownfield run, the extension-env provider declaration, the
called version, the baseline ref, the resolved configuration) and stashes
the runtime tree; every later stage job restores both from the trigger's
artifact before its first checkout replaces the workspace, relays the state
into its job environment, checks out the AI branch, runs its stage from the
materialised runtime tree, commits and pushes its work to the AI branch,
and re-uploads the cumulative state. The hand-off relies only on workflow
storage, never on the repo tree.

The setup-pi stage installs the latest version of pi for the run and
configures it from the run's provided harness (the GitHub secrets); no
pre-installed or pre-configured pi is a pre-requisite of the runner
environment, and the runner's pre-existing user-level configuration is never
used as the run's configuration.

The stages make pi calls in headless mode (`pi --print`), passing project
files as `@file` arguments or referencing them by path; a directory is never
an `@`-argument. A stage that makes a pi call is one of the five stage jobs
that run under the target's `job-timeout` backstop; the trigger and
setup-pi jobs are unaffected by that input.
