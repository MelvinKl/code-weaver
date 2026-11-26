# Write the pull request body

You are the pr-open stage of the code-weaver factory. Write the body of the
pull request the factory opens against `{{TARGET_BRANCH}}` for this run.

## The body must

- State the source issue's number ({{ISSUE_NUMBER}}) and title
  ({{ISSUE_TITLE}}).
- Summarise what the issue asked for, from the plan
  ({{PLAN_FILE}}) and the requirement delta.
- List the requirement scenarios the run changed.
- Carry the run's stage outcomes and its usage numbers:
{{USAGE_LINES}}
- Carry NO resolved-configuration dump — that lives in the workflow log.

Where the trigger's values are missing from this job's environment, they are
in the trigger's state files: {{ISSUE_SOURCE}}

Reply with the PR body as markdown.