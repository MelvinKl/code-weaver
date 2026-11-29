# 12 Cross-cutting concepts

**Secrets and safety.** GH_TOKEN is a repo-scoped PAT or the built-in
GITHUB_TOKEN, stored as a GitHub secret, never in the repo. Secrets are
never plain inputs: the token and the run's pi harness providers pass via the
reusable workflow's `secrets` block, and no secret value appears in `with:`
inputs or committed files. The README carries a prominent warning at its top
advising use in a private repo only.

**Branch hygiene.** All writes land on `ai/code-weaver/<issue>`; the target
repo's main branch is never modified. A re-triggered run reuses the issue's
existing AI branch without re-cutting it; a fresh cut happens only when the
branch does not exist. A completed stage's work is committed and pushed to
the AI branch, so a run terminated after that stage loses none of the
completed stage's work.

**The audit trail.** Per-iteration logs exist in the workflow log or an
artifact, never committed to the repo. The arc42 docs carry an AI-activity
section for the run (see the AI-activity chapter). A stage's results reach
the later stages as workflow artifacts, and a crashed stage leaves a
persistent diagnosis on the runner.

**Configuration.** Every setting has a default and can be overridden per
target repo via workflow inputs; a declared timeout that fails the
trigger's validation ends the run before any stage runs; the resolved
configuration is recorded in the workflow log for audit, never committed to
the repo. The optional `CW_EXTRA_INSTRUCTIONS` env var may be set to append
its value at the end of every instruction prompt the factory renders — the
shared render path appends it when the var is set and leaves prompts
unchanged when unset; it is an env var, not a workflow input.
