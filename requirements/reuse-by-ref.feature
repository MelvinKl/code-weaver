Feature: Reuse by ref, never copy-paste

  @reuse
  Scenario: The factory is invoked as a reusable workflow
    Given the target repo's workflow .github/workflows/code-weaver.yml
    When it invokes the factory
    Then an external target uses MelvinKl/code-weaver/.github/workflows/factory.yml at a version tag — one pin: the ref selects the published version, so no relayed ref accompanies it
    And a repo that is the factory project itself pins the public release line too — a version tag of the MelvinKl line — with the (legacy) factory-ref input left undeclared
    And it passes issue-number and the factory settings via with
    And it passes GH_TOKEN via secrets

  @reuse
  Scenario: The target workflow stays short and stable
    Given the target repo's workflow file
    Then it only names refs and passes inputs
    And it contains none of the pipeline logic itself

  @reuse
  Scenario: The factory workflow is self-contained
    Given the factory's reusable workflow
    When its stage jobs are read
    Then every stage's steps live in the workflow file itself
    And no step references the factory's actions as separate files
    And the file is plain text that stores no binary content — the runtime tree its steps execute is not embedded in it as a base64 tarball

  @reuse
  Scenario: The stage jobs materialise the runtime tree before their first checkout
    Given a factory run on a target repo whose tree holds no copy of the factory's runtime tree
    When a stage job starts
    Then the first job of the run materialises the runtime tree into the runner's temp dir before the first checkout replaces the workspace
    And every later stage job restores it from the trigger's artifact before its first checkout replaces the workspace
    And its stage steps run their scripts from that materialised copy

  @reuse
  Scenario: The whole version is one ref
    Given the factory's reusable workflow at a published version ref
    When a target invokes it at that ref
    Then the workflow file and the runtime tree its steps execute are the one version that ref selects — the file's inlined stage steps and its runtime tree, the trigger's artifact carrying the tree across jobs, the file storing no binary payload
    And a target's ref bump upgrades the factory atomically, with no separate ref to keep in step
    And the consumer's uses: ref is the only pin the consumer's workflow makes — the tree the run executes is the one the ref's version carries

  @reuse
  Scenario: A run triggered in the factory's own repo works on that repo's code
    Given the triggered repo is the factory project itself
    When a stage job starts
    Then the run's workflow file is the public release the dogfood pins — the factory workflow at a version tag of the MelvinKl line, never a clone of the factory repo at a second ref
    And each stage job materialises the runtime tree of the pinned version — the tagged version's tree, kept consistent with the file by the release flow's structure gate — and runs its stage steps from that copy
    And the code the run works is the triggered repo's own — the pin selects the machinery (the file and its runtime tree as one published version), never the code

  @reuse
  Scenario: An upgrade is a ref bump
    Given the code-weaver repo tagged a new release
    When the target repo bumps the ref in its workflow
    Then the next factory run uses the new version
    And the target's workflow file keeps its single pin — the uses: line
    And no other file in the target repo changed

  @reuse
  Scenario: Every published version is a stable ref
    Given the code-weaver repo has published versions
    When a new release is published
    Then its tag is a single increasing version number
    And workflows pinned to an older ref keep working
    And a re-run of the release at an unchanged HEAD publishes nothing — one tag per commit, so a number is never spent on a duplicate

  @reuse
  Scenario: Stage steps declare their shell explicitly
    Given a reusable-workflow factory consumed by this repo's ref
    And the factory's stage steps are inlined workflow steps whose run blocks run scripts
    When a stage step defines a run: but no shell:
    Then the step relies on the runner's default shell instead of the one the script was written against
    And the stage fails before any of its processes start
    And every stage step in the factory declares its shell explicitly

  @reuse @issue-100
  Scenario: The factory workflow file stays within the max allowed size
    Given the factory's reusable workflow .github/workflows/factory.yml
    When its size is measured
    Then it is at most 500kb — the max allowed size for the file

  @reuse @issue-104
  Scenario: The runtime tree reaches every stage job of a run on a different repo
    Given a target repo that is different from the factory's own repo
    And the target repo's consumer workflow invokes the factory's workflow at a version tag
    When a factory run on that target repo reaches its first job
    Then the first job fetches the called version's runtime tree from the factory repo at the called ref into the runner's temp dir without the fetch failing
    And the materialised runtime tree is the called version's — the tree of the ref the consumer's uses: line selects
    And the trigger's artifact carries the stashed tree — including the hidden directory the stage scripts live under — to every later stage job
    And every later stage job restores the tree from that artifact before its first checkout
    And no stage job of the run dies on a missing stashed runtime file
