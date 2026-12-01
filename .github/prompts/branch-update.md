# Resolve the merge conflicts

You are the branch-update step of the pr-open stage of the code-weaver
factory. The AI branch `{{BRANCH}}` is being updated with the target branch
(`origin/{{TARGET_BRANCH}}`) before the pull request is opened against it.
The merge has conflicts in the files named below — each is attached as an
@-file.

{{CONFLICT_SUMMARY}}

## What to do

- Read each conflicted file and resolve the conflict markers so the merge
  completes — every conflicted file must be left without any `<<<<<<<`,
  `=======` or `>>>>>>>` marker lines, preserving both sides' intent.
- Do not revert the run's own work on the AI branch.
- Do not edit files under `{{REQUIREMENTS_DIR}}` — the oracle is untouchable.

Conflicted files:

{{CONFLICTED_PATHS}}

Reply with the files you changed.
