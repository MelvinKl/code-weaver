# 7 Quality scenarios

**Safety.** GH_TOKEN is repo-scoped and never committed. Work only happens
on the AI branch `ai/code-weaver/<issue>`; the target's main branch is never
modified. A broken stage cannot corrupt the target branch — the partial work
stays on the AI branch, reviewable via the PR. Every loop in the pipeline is
bounded by its iteration cap (a cap of 0 means uncapped), and the factory is
guaranteed to terminate while all remaining loop caps are non-zero.

**Auditability.** Per-iteration logs exist in the workflow log or an
artifact, never committed to the repo. The arc42 docs carry an AI-activity
section for the run. A stage's results reach the later stages as workflow
artifacts. A crashed stage leaves a persistent diagnosis on the runner: the
full traceback in the runner's diagnostic log and a one-line failure reason
in the stage's artifact.

**Portability.** A stage resolves its inputs without trusting the runner's
env plumbing (the action input, the CW_<name> job env, or the trigger
artifact's state files). A stage locates its code without the runner's
action var. No step of a job dies with "detected dubious ownership".
