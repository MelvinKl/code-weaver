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
