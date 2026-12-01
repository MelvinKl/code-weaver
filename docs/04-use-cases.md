# 4 Use cases

**Kick off the factory.** A maintainer tags an issue with the trigger label
(default `code-weaver`); the factory runs for that issue. Opening or editing
issues does not start a run — the trigger is labeled only. A maintainer can
also dispatch the workflow manually with a named issue.

**Review the result.** The factory opens a PR from the AI branch to the
target branch; the PR is the final status report (a structured document
about the issue and the run, plus a compact Run status footer — the result,
any skipped stage, the delivery picture and token usage and cost). A human
reviews the PR before merging — merging is a human decision.

**Upgrade the factory.** A maintainer of a target repo bumps the ref in its
consumer workflow's `uses:` line; the next factory run uses the new version.
The target's own workflow file is the only file that changes.
