"""Tests wiring the requirement-extraction.feature scenarios (factory
stages 3 + 4)."""
import os
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from _harness import FakeRunner, monkeypatch, envpatch, check, check_eq, stage_module, chdir
from _fakes import (FakeGh, FakeGit, FakePi, ScriptedPi,
                    install_fake_gh, install_fake_git)
from _text import wf, readme, read_rel

ORACLE_A = "Feature: thing\n\n  Scenario: the thing works\n    Given the thing exists\n"


def _runner(files=None, prestate=None):
    pre = {
        "ISSUE_NUMBER": "7", "ISSUE_TITLE": "make the thing",
        "ISSUE_BODY": "add the thing to the project", "IS_BUG": "false",
        "EXT_ENV_DECLARED": "false", "BASELINE_REF": "main",
        "BASELINE_DIFF_FILE": "", "MAX_LOOPS": "25", "NO_DELTA": "false",
        "MODELS_JSON": '{"providers": {"llama-swap": {"cost": '
                        '{"input": 100, "output": 1000}, '
                        '"models": [{"id": "Qwen3.8"}]}}}',
        "LLM_MODEL": "Qwen3.8",
    }
    if prestate:
        pre.update(prestate)
    files = files if files is not None else {
        "README.md": "# target\n",
        "docs/02-04-architecture.md": "# architecture\n",
        "requirements/thing.feature": ORACLE_A,
    }
    runner = FakeRunner(prestate=pre, files=files, secrets={"GH_TOKEN": "tok"})
    runner.start()
    fakegit = FakeGit(runner.workspace,
                      initial_files={k: v for k, v in files.items()})
    fakegit.config = {"user.name": "Code Weaver",
                      "user.email": "weaver@code-weaver"}
    return runner, fakegit


def test_the_baseline_captures_the_issues_change_set():
    """requirement-extraction.feature::The baseline captures the issue's change set

    Given the issue describes a change already visible in the working tree
    When the baseline stage runs
    Then the baseline is the git diff of the issue's changed files
    And a baseline git ref is recorded for the later guard-rail checks"""
    files = {"README.md": "# target\n", "src/app.py": "print('before')\n"}
    runner = FakeRunner(prestate={
        "ISSUE_NUMBER": "7", "ISSUE_TITLE": "t", "ISSUE_BODY": "b",
        "IS_BUG": "false", "EXT_ENV_DECLARED": "false", "MAX_LOOPS": "25",
    }, files=files, secrets={"GH_TOKEN": "tok"},
        event={"action": "labeled", "label": {"name": "code-weaver"},
               "issue": {"number": 7, "title": "t", "body": "b", "labels": []}},
        event_name="issues")
    runner.start()
    stage1 = stage_module("stage1_trigger")
    import cwlib.state as st
    import cwlib.gitx as gitx
    dest = tempfile.mkdtemp(prefix="cw-rt-")
    def fm(repo, ref):
        st.write("RUNTIME_TREE", dest)
        return dest
    gh = FakeGh(issues={"7": {"number": 7, "title": "t", "body": "b", "labels": []}},
                files={"main:.github/workflows/code-weaver.yml":
                       "on: issues\n  label: code-weaver\n"
                       "jobs:\n  run:\n    uses: MelvinKl/code-weaver/"
                       ".github/workflows/factory.yml@50\n"})
    fakegit = FakeGit(runner.workspace,
                      initial_files={k: v for k, v in files.items()})
    fakegit.config = {"user.name": "Code Weaver",
                      "user.email": "weaver@code-weaver"}
    ctxs = [install_fake_gh(gh), install_fake_git(fakegit),
            monkeypatch(stage1, "materialise_runtime_tree", fm)]
    for c in ctxs:
        c.__enter__()
    _cwd = os.getcwd()
    try:
        # the issue's change is committed on the head the event points at
        # (the PR branch); the base branch stays at the pre-change tree
        os.chdir(runner.workspace)
        os.environ["GITHUB_BASE_REF"] = "refs/heads/main"
        import cwlib.gitx as gx
        gx.git(["checkout", "-b", "pr-7"])
        with open("src/app.py", "w") as f:
            f.write("print('after')\n")
        gx.git(["add", "-A"])
        gx.git(["commit", "-m", "the issue's change"])
        stage1.main()
    finally:
        os.chdir(_cwd)
        for c in reversed(ctxs):
            c.__exit__(None, None, None)
        runner.stop()
    check_eq(runner.read_state("BASELINE_REF"), "main",
             "a baseline git ref is recorded for the later guard-rail checks")
    diff_file = runner.read_state("BASELINE_DIFF_FILE", "")
    check(diff_file and "src/app.py" in open(diff_file).read(),
          "the baseline is the git diff of the issue's changed files (%r)" % diff_file)


def test_requirements_are_derived_from_the_project_itself():
    """requirement-extraction.feature::Requirements are derived from the project itself

    Given the project has the arc42 markdown files, docs/ and README.md
    When the extraction stage runs pi with the requirements prompt template
    Then pi reads the arc42 markdown files, the baseline diff and docs/README as context
    And pi reads the oracle files it judges relevant from the requirements directory on demand
    And the derived requirements are the delta implied by the issue text against that baseline"""
    runner, fakegit = _runner()
    stage3 = stage_module("stage3_extract")
    fakepi = FakePi(runner.tmp)
    fakepi.spec(runner, reply="wrote the delta",
                write={"requirements/derived.feature":
                       "Feature: derived\n\n  Scenario: the delta lands\n"
                       "    Then the delta is written\n"},
                usage={"input_tokens": 5, "output_tokens": 5})
    ctxs = [install_fake_git(fakegit)]
    for c in ctxs:
        c.__enter__()
    try:
        _cwd = chdir(runner.workspace)
        _cwd.__enter__()
        from cwlib import config as cx
        resolved = cx.resolve_all()
        prompt, at_files = stage3.build_prompt(resolved)
        # pi reads the project's own sources as context — referenced by path
        check("docs/02-04-architecture.md" in prompt or "docs/" in prompt,
              "the arc42 markdown files under the doc directory are named as context")
        check("README.md" in prompt, "the README is named as context")
        check("baseline diff" in prompt, "the baseline diff bounds the change set")
        # the oracle reaches pi as its directory — pi picks the files
        check("on demand" in prompt and "requirements/" in prompt,
              "pi reads the oracle files it judges relevant from the requirements directory on demand")
        rc = stage3.main()
    finally:
        for c in reversed(ctxs):
            c.__exit__(None, None, None)
        _cwd.__exit__(None, None, None)
        runner.stop()
    check_eq(rc, 0, "the extraction stage completes")
    check(os.path.isfile(os.path.join(runner.workspace, "requirements",
                                      "derived.feature")),
          "the derived requirements are the delta implied by the issue text against that baseline")


def test_requirements_are_written_as_gherkin_files():
    """requirement-extraction.feature::Requirements are written as Gherkin files

    Given the extraction stage produced delta requirements
    When pi writes the requirements
    Then the requirements land as .feature files under the configured REQUIREMENTS_DIR
    And every changed file is valid, parseable Gherkin"""
    runner, fakegit = _runner()
    stage3 = stage_module("stage3_extract")
    fakepi = FakePi(runner.tmp)
    fakepi.spec(runner, reply="wrote them",
                write={"spec/thing.feature":
                       "Feature: thing\n\n  Scenario: written under the configured dir\n"
                       "    Then the file lands under the configured REQUIREMENTS_DIR\n"},
                usage={"input_tokens": 5, "output_tokens": 5})
    ctxs = [install_fake_git(fakegit), envpatch({"CW_REQUIREMENTS_DIR": "spec/"})]
    for c in ctxs:
        c.__enter__()
    try:
        _cwd = chdir(runner.workspace)
        _cwd.__enter__()
        rc = stage3.main()
    finally:
        for c in reversed(ctxs):
            c.__exit__(None, None, None)
        _cwd.__exit__(None, None, None)
        runner.stop()
    check_eq(rc, 0)
    check(os.path.isfile(os.path.join(runner.workspace, "spec", "thing.feature")),
          "the requirements land as .feature files under the configured REQUIREMENTS_DIR")
    from cwlib import gherkinx
    _features, errors, _skipped = gherkinx.parse_features(
        [os.path.join(runner.workspace, "spec", "thing.feature")])
    check(not errors, "every changed file is valid, parseable Gherkin (%r)" % (errors,))


def test_gherkin_structure_follows_the_canonical_keywords():
    """requirement-extraction.feature::Gherkin structure follows the canonical keywords

    Given a generated .feature file
    Then it uses the Feature, Scenario, Background and Scenario Outline keywords
    And its steps use Given, When, Then, And and But
    And tabular examples and doc-strings use the Gherkin table and quoted-string syntax"""
    from cwlib import gherkinx
    text = (
        "Feature: canonical\n"
        "\n"
        "  Background:\n"
        "    Given a context\n"
        "\n"
        "  Scenario: plain\n"
        "    Given a\n"
        "    When b\n"
        "    Then c\n"
        "    And d\n"
        "    But e\n"
        "\n"
        "  Scenario Outline: tabular\n"
        "    Given <x> input\n"
        "    Then <y> output\n"
        "    Examples:\n"
        "      | x | y  |\n"
        "      | 1 | a  |\n"
        "      | 2 | b  |\n"
        "\n"
        "  Scenario Outline: docstring\n    Then the doc-string holds:\n      \"\"\"\n      quoted content\n      \"\"\"\n")
    path = os.path.join(tempfile.mkdtemp(prefix="cw-canon-"), "canonical.feature")
    with open(path, "w", encoding="utf-8") as f:
        f.write(text)
    features, errors, skipped = gherkinx.parse_features([path])
    check(not errors, "the canonical structure (keywords, steps, tables, doc-strings) "
                      "parses cleanly (%r)" % (errors,))
    check(not skipped, "the official parser is present — the check is not skipped")
    bad = ("Feature: scratch\n\n  Scenario: unclosed\n"
           "    Then a doc-string:\n      \"\"\"\n"
           "      never closes\n")
    p2 = os.path.join(tempfile.mkdtemp(prefix="cw-canon-"), "bad.feature")
    with open(p2, "w", encoding="utf-8") as f:
        f.write(bad)
    _f, errors, _s = gherkinx.parse_features([p2])
    check(errors, "an unclosed doc-string is rejected by the official parser (%r)"
          % ([str(e) for e in errors],))


def test_generated_files_contain_only_parser_accepted_gherkin():
    """requirement-extraction.feature::Generated feature files contain only Gherkin the official parser accepts

    Given a model response that produced a feature file
    When the file is checked against the official Gherkin parser
    Then every line is a Gherkin keyword line or blank
    And no markdown, prose or scratchpad text is present"""
    from cwlib import gherkinx
    stage3 = stage_module("stage3_extract")
    runner, fakegit = _runner()
    bad = ("Feature: scratch\n\n  Scenario: the model scratch\n"
           "    Then a doc-string the model left unclosed:\n      \"\"\"\n"
           "      my thinking notes\n")
    with open(os.path.join(runner.workspace, "requirements", "scratch.feature"), "w") as f:
        f.write(bad)
    ctxs = [install_fake_git(fakegit)]
    for c in ctxs:
        c.__enter__()
    try:
        _cwd = chdir(runner.workspace)
        _cwd.__enter__()
        from cwlib import config as cx
        feedback, skipped = stage3.validate(cx.resolve_all())
    finally:
        for c in reversed(ctxs):
            c.__exit__(None, None, None)
        _cwd.__exit__(None, None, None)
        runner.stop()
    check(feedback and "scratch.feature" in feedback,
          "non-Gherkin content in a generated file is rejected by the stage's validation (%s)"
          % (feedback[:120] if feedback else None))



def test_a_failed_validation_feeds_the_verdict_back():
    """requirement-extraction.feature::A failed validation feeds the parser's verdict back into the next attempt

    Given a generated feature file the official parser rejected
    When the loop re-runs the model
    Then the next prompt carries the parser's complaint
    And the model repairs the file against that exact error"""
    runner, fakegit = _runner(prestate={"ISSUE_BODY": "add the thing"})
    stage3 = stage_module("stage3_extract")
    scripted = ScriptedPi(runner.tmp)
    # call 1: the model's file carries a prose line the parser rejects;
    # call 2: the model repairs the file against the exact complaint
    good = ("Feature: thing\n\n  Scenario: the thing works\n    Given the thing exists\n"
            "  Scenario: added\n    Then the thing is added\n")
    scripted.spec(runner, [
        {"exit": 0, "reply": "wrote it",
         "write": {"requirements/thing.feature":
                   good + "my scratchpad note\n"},
         "usage": {"input_tokens": 3, "output_tokens": 3}},
        {"exit": 0, "repair": True, "reply": "repaired",
         "write": {"requirements/thing.feature": good},
         "usage": {"input_tokens": 3, "output_tokens": 3}},
    ])
    capture = os.path.join(runner.tmp, "pi-capture.json")
    os.environ["CW_PI_CAPTURE"] = capture
    ctxs = [install_fake_git(fakegit)]
    for c in ctxs:
        c.__enter__()
    try:
        _cwd = chdir(runner.workspace)
        _cwd.__enter__()
        rc = stage3.main()
    finally:
        for c in reversed(ctxs):
            c.__exit__(None, None, None)
        _cwd.__exit__(None, None, None)
        runner.stop()
        os.environ.pop("CW_PI_CAPTURE", None)
    import json
    cap = json.load(open(capture))
    check_eq(cap["call"], 2, "the loop re-ran the model")
    check("scratch.feature" not in cap["prompt"] and ("line" in cap["prompt"]
          and "thing.feature" in cap["prompt"]),
          "the next prompt carries the parser's complaint (file and line)")
    check_eq(rc, 0, "the repaired file validates — the stage completes")
    from cwlib import gherkinx
    _f, errors, _s = gherkinx.parse_features(
        [os.path.join(runner.workspace, "requirements", "thing.feature")])
    check(not errors, "the model repaired the file against that exact error")


def test_a_pi_call_cut_off_at_its_time_cap_is_retried():
    """requirement-extraction.feature::A pi call cut off at its time cap is retried, not treated as a broken environment

    Given a reasoning model whose generation outlives the pi call cap
    When a stage runs the bounded generation loop
    Then the call is cut off at the cap and reports exit code 124
    And the stage does not fail on the grounds of a broken environment
    And the partial output is committed and judged like any other iteration
    And the loop retries the model within its bounded budget"""
    runner, fakegit = _runner(prestate={
        "ISSUE_BODY": "add the thing", "PI_TIMEOUT": "1",
    })
    stage3 = stage_module("stage3_extract")
    scripted = ScriptedPi(runner.tmp)
    good = ("Feature: thing\n\n  Scenario: the thing works\n    Given the thing exists\n"
            "  Scenario: added\n    Then the thing is added\n")
    scripted.spec(runner, [
        # the reasoning model outlives the 1-second cap: it lands partial
        # work before the call is cut off
        {"exit": 0, "reply": "(cut off mid-generation)",
         "write_before_sleep": True,
         "write": {"requirements/thing.feature":
                   "Feature: thing\n\n  Scenario: the thing works\n    Given the thing exists\n"},
         "sleep": 3,
         "usage": {"input_tokens": 9, "output_tokens": 9}},
        # the loop retries the model within its bounded budget; the retry
        # completes the delta
        {"exit": 0, "reply": "completed the delta",
         "write": {"requirements/thing.feature": good},
         "usage": {"input_tokens": 3, "output_tokens": 3}},
    ])
    ctxs = [install_fake_git(fakegit)]
    for c in ctxs:
        c.__enter__()
    try:
        _cwd = chdir(runner.workspace)
        _cwd.__enter__()
        rc = stage3.main()
    finally:
        for c in reversed(ctxs):
            c.__exit__(None, None, None)
        _cwd.__exit__(None, None, None)
        runner.stop()
    check_eq(rc, 0, "the stage does not fail on the grounds of a broken environment")
    reason = runner.read_state("STAGE_EXTRACT_REASON", "")
    check("broken" not in reason.lower(),
          "the cut-off call is not treated as a broken environment (%r)" % reason)
    check_eq(scripted.calls(), 2, "the loop retries the model within its bounded budget")
    check(len(fakegit.commits) >= 2,
          "the partial output is committed and judged like any other iteration (%d commits)"
          % len(fakegit.commits))


def test_a_first_time_run_without_a_requirements_dir():
    """requirement-extraction.feature::A first-time run without a requirements dir extracts the full requirements

    Given the target project has no requirements directory
    And the run is the first factory run on that project
    When the extraction stage runs
    Then pi derives the full requirement set from the project's current code, documentation and tests
    And a source the project does not have is skipped rather than failing the extraction
    And the requirements are written as .feature files that create the requirements directory"""
    runner, fakegit = _runner(files={
        # no requirements directory at all
        "README.md": "# greenfield target\n",
        "docs/02-04-architecture.md": "# architecture\n",
        "src/app.py": "print('hello')\n",
    })
    stage3 = stage_module("stage3_extract")
    fakepi = FakePi(runner.tmp)
    fakepi.spec(runner, reply="wrote the full requirement set",
                write={"requirements/hello.feature":
                       "Feature: hello\n\n  Scenario: the app greets\n    Then it prints hello\n"},
                usage={"input_tokens": 5, "output_tokens": 5})
    ctxs = [install_fake_git(fakegit)]
    for c in ctxs:
        c.__enter__()
    try:
        _cwd = chdir(runner.workspace)
        _cwd.__enter__()
        from cwlib import config as cx
        prompt, _at = stage3.build_prompt(cx.resolve_all())
        check("first-time run" in prompt and "FULL requirement set" in prompt,
              "pi derives the full requirement set from the project's current code, documentation and tests")
        check("skipped rather than failing" in prompt,
              "a source the project does not have is skipped rather than failing the extraction")
        rc = stage3.main()
    finally:
        for c in reversed(ctxs):
            c.__exit__(None, None, None)
        _cwd.__exit__(None, None, None)
        runner.stop()
    check_eq(rc, 0)
    check(os.path.isfile(os.path.join(runner.workspace, "requirements", "hello.feature")),
          "the requirements are written as .feature files that create the requirements directory")


def test_the_extraction_prompt_keeps_the_oracle_delta_sized():
    """requirement-extraction.feature::The extraction prompt keeps the oracle delta-sized and deduplicated

    Given the extraction stage assembles the pi call for the derivation
    When the call's instructions are read
    Then they direct the extractor to write no scenario for a requirement the oracle already covers — an issue that re-states what an existing scenario already says produces no new scenario for it, the delta being the gap only
    And they direct the extractor to match each scenario's specificity to the issue description — a scenario carries no detail it cannot trace to the issue's text or to an existing scenario it supersedes"""
    runner, fakegit = _runner()
    stage3 = stage_module("stage3_extract")
    ctxs = [install_fake_git(fakegit)]
    for c in ctxs:
        c.__enter__()
    try:
        _cwd = chdir(runner.workspace)
        _cwd.__enter__()
        from cwlib import config as cx
        prompt, _at = stage3.build_prompt(cx.resolve_all())
    finally:
        for c in reversed(ctxs):
            c.__exit__(None, None, None)
        _cwd.__exit__(None, None, None)
        runner.stop()
    check("write no scenario" in prompt and "already covers" in prompt,
          "no scenario for a requirement the oracle already covers — the delta is the gap only")
    check("match each scenario's specificity" in prompt.lower().replace("\n", " ")
          or "specificity" in prompt,
          "each scenario's specificity is matched to the issue description")
    check("no detail it cannot trace" in prompt,
          "a scenario carries no detail it cannot trace to the issue's text or a superseded scenario")


def test_an_empty_issue_body_does_not_produce_invented_requirements():
    """requirement-extraction.feature::An empty issue body does not produce invented requirements

    Given the issue body is empty
    When the extraction stage builds the prompt and runs pi
    Then the prompt tells pi the body is empty and to derive nothing from it
    And the stage records no delta (the factory reports and stops cleanly)"""
    runner, fakegit = _runner(prestate={"ISSUE_BODY": ""})
    stage3 = stage_module("stage3_extract")
    fakepi = FakePi(runner.tmp)
    # the model sees the empty body and the oracle, and answers NO DELTA
    fakepi.spec(runner, reply="NO DELTA", usage={"input_tokens": 1, "output_tokens": 1})
    ctxs = [install_fake_git(fakegit)]
    for c in ctxs:
        c.__enter__()
    try:
        _cwd = chdir(runner.workspace)
        _cwd.__enter__()
        from cwlib import config as cx
        prompt, _at = stage3.build_prompt(cx.resolve_all())
        rc = stage3.main()
    finally:
        for c in reversed(ctxs):
            c.__exit__(None, None, None)
        _cwd.__exit__(None, None, None)
        runner.stop()
    check("(the issue body is empty)" in prompt,
          "the prompt tells pi the body is empty and to derive nothing from it")
    check_eq(rc, 0, "no delta — the factory reports and stops cleanly")
    check_eq(runner.read_state("NO_DELTA"), "true",
             "the stage records no delta requirements")


def test_an_issue_body_with_existing_requirements_does_not_produce_invented_requirements():
    """requirement-extraction.feature::An issue body with already existing requirements does not produce invented requirements

    Given the issue body asks for something the requirements oracle already covers
    When the extraction stage runs
    Then pi places no new scenario for the already covered behaviour
    And the run records no delta rather than duplicating the existing scenario"""
    runner, fakegit = _runner()
    stage3 = stage_module("stage3_extract")
    fakepi = FakePi(runner.tmp)
    # the model finds the behaviour already in the oracle and answers NO DELTA
    fakepi.spec(runner, reply="NO DELTA — the requirement already exists",
                usage={"input_tokens": 5, "output_tokens": 5})
    ctxs = [install_fake_git(fakegit)]
    for c in ctxs:
        c.__enter__()
    try:
        with chdir(runner.workspace):
            rc = stage3.main()
    finally:
        for c in reversed(ctxs):
            c.__exit__(None, None, None)
        runner.stop()
    check_eq(rc, 0)
    check_eq(runner.read_state("NO_DELTA"), "true",
             "the run records no delta rather than duplicating the existing scenario")


def test_re_running_extraction_on_unchanged_input_is_idempotent():
    """requirement-extraction.feature::Re-running extraction on unchanged input is idempotent

    Given a previous run already extracted the requirements for the issue's delta
    And the run's input (the project tree and the issue) is unchanged
    When the extraction stage runs again
    Then the re-run produces no new delta and no duplicated scenarios
    And the requirements tree is left as the previous run left it"""
    runner, fakegit = _runner()
    stage3 = stage_module("stage3_extract")
    fakepi = FakePi(runner.tmp)
    fakepi.spec(runner, reply="NO DELTA — unchanged input, the oracle already "
                               "carries the delta",
                usage={"input_tokens": 5, "output_tokens": 5})
    before = dict(fakegit.commits)
    ctxs = [install_fake_git(fakegit)]
    for c in ctxs:
        c.__enter__()
    try:
        with chdir(runner.workspace):
            rc = stage3.main()
    finally:
        for c in reversed(ctxs):
            c.__exit__(None, None, None)
        runner.stop()
    check_eq(rc, 0)
    check(fakegit.commits == before,
          "the re-run commits nothing — the tree is as the previous run left it")
    check_eq(runner.read_state("NO_DELTA"), "true")


def test_the_extraction_prompt_names_the_oracle_directory():
    """requirement-extraction.feature::The extraction prompt names the oracle directory; pi picks the relevant files

    Given the extraction stage builds its prompt
    When the prompt is rendered
    Then the prompt names the oracle directory (requirements/) as the source of the run's own requirements
    And the prompt tells pi to pick the relevant files itself, reading them on demand rather than receiving the whole tree"""
    runner, fakegit = _runner()
    stage3 = stage_module("stage3_extract")
    from cwlib import config as cx
    prompt, at_files = stage3.build_prompt(cx.resolve_all())
    runner.stop()
    check("requirements/" in prompt,
          "the prompt names the oracle directory as the source of the run's own requirements")
    check(("pick" in prompt or "choose" in prompt or "relevant" in prompt)
          and ("on demand" in prompt or "read" in prompt),
          "the prompt tells pi to pick the relevant files itself, on demand")
    check(not any(os.path.isdir(os.path.join(runner.workspace, a))
                  for a in at_files),
          "pi is not handed the whole tree")


def test_extraction_places_the_delta_by_topic():
    """requirement-extraction.feature::Extraction places the delta by topic

    Given the run's delta touches a topic the oracle already has a file for
    When the extraction stage places the new scenario
    Then the scenario lands in the topic's existing feature file
    And a new topic gets its own file named for the topic"""
    runner, fakegit = _runner()
    stage3 = stage_module("stage3_extract")
    from cwlib import config as cx
    prompt, _at = stage3.build_prompt(cx.resolve_all())
    check("topic" in prompt, "the prompt places the delta by topic")
    fakepi = FakePi(runner.tmp)
    # the delta extends the existing topic file rather than inventing a new one
    fakepi.spec(runner, reply="placed the delta in the thing topic",
                write={"requirements/thing.feature":
                       ORACLE_A + "\n  Scenario: the thing is configured\n"},
                usage={"input_tokens": 5, "output_tokens": 5})
    ctxs = [install_fake_git(fakegit)]
    for c in ctxs:
        c.__enter__()
    try:
        with chdir(runner.workspace):
            rc = stage3.main()
    finally:
        for c in reversed(ctxs):
            c.__exit__(None, None, None)
        runner.stop()
    check_eq(rc, 0)
    tree = os.listdir(os.path.join(runner.workspace, "requirements"))
    check_eq(sorted(tree), ["thing.feature"],
             "the scenario landed in the topic's existing feature file (%r)" % tree)


def test_the_documented_oracle_counts_match_the_requirements_tree():
    """requirement-extraction.feature::The documented oracle counts match the requirements tree

    Given the README and the arc42 introduction document the oracle's size
    When the documented counts are read
    Then the documented feature-file count equals the requirements tree's file count
    And the documented scenario count equals the tree's parsed scenario count"""
    import re as _re
    import _index
    from _text import ORACLE_DIR
    scenarios, files_count, _skipped = _index.discover_scenarios()
    tree_files = sorted(f for f in os.listdir(ORACLE_DIR) if f.endswith(".feature"))
    readme_text = readme()
    intro = read_rel("docs/01-introduction.md")
    for text, label in ((readme_text, "the README"), (intro, "the arc42 introduction")):
        m = _re.search(r"\*\*(\d+) feature files\*\* holding \*\*(\d+) scenarios\*\*",
                       text)
        check(m, "%s documents the oracle's size" % label)
        check_eq(int(m.group(1)), files_count,
                 "%s: the documented file count matches the tree" % label)
        check_eq(int(m.group(2)), len(scenarios),
                 "%s: the documented scenario count matches the tree" % label)


def test_an_empty_model_response_does_not_consume_the_loop_budget():
    """requirement-extraction.feature::An empty model response does not consume the loop budget

    Given the model returns an empty response on the first attempt
    When the extraction stage retries the same iteration
    Then the empty response does not count against the iteration cap
    And the bounded retry tolerance still fails the stage where the model keeps returning empty"""
    runner, fakegit = _runner(prestate={"MAX_LOOPS": "1"})
    stage3 = stage_module("stage3_extract")
    scripted = ScriptedPi(runner.tmp)
    scripted.spec(runner, [
        # the first attempt returns nothing — it must not consume the cap
        {"exit": 0, "reply": "", "usage": {"input_tokens": 1, "output_tokens": 0}},
        # the retry of the same iteration delivers the delta
        {"exit": 0, "reply": "delta extracted",
         "write": {"requirements/thing.feature":
                    ORACLE_A + "\n  Scenario: the thing is configured\n"},
         "usage": {"input_tokens": 5, "output_tokens": 5}},
    ])
    ctxs = [install_fake_git(fakegit)]
    for c in ctxs:
        c.__enter__()
    try:
        with chdir(runner.workspace):
            rc = stage3.main()
    finally:
        for c in reversed(ctxs):
            c.__exit__(None, None, None)
        runner.stop()
    check_eq(rc, 0, "the empty response was retried within the iteration, not counted against the cap of 1")
    # the tolerance is bounded: a model that keeps returning empty fails the stage
    runner2, fakegit2 = _runner(prestate={"MAX_LOOPS": "5"})
    stage3b = stage_module("stage3_extract")
    scripted2 = ScriptedPi(runner2.tmp)
    scripted2.spec(runner2, [{"exit": 0, "reply": "",
                               "usage": {"input_tokens": 1, "output_tokens": 0}}])
    ctxs = [install_fake_git(fakegit2)]
    for c in ctxs:
        c.__enter__()
    try:
        with chdir(runner2.workspace):
            rc = stage3b.main()
    finally:
        for c in reversed(ctxs):
            c.__exit__(None, None, None)
        runner2.stop()
    check(rc != 0, "the bounded retry tolerance fails the stage where the model keeps returning empty")
    check("empty" in runner2.read_state("STAGE_EXTRACT_REASON", ""),
          "the failure names the empty responses")


def test_an_extraction_with_no_working_tree_changes_commits_nothing():
    """requirement-extraction.feature::An extraction with no working-tree changes commits nothing

    Given the extraction stage's commit is reached
    And the working tree is clean
    When the extraction stage commits its delta
    Then the stage skips the empty commit instead of failing"""
    runner, fakegit = _runner()
    import cwlib.gitx as gitx
    ctx = install_fake_git(fakegit)
    ctx.__enter__()
    try:
        committed = gitx.commit_if_dirty(
            os.environ.get("GITHUB_WORKSPACE"),
            "code-weaver: extraction for issue 7",
            identity="extract")
    finally:
        ctx.__exit__(None, None, None)
        runner.stop()
    check_eq(committed, False,
             "a clean tree is a skip, not a failure")
    work = [c for sha, c in fakegit.commits.items()
            if c["message"] != "baseline"]
    check_eq(work, [],
             "no empty commit is recorded (%r)" % (work,))
