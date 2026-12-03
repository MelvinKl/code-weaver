Feature: Configuration surface

  @config
  Scenario: The trigger label is configurable
    Given the default label input is "code-weaver"
    When a target sets label to another value
    Then the factory triggers on the target's value instead

  @config
  Scenario: The target branch is configurable
    Given the default target-branch input is "main"
    When a target sets target-branch to "develop"
    Then the PR is opened against develop

  @config
  Scenario: The git author is configurable
    Given the declared git-author inputs are empty or absent
    And the run's extension env provider carries GIT_AUTHOR_NAME and GIT_AUTHOR_EMAIL
    When the run commits its stage work on the AI branch
    Then all git actions use that identity (pi invocations and deterministic invocations through helper functions)
    And where the provider is empty or absent, the run's commit identity is whatever the runner's own git configuration provides

  @config
  Scenario: The declared git-author inputs are the first-class source for the run's commit identity
    Given the run's job env carries CW_GIT_AUTHOR_NAME and CW_GIT_AUTHOR_EMAIL — the declared git-author-name and git-author-email inputs
    When the run resolves its commit identity
    Then the declared inputs' values are the run's commit identity — the identity the run's commits carry — preferred over the extension env provider's certified identity and over the runner's own git configuration
    And where a declared input is empty or absent, the resolution falls back to the extension env provider's certified identity, then to the runner's own git configuration

  @config
  Scenario: Additional env vars are configurable
    Given the extension's environment variables are provided as a GitHub secret in ".env" style
    Then all cli calls set the env vars

  @config
  Scenario: The artefact directories are configurable
    Given the defaults are requirements-dir requirements/, plan-dir plans/ and doc-dir docs/
    When a target overrides any of them
    Then the factory reads and writes under the overridden paths
    And the guard-rail allowed sets follow the overridden paths as well as the prompts

  @config
  Scenario: Which configured model is used is adjustable
    Given the run's provided model configuration lists several models
    And the default llm-model input is "Qwen3.8"
    When a target sets llm-model to another already-configured model
    Then every pi invocation in the pipeline uses that model
    And the backend configuration itself is unchanged

  @config
  Scenario: The action ref is configurable
    Given the factory is consumed through the target repo's own workflow
    When the target edits the ref in its uses: line
    Then the factory runs from that ref
    And the target's own workflow file is the only file that changes

  @config
  Scenario: The loop caps are configurable
    Given the default is max-loops 25
    When a target lowers or raises it
    Then every bounded loop in the pipeline uses the target's values

  @config
  Scenario: A loop cap of 0 means no cap
    Given the default is max-loops 25
    When a target sets max-loops to 0
    Then the guard repair, review-fix and gate-fix loops run without a loop-count limit
    And the resolved configuration records the cap as removed (the 0 cap)

  @config
  Scenario: The pi call time cap is a configurable workflow input
    Given the factory's reusable workflow declares the pi-timeout input as a string
    And its default is "21600"
    When a target sets pi-timeout to another number of seconds
    Then every pi invocation in the pipeline runs under the target's value
    And a consumer that leaves the input undeclared keeps the default 21600-second (360-minute) cap

  @config
  Scenario: The job's timeout backstop is a target-side input
    Given the factory's reusable workflow declares the job-timeout input as a string
    And its default is "480" minutes
    When a target sets the job-timeout input to another number of minutes
    Then the extract, update, plan, implement and test-and-review jobs — the stage jobs the factory declares under the input — run under the target's value as their job-level timeout-minutes
    And the trigger, setup-pi, extract-check, update-check, plan-check, dependency-upgrade, implement-check, pr-open, pr-gates and report jobs are unaffected by the input — they keep the 480-minute backstop
    And a consumer that leaves the input undeclared keeps the 480-minute backstop

  @config
  Scenario: The fastmode threshold is a configurable workflow input
    Given the default fastmode threshold is 5 steps
    When a target sets the fastmode threshold to another number of steps
    Then a plan with fewer open steps than the target's value is implemented in a single iteration
    And a consumer that leaves the input undeclared keeps the default of 5

  @config @safety
  Scenario Outline: A declared timeout that fails the trigger's validation ends the run before any stage runs
    Given the target declares <violation>
    When the trigger stage validates the run's configuration
    Then the run fails at trigger time with a precise error
    And no stage runs after the trigger

    Examples:
      | violation |
      | a job timeout that is not a number of minutes |
      | a pi-timeout that is not a number of seconds |
      | a pi-timeout and job-timeout pair with no headroom between them — the job timeout does not exceed the resolved pi call cap (the declared pi-timeout value, or the 21600 default where undeclared) by at least the 30-minute headroom the stage's non-call work needs |

  @config
  Scenario: The resolved settings ride the resolved-configuration record
    Given the trigger stage records the run's resolved configuration in the workflow log
    When a run starts with a declared or default pi call cap and job timeout
    Then the resolved values are listed with the rest of the resolved configuration
    And the record stays in the workflow log, never committed to the repo

  @config
  Scenario: The dependency-upgrade setting is configurable
    Given the default for the dependency-upgrade setting is on
    When a target turns it off via its workflow inputs
    Then the run's pipeline runs without the dependency-upgrade stage
    And the run's stages, pull request and final status report are unchanged by the upgrade's absence

  @config
  Scenario: The AUTO_UPDATE setting is configurable
    Given the default for the auto-update setting is true
    When a target turns it off via its workflow inputs
    Then the run's pipeline runs without the update stage
    And the run's stages, pull request and final status report are unchanged by the stage's absence

  @config
  Scenario: Settings flow from workflow inputs to stage environment
    Given the target repo passes its settings via with on the reusable workflow
    When the factory runs
    Then every stage receives the settings via environment variables
    And the resolved configuration is recorded in the workflow log for audit, never committed to the repo

  @config @safety
  Scenario: Secrets are never plain inputs
    Given the factory requires GH_TOKEN and accepts the run's pi harness (the models, settings, mcp and extension-env providers) as GitHub secrets
    When the target repo wires them
    Then the token and the harness providers pass via the reusable workflow's secrets block
    And no secret value appears in with inputs or committed files

  @config
  Scenario: Project files are referenced by path, not injected into the pi call
    Given a stage builds a headless pi invocation with project files available (the arc42 docs, the Gherkin oracle, the README, the test output)
    When the stage passes those files to pi
    Then they are only referenced by path in the invocation
    And their contents are NOT embedded in the prompt in full
    And pi reads the ones the task needs on demand with its read tool
    And the invocation's token overhead stays small
    And a file list appears in an instruction only where the set is the instruction's scope — the changed requirements the plan must cover, the off-limits files the guard reverts, the plan file the implement stage works
    And where a stage must hand a project file to pi in full, the plan files and the system prompt are the only files it does so with

  Scenario: A pi call that dies with no output is a dropped stream, not a broken environment
    Given the model backend process is recreated while a stage's pi call is in flight
    And the call's stream closes with nothing delivered
    When the stage classifies the call's non-zero exit
    Then it retries the same iteration without counting it against the loop cap — the retry tolerance is itself bounded
    And only a failure that produced output fails the stage — an empty response fails the stage only when the bounded retry tolerance is exhausted

  @config
  Scenario: An optional extra-instructions env var is appended to every instruction prompt
    Given a stage builds its instruction prompt
    When the optional extra-instructions env var is set
    Then the var's value is added at the end of the rendered prompt
    And every instruction prompt the factory renders carries it
    When the env var is unset
    Then the rendered prompts are unchanged
