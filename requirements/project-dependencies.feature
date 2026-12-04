Feature: A target can add the pipeline step that installs the project's dependencies

  @dependencies
  Scenario: The factory provides a way for a target to add a project-dependency-install step
    Given a target project whose work needs the project's dependencies installed
    When the target declares a pipeline step that installs the project's dependencies
    Then the factory provides a way to accept that declaration
    And the run's pipeline executes the declared step as part of the run

  @dependencies
  Scenario: The declared dependency-install step runs before the stages that consume the dependencies
    Given a target declares a project-dependency-install step for its runs
    When the factory's stages that consume the project's dependencies run
    Then the declared step has executed before them
    And the implementation stage and the test-and-review stage's suite run see the installed dependencies

  @dependencies
  Scenario: A target that declares no dependency-install step runs unchanged
    Given a target project that declares no project-dependency-install step
    When the factory's run proceeds
    Then no dependency-install step runs in the pipeline
    And the run's stages, pull request and final status report are unchanged by the mechanism's presence

  @dependencies @docs
  Scenario: The README documents how to add the project-dependency-install step
    Given a target maintainer reading the README for how to run the factory
    When the maintainer looks for how to add the pipeline step that installs the project's dependencies
    Then the README's instructions show how to declare the step the run's pipeline executes
    And the arc42 documentation covering the same mechanism states the same

  @dependencies
  Scenario: The factory's run upgrades the target project's dependencies
    Given a target project with pinned project dependencies
    And the dependency-upgrade setting is at its default
    And the target declares the step that installs the project's dependencies
    When the factory's run proceeds
    Then the dependency-upgrade stage re-runs the declared install step as part of the run, through the target's own machinery
    And the dependency-upgrade stage runs before the implementation stage

  @dependencies
  Scenario: The dependency upgrade does not break the project's current functionality
    Given a target project whose test suite passes on the run's baseline
    When the dependency-upgrade stage re-runs the declared install step
    Then the stage itself does not run the project's test suite
    And the test-and-review stage's suite run is the check that the project's functionality holds against the installed dependencies
    And the run's stages that consume the dependencies work against that installed project

  @dependencies @docs
  Scenario: The README and the arc42 documentation describe the dependency-upgrade stage
    Given a target maintainer reading the README for how to run the factory
    When the maintainer looks for how the run's pipeline treats the project's dependencies
    Then the README describes the dependency-upgrade stage and how a target turns it off
    And the arc42 documentation covering the same mechanism states the same

  @dependencies
  Scenario: The dependency-upgrade stage actually updates the project's pinned dependencies to the latest versions
    Given a target project with pinned dependencies
    And the dependency-upgrade setting is on
    When the dependency-upgrade stage runs
    Then the project's pinned dependencies are moved to the latest versions available through the project's own dependency machinery

  @issue-222 @dependencies
  Scenario: The stage does not invoke pip against a PEP 668 externally-managed system Python without an explicit opt-in
    Given a Python target project with a pyproject.toml or setup.py
    And the runner's system Python is PEP 668 externally-managed
    When the dependency-upgrade stage runs its ecosystem upgrade
    Then the stage does not invoke a bare pip upgrade against the system interpreter
    And the upgrade runs inside an environment the stage can install into — a disposable venv in the workspace —
    And a pip invocation against the system interpreter happens only with an explicit opt-in (--break-system-packages or equivalent)

  @issue-222 @dependencies
  Scenario: A Python target with no declared dependency-install step proceeds through the run when the ecosystem upgrade cannot install
    Given a Python target project that declares no dependency-install step
    And no writable install environment exists for the ecosystem upgrade
    When the dependency-upgrade stage runs
    Then the stage degrades non-fatally, leaving the pins left put
    And the run continues past the dependency-upgrade stage, the implementation stage runs

  @issue-222 @dependencies
  Scenario: The stage does not hard-fail the run on a runner that cannot perform the ecosystem upgrade
    Given the ecosystem upgrade cannot succeed on the runner the run is on
    When the dependency-upgrade stage runs
    Then the stage logs the degradation and the run continues past the dependency-upgrade stage
    And the run fails only when the target explicitly opted into a hard-fail mode

  @issue-222 @dependencies
  Scenario: The PEP 668 failure path is covered by tests
    Given the dependency-upgrade stage and its PEP 668 path — an ecosystem upgrade that cannot install into the system interpreter
    When the stage's tests are read
    Then the PEP 668 path is covered by tests alongside the existing project-dependencies tests
    And the failure is tolerated and logged, not allowed to fail the run
