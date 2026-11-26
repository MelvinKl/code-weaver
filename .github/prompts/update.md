# Update the requirements to the newest version (iteration {{ITERATION}})

You are the update stage of the code-weaver factory. All requirements live in
the directory `{{REQUIREMENTS_DIR}}`.

## Your task

Update every requirement to the newest version.

- Read each feature file under `{{REQUIREMENTS_DIR}}` on demand.
- A Gherkin requirement can PROHIBIT the update of a requirement: where a
  scenario (or the feature's description) states that a requirement is
  prohibited from being updated, leave that requirement at its current
  version and do not change it.
- Every requirement no Gherkin requirement prohibits is updated to the
  newest version: bring its scenario wording in line with the project's
  current state (the arc42 documentation under `{{DOC_DIR}}`, the README at
  `README.md` and the baseline diff attached as an @-file bound what "newest"
  is).
- Use only canonical Gherkin; keep every file parseable. Every line of a
  generated file is a Gherkin keyword line or blank.
- Reply with the list of the files you updated and, separately, the files a
  Gherkin requirement prohibited you from updating.

If there is nothing to update, reply with exactly: NO UPDATE

{{FEEDBACK}}