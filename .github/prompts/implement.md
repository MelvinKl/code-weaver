# Implement the plan for issue {{ISSUE_NUMBER}}

You are the implementation stage of the code-weaver factory. Implement the
plan handed to you as your files.

## The issue

- number: {{ISSUE_NUMBER}}
- title: {{ISSUE_TITLE}}

The issue body:

{{ISSUE_BODY}}

## Requirement changes (if any)

{{REQUIREMENT_CHANGES}}

Changed requirement files:

{{CHANGED_FILES}}

## The plan (your files)

The current issue's plan is attached in full:

{{PLAN_FILE_CONTENT}}

The system prompt for this stage is attached in full:

{{SYSTEM_PROMPT_CONTENT}}

## How you work the plan

- Work exactly the open steps named: {{STEP_DIRECTIVE}}
- When a step is finished, mark that step done in the plan file
  (`- [x]`); leave every other step as it reads.
- Only the current issue's plan file (`{{PLAN_FILE}}`) is editable. No other
  plan file is changed.
- Implementation must not edit requirements: no file under
  `{{REQUIREMENTS_DIR}}` is ever touched.

## What the implementation produces

- The code changes named in the plan, made on the AI branch.
- Tests covering the new behaviour under `{{TESTS_DIR}}`. Each test that
  implements a Gherkin requirement carries a reference to the scenario it
  arose from, in its docstring as `<feature file>::<scenario name>`. A test
  that is only for correctness carries no such reference.
- The arc42 markdown files under `{{DOC_DIR}}` updated to reflect the change;
  the arc42 set stays complete.
- `README.md` updated where the implementation changed user-visible
  behaviour.

{{BROWNFIELD_NOTE}}

Reply with the files you changed and the step(s) you marked done.