@issue-198 @test-pipeline
Feature: Test pipeline on main and PRs

  @issue-198 @test-pipeline
  Scenario: The pipeline runs the tests on a change to the main branch
    Given a change is pushed to the code-weaver repo's main branch
    When the test pipeline observes the main branch advance
    Then the test pipeline runs the test suite

  @issue-198 @test-pipeline
  Scenario: The pipeline runs the tests on a PR against main
    Given a pull request is opened, updated or reopened whose target branch is the code-weaver repo's main branch
    When the test pipeline observes the pull request
    Then the test pipeline runs the test suite

  @issue-198 @test-pipeline
  Scenario: The pipeline runs on the GitHub-hosted runner by default
    Given the test pipeline with the TEST_PIPELINE_RUNNER repository variable unset
    When the pipeline's runner configuration is read
    Then the pipeline's jobs run on the GitHub-hosted runner tag "ubuntu-latest"

  @issue-198 @test-pipeline
  Scenario: The pipeline runs on a custom runner where the repository variable is set
    Given the TEST_PIPELINE_RUNNER repository variable is set to a runner tag
    When the pipeline's runner configuration is read
    Then the pipeline's jobs run on the runner tag the variable names
