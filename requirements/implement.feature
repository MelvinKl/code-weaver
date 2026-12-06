Feature: Implementation

  Background:
    Given the plan-check stage passed
    And a single plan exists under plans/ for the issue, named plans/<issue_number>.md, in Jira-ticket style with an ordered step checklist

  @implement
  Scenario: The plan is implemented as code
    Given an accepted plan under plans/
    When the implement stage runs pi with the implement prompt template
    Then the code changes named in the plan are made on the AI branch

  @implement
  Scenario: The implementation works the next open step and marks it done
    Given the plan file has one or more open (`- [ ]`) steps
    And the plan's open step count is at or above the fastmode threshold
    When the implement stage runs pi with the implement prompt template
    Then the implementation works exactly one open step — the first open step that is not owner-only, reading from the top of the Steps checklist
    And it marks that step done (`- [x]`) in the plan file when finished

  @implement
  Scenario: A plan below the fastmode threshold is implemented in a single iteration
    Given the plan file's open step count is below the fastmode threshold
    When the implement stage runs pi with the implement prompt template
    Then the implementation works every open step of the plan that is not owner-only in that single call
    And every step it works is marked done (`- [x]`) in the plan file when finished
    And the stage runs no further per-step iteration for the plan

  @implement
  Scenario: The implementation loops until every step is done or a cap is reached
    Given the plan file still has open steps after a step is marked done
    When the implement stage is called again
    Then it works the next open step and marks it done
    And it keeps doing this until every step is done or the loop cap is reached

  @implement
  Scenario: Every completed implementation step is committed and pushed
    Given the implement stage works the plan one step at a time
    When a completed step's changes are committed on the AI branch
    Then the stage pushes the AI branch before it starts the next step
    And a run terminated after that push keeps the completed step's work on the remote branch
    And a re-triggered run finds the step still marked done in the plan file

  @implement
  Scenario: Tests are generated for the new behaviour
    When the implement stage runs
    Then tests covering the new behaviour are added under tests/
    And each test that implements a requirement carries a reference to the Gherkin scenario it arose from

  @implement
  Scenario: The arc42 documentation is updated and complete
    Given the implementation changed the architecture
    When the implement stage runs
    Then the arc42 markdown files are updated to reflect the change
    And the arc42 set under docs/ stays complete

  @implement
  Scenario: The README is kept current
    Given the implementation changed user-visible behaviour
    When the implement stage runs
    Then README.md is updated accordingly

  @implement
  Scenario: Implementation must not edit requirements
    Given the implement stage finished
    When the implement-check stage runs
    Then no file under requirements/ has changed
    And any such edit is reverted by the guard's pi repair call — it does not re-run the stage or loop back to the plan stage

  @implement
  Scenario: Implementation may only edit the current issue's plan
    Given more than one plan exists under the plan dir (plans for different issues)
    And the implementation for issue N has finished a step named in plans/N.md
    When the implement stage commits its work
    Then plans/N.md marks that step as done
    And no other plan file (e.g. plans/M.md) is changed
    And the implement-check passes with the plan change intact

  @implement
  Scenario: An empty implementation on an already-implemented branch is a no-op, not an error
    Given a re-triggered run whose branch already carries the implemented work
    And every step in the plan is already marked done
    When the implement stage reads the plan and finds no open step
    Then the stage succeeds as a satisfied no-op
    And the empty response is not treated as a failure of the model or the environment

  @implement @safety
  Scenario: An empty implementation on an empty tree still fails cleanly
    Given the implement stage's model response is empty with no file changes
    And the branch carries no diff against the run's baseline
    And the implementation plan is not empty and has steps
    When the stage's bounded retry tolerance is exhausted
    Then the stage fails with an explicit "model kept returning empty output" error
    And no later stage runs on the empty work

  Scenario: The plan is handed to pi as its files
    Given the planning stage wrote a plan file under the plan directory
    When the implementation stage builds pi's context
    Then the current issue's plan file is expanded to that file as an @-argument
    And no directory is ever passed as an @-argument

  Scenario: The implement guard runs inverted-allow
    Given a repo the implementation must add code and tests to
    And a `tests/` dir (or docs set, top-level files) that did not exist before the stage ran
    When the implementation guard computes its denied set and its allow set
    Then the denied set is the protected set — the requirements dir and the plan dir
    And the allow set re-allows exactly the current issue's plan file and pycache at any depth
    And everything else is admitted — the tests the implementation has the job to implement are never reverted
    And no other plan file is allowed
    And the requirements dir stays off-limits

  @implement
  Scenario: An empty implementation plan skips the implement step
    Given the implementation plan is empty with no planned changes
    Then the stage is skipped with no error
    And the next stage runs on the empty work

  @implement @brownfield
  Scenario: A brown field run adjusts the tests without implementing code
    Given a run whose requirements were extracted from the project's existing code
    When the implement stage works the plan
    Then the implementation changes no source code — the changed files are the tests and the issue's plan file
    And the existing tests are adjusted to reference the requirements they describe
    And each adjusted test that implements a scenario cites it in its docstring as <feature file>::<scenario name>

  @implement
  Scenario: The implement stage's completion log tracks the plan's steps
    Given the plan file has open (`- [ ]`) and done (`- [x]`) steps
    When a clean generation call inside the implement stage has just marked a step done
    Then the implement stage logs the per-step progress — "step <done>/<total> of the plan done; <remaining> step(s) remain" — done, total and remaining counted from the plan file's checkboxes
    And no "stage complete" is printed by the implement stage while any step of its plan remains open
    And only when the plan file has no open step left does the stage log the all-steps-done line with the plan's total step count — the only line the stage prints that calls the stage complete
    And the stages that make a single pi call keep the plain "stage complete" line from the shared stage finish — the per-step completion label is the implement stage's own, the shared loop not forcing one wording on every caller

  @implement
  Scenario: Only the Steps checklist counts as open plan steps
    Given a plan file whose Steps section has every step marked done
    And the same file carries unchecked acceptance-criteria checkboxes
    When the implement stage reads the plan
    Then the stage completes as a satisfied no-op — no pi call is spent
    And the unchecked acceptance-criteria lines do not count as open steps

  @implement
  Scenario: A per-step iteration with no working-tree changes commits nothing
    Given the plan still has open steps after a completed step is committed and pushed
    And the next iteration's pi call changes no working-tree file
    When the implement stage commits that iteration's work
    Then the stage skips the empty commit instead of failing
    And the iteration is logged as a no-op with no commit or push of the empty iteration

  @implement
  Scenario: A fastmode run commits and pushes its completed step(s)
    Given the plan file's open step count is below the fastmode threshold
    When the single fastmode iteration completes a step
    Then the step's changes are committed and pushed on the AI branch — the same as a per-step run

  @implement
  Scenario: A fastmode run that fails on a later step still has its completed step committed and pushed
    Given the plan file's open step count is below the fastmode threshold
    And the fastmode iteration completed a code step but failed on a later step
    When the implement stage fails
    Then the completed code step's work is already committed and pushed on the AI branch before the failure is recorded

  @implement
  Scenario: Owner-only or not-code steps are excluded from the implement loop
    Given the plan file's open steps include a step explicitly marked as owner-only or not-code
    When the implement stage runs
    Then the owner-only step is not handed to pi
    And the step is skipped with a clear log line or marked done-or-deferred explicitly
    And the step does not become the loop's permanent retry target

  @implement
  Scenario: A no-progress owner or not-applicable step is deferred and the stage completes
    Given the plan file's only remaining open step is owner-only or not-applicable
    When the implement stage runs
    Then the stage completes with a clear log line naming the deferred step
    And the owner-only step is not marked done, is never worked and stays open for the requirements owner
    And the loop does not spin to the iteration cap on that step

  @implement
  Scenario: A requirements-stage-only step is excluded from the implement loop
    Given the plan file's open steps include a step the implementation stage must never take because it is requirements-stage-only (e.g. "requirements stage only", "off-limits to implementation", "left open for the requirements owner")
    When the implement stage runs
    Then the requirements-stage-only step is not handed to pi
    And the step is skipped with a clear log line
    And the loop does not spin to the iteration cap on that step
    And the stage completes with a clear log line naming the requirements-stage-only step once it is the only remaining open step

  @implement
  Scenario: The implement stage carries the full issue description alongside the requirement changes
    Given a bug-labelled run whose extraction stage was skipped and whose delta may carry no requirement change
    When the implementation stage builds pi's context
    Then the instructions carry the issue — its number, title and body — as what the implementation must cover
    And any requirement changes the run produced are carried alongside the issue description
