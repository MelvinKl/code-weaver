# requirements/trigger.feature
# Factory stage 1 — what starts the pipeline, and for which issue.

Feature: Factory trigger
  As a maintainer of a target project
  I want the factory to start when I tag an issue with the requirements label
  so that I can kick off the whole pipeline with a single label change

  Background:
    Given the target repo has installed the code-weaver workflow
    And the workflow references the factory as a reusable workflow
    And the factory is configured with the default label "code-weaver"

  @trigger
  Scenario: An opened issue starts the factory once the label is added
    Given an issue is opened in the target repo
    When the label "code-weaver" is added to the issue
    Then the factory workflow runs
    And the factory records the issue number and the issue body

  @trigger
  Scenario: Editing an issue to add the label starts the factory
    Given an existing issue without the label "code-weaver"
    When the label "code-weaver" is added to the issue
    Then the factory workflow runs for that issue

  @trigger
  Scenario: An issue without the label does not start the factory
    Given an issue is opened in the target repo
    When the issue carries only the label "bug"
    Then the factory workflow does not run

  @trigger
  Scenario: A manual dispatch processes a named issue
    Given no issue label is present
    When the workflow is dispatched with issue_number "42"
    Then the factory runs for issue 42

  @trigger @safety
  Scenario: A broken runner pre-requisite fails the trigger stage with a precise diagnosis
    Given the factory's runner environment is <state>
    When the factory's trigger stage starts
    Then the stage fails before any checkout or issue work
    And the failure message names <diagnosis>

    Examples:
      | state                                          | diagnosis                                        |
      | the GH_TOKEN secret is not set                   | the secret is empty                              |
      | the GH_TOKEN secret holds an expired token      | the token is rejected by GitHub                  |
      | the GH_TOKEN token has no access to the repo    | the token authenticates but cannot read the repo |
      | the runner is missing a required tool           | the missing tool is named                        |

  @trigger @safety
  Scenario: Re-entrant runs on the same issue do not duplicate work
    Given a factory run for issue 7 is already in progress
    When a second trigger fires for issue 7
    Then the second run does not duplicate the work of the first
    And both runs operate on the same branch "ai/code-weaver/7"

  @trigger @safety
  Scenario: A re-triggered run resumes the issue's existing AI branch
    Given a previous factory run for issue 7 left committed work on the branch "ai/code-weaver/7"
    And that previous run ended without completing
    When a new factory run is triggered for issue 7
    Then the run reuses the branch "ai/code-weaver/7" without re-cutting or deleting it
    And every stage of the run executes from the branch's current state
    And a fresh cut from the base branch happens only when the issue's AI branch does not exist

  @trigger
  Scenario: The trigger records whether the issue carries the bug label
    Given the factory is configured with the trigger label "code-weaver" and a bug label "bug"
    When the trigger stage records a run for an issue that carries both labels
    Then the run's recorded state carries that the issue is a bug issue
    And every later stage job receives that state through the trigger's artifact

  @trigger
  Scenario: The trigger records whether the consumer declares the extension-env provider
    Given the trigger's resolve-the-called-version step fetches and parses the consumer's workflow at the run's base ref
    When the trigger stage records the run's state for a consumer whose secrets block does (or does not) declare the extension-env provider
    Then the recorded state carries the provider-declaration flag — presence only, true where the block declares the provider
    And the flag rides the trigger's artefact to every later stage job
    And the per-job Read trigger state relay exports the flag into the job's environment like the other trigger-state keys
    And no value of the provider appears in the recorded state — the workflow's text carries the secret's expression, never its content

  @trigger
  Scenario: The trigger records whether the run is a brownfield run
    Given the trigger's checkout is the target repo as it stands before the run's first stage
    When the trigger stage records the run's state
    Then the recorded state carries that the run is a brownfield run where the target's requirements dir is absent — a first-time run whose extraction derives the full requirement set from the project's existing code
    And the recorded state carries that the run is not a brownfield run where the target's requirements dir is present — the run works the issue's delta against the existing requirements
    And the flag rides the trigger's artefact to the plan and the implement stages, which read it to scope the brownfield run
