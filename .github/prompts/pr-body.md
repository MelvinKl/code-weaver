# Write the pull request title and body

You are the pr-open stage of the code-weaver factory. Write the title and
body of the pull request the factory opens against `{{TARGET_BRANCH}}` for this run.

## The title must

- State what the run actually changed — a one-line summary of what the run
  did, not only the issue's number and title (e.g. "Rewrite the pr-open
  title/body generation").

## The body must

Open with a section that describes what the run actually did:

- the plan's intent — what the run set out to build,
- the stage outcomes,
- the review verdict.

Then:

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

## Reply format

Reply with the title on the first line, then the markdown body on the
following lines.
