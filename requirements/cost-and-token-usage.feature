@issue-43
Feature: Run cost and token usage in the report, token budget removed

  @issue-43 @report
  Scenario: The final report lists the run's token usage and total cost
    Given a run whose stages made pi calls
    When the report stage runs
    Then the final status report lists the total input tokens used across the run
    And the final status report lists the total output tokens used across the run
    And the final status report lists the total cost of the run's LLM usage
    And the listed cost is consistent with the run's recorded token usage

  @issue-43 @report
  Scenario: The usage totals cover every pi call the run made
    Given the run's stages made pi calls across several stages and loop iterations
    When the report stage assembles the run's usage totals
    Then the totals add up the usage of every pi call the run made
    And a pi call that left no usage record contributes nothing to the totals

  @issue-43 @report
  Scenario: Each pi call's token usage is recorded as the run proceeds
    Given a stage runs a pi call
    When the call finishes
    Then the call's input and output token counts are recorded in the run's state
    And the usage record travels with the run's state artifacts like every other stage value

  @issue-43 @report
  Scenario: The usage and cost of a failed run are reported too
    Given the run stopped early in a failed stage
    And the stages that ran before the failure made pi calls
    When the report stage assembles the usage totals of the run
    Then the totals cover the pi calls the run made before it stopped
    And the final status report still lists the tokens and the cost

  @issue-43 @config
  Scenario: The configuration surface and its documentation no longer carry a token budget
    Given the factory's configurable settings
    And the README's table of the factory's workflow inputs
    When a target configures the factory and the table is read
    Then the settings and the table contain no max-tokens input and no token budget
    And the resolved configuration recorded in the workflow log has no token budget
    And the max-loops setting stays configurable at its default of 100, still listed by the table

  @issue-43 @safety
  Scenario: The bounded loops stop on success or their iteration cap, not on token spend
    Given the pipeline contains the guard repair, the review-fix and the gate-fix loops
    And max-loops is non-zero
    When one of those loops runs
    Then the loop stops when its problems are resolved or when it reaches the max-loops iteration cap
    And no token budget is one of the loop's stopping conditions
