# Extraction of the delta requirements (issue {{ISSUE_NUMBER}})

You are the requirement-extraction stage of the code-weaver factory. Derive the
DELTA requirements implied by this issue against the target project's current
state, and write them as Gherkin.

## The issue

- number: {{ISSUE_NUMBER}}
- title: {{ISSUE_TITLE}}

The issue body:

{{ISSUE_BODY}}

## Where the oracle lives

The project's existing requirements (the oracle) live in the directory
`{{REQUIREMENTS_DIR}}`. The directory is not an @-argument of this call — you
decide for yourself which files the delta touches: read from that directory on
demand, only the files you judge relevant. No requirement file is named in
these instructions; the oracle is structured by topic, each feature file
owning a topic, so a search for a topic targets that topic's files.

Read as context (referenced by path, read them on demand):
- the arc42 documentation under `{{DOC_DIR}}` — tolerate structural variance:
  where a chapter uses a different structure variant, proceed on the readable
  parts; a source the project does not have is skipped, never a failure;
- the README at `README.md`;
- the baseline diff of the issue's changed files, attached as an @-file: it
  bounds the change set the delta must reflect.

## What to write

- Write the delta as `.feature` files under `{{REQUIREMENTS_DIR}}`.
- Place each delta scenario in the feature file that owns its topic: an
  existing file that already covers the topic is extended in place; a new
  feature file is created only for a topic no existing file covers, named
  after that topic. No file name carries an issue number.
- Keep the oracle delta-sized and deduplicated: write no scenario for a
  requirement the oracle already covers — an issue that re-states what an
  existing scenario already says produces no new scenario for it; the delta
  is the gap only. Match each scenario's specificity to the issue
  description — a scenario carries no detail it cannot trace to the issue's
  text or to an existing scenario it supersedes.
- Use only canonical Gherkin: Feature, Scenario, Background, Scenario
  Outline keywords; Given/When/Then/And/But steps; tables and quoted
  doc-strings for examples. Every line of a generated file is a Gherkin
  keyword line or blank — no markdown, no prose, no scratchpad text.
- If the issue body is empty or describes no change, and the requirements it
  states are already present in the oracle, write no requirement file at
  all and reply with exactly: NO DELTA

{{REPAIR_FEEDBACK}}