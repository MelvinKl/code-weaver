# 10 Building block view

- **The reusable workflow** (`factory.yml`): fifteen stage jobs, every
  stage's steps inlined, every `run:` step declaring its shell explicitly.
- **The runtime tree** (`.github/scripts`, `.github/prompts`): the stage
  scripts, the shared library (`cwlib`), and the pi prompt templates of the
  published version; materialised by the trigger job and carried to every
  later stage job by the trigger's artifact.
- **The shared library** (`cwlib`): the run state (one value per file), the
  three-source configuration resolution, the single git entry point, the
  extension-env entry snapshots and delivery checks, the GitHub API client,
  per-call usage records, the stage entry (configuration, delivery checks,
  crash channel), the headless pi invocation, the Gherkin oracle access and
  the shared "only X changed" guard.
- **The shared guard:** one implementation, four call sites (the
  requirement-check, update-check, plan-check and implement-check stages).
  Each check collects the files changed against the baseline recorded before
  the stage ran, compares them against its per-stage allowed set, and repairs
  a violation with a pi call — the off-limits files named, told to be
  reverted, the stage's own work told to stay valid — instead of reverting by
  git and restarting the stage. Guard repairs are capped by the loop cap.
- **The bounded loops:** the guard repair, review-fix and gate-fix loops are
  bounded by `MAX_LOOPS` alone (a cap of 0 means uncapped); an empty model
  response does not consume the loop budget (the retry tolerance is itself
  bounded); a pi call cut off at its time cap is retried, not treated as a
  broken environment.
