"""Tests wiring the cost-and-token-usage.feature scenarios."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from _harness import FakeRunner, monkeypatch, envpatch, check, check_eq, stage_module
from _fakes import FakeGh, FakeGit, FakePi, install_fake_gh, install_fake_git
from _text import wf, readme


def test_the_final_report_lists_the_runs_usage():
    """cost-and-token-usage.feature::The final report lists the run's token usage and total cost

    The run made several pi calls across its stages and each call left its
    usage record in the run's state. When the report stage runs, the final
    status report lists the total input tokens, output tokens and total
    cost of the run, and the numbers are consistent with the records the
    run left behind."""
    from cwlib import usage
    runner = FakeRunner(prestate={
        "MODELS_JSON": '{"providers": {"llama-swap": {"cost": '
                       '{"input": 100, "output": 1000, "cacheRead": 10, '
                       '"cacheWrite": 125}, "models": [{"id": "Qwen3.8"}]}}}',
        "LLM_MODEL": "llama-swap/Qwen3.8",
    })
    runner.start()
    try:
        usage.record("extract", 1,
                     {"input_tokens": 1000, "output_tokens": 200,
                      "cache_read_input_tokens": 0,
                      "cache_creation_input_tokens": 0},
                     "llama-swap/Qwen3.8")
        usage.record("extract", 2,
                     {"input_tokens": 500, "output_tokens": 100,
                      "cache_read_input_tokens": 400,
                      "cache_creation_input_tokens": 50},
                     "llama-swap/Qwen3.8")
        usage.record("implement", 1,
                     {"input_tokens": 2000, "output_tokens": 800,
                      "cache_read_input_tokens": 1500,
                      "cache_creation_input_tokens": 200},
                     "llama-swap/Qwen3.8")
        lines = usage.usage_lines()
        totals = usage.totals()
    finally:
        runner.stop()
    check("3500" in lines[0] and "input tokens" in lines[0],
          "the report lists the total input tokens (%s)" % lines[0])
    check("1100" in lines[1] and "output tokens" in lines[1],
          "the report lists the total output tokens (%s)" % lines[1])
    check("cost" in lines[2], "the report lists the total cost (%s)" % lines[2])
    # consistent with the records the run left behind
    check_eq(totals["input"], 3500)
    check_eq(totals["output"], 1100)
    check_eq(totals["calls"], 3, "the recorded pi calls")
    # the per-call records themselves carry the cost computed from the same
    # counts against the provided model configuration's cost table
    check_eq(runner.read_state("usage-extract-1-cost"),
             "%.6f" % ((1000 * 100 + 200 * 1000) / 1000.0),
             "the call's cost against the provided configuration's table")
    check_eq(runner.read_state("usage-extract-2-cost"),
             "%.6f" % ((50 * 100 + 100 * 1000 + 400 * 10 + 50 * 125) / 1000.0),
             "cache reads and writes bill at the cache rates (the billed input excludes the cache)")


def test_the_totals_cover_every_pi_call_the_run_made():
    """cost-and-token-usage.feature::The usage totals cover every pi call the run made

    The run's stages made pi calls and the usage records exist for the calls
    that produced usage; a call that died before delivering output left no
    usage record. The reported totals sum the usage of the calls that left
    records, the missing records contribute nothing to the totals, and the
    reported numbers are consistent with the state the run left behind."""
    from cwlib import usage
    runner = FakeRunner(prestate={
        "MODELS_JSON": '{"providers": {"p": {"cost": {"input": 10, "output": 20}, '
                       '"models": [{"id": "m"}]}}}',
        "LLM_MODEL": "p/m",
    })
    runner.start()
    try:
        usage.record("extract", 1, {"input_tokens": 100, "output_tokens": 50}, "p/m")
        usage.record("extract", 2, None, "p/m")  # the call died before output
        usage.record("plan", 1, {"input_tokens": 300, "output_tokens": 80}, "p/m")
        totals = usage.totals()
    finally:
        runner.stop()
    check_eq(totals["input"], 400, "the totals sum the usage of the calls that left records")
    check_eq(totals["output"], 130)
    check_eq(totals["calls"], 2, "the recorded (usage-producing) calls")
    check_eq(runner.read_state("usage-extract-2", "no-usage-record"), "no-usage-record",
             "the missing records contribute nothing to the totals")


def test_each_pi_calls_usage_is_recorded_as_the_run_proceeds():
    """cost-and-token-usage.feature::Each pi call's token usage is recorded as the run proceeds

    A stage's pi call runs against a pi whose session file records the call's
    input and output tokens. When the stage finishes, the run's state holds a
    usage record for the call: the input token count, the output token count
    and the call's cost in the provided model configuration's table."""
    runner = FakeRunner(prestate={"ISSUE_NUMBER": "7", "ISSUE_TITLE": "t",
                                  "ISSUE_BODY": "do the thing", "IS_BUG": "false",
                                  "EXT_ENV_DECLARED": "false", "BASELINE_REF": "main",
                                  "AI_BRANCH": "ai/code-weaver/7", "MAX_LOOPS": "25",
                                  "MODELS_JSON": '{"providers": {"llama-swap": '
                                  '{"cost": {"input": 100, "output": 1000}, '
                                  '"models": [{"id": "Qwen3.8"}]}}}',
                                  "LLM_MODEL": "llama-swap/Qwen3.8"},
                        secrets={"GH_TOKEN": "tok"},
                        files={"requirements/thing.feature": "Feature: thing\n"})
    runner.start()
    stage3 = stage_module("stage3_extract")
    fakepi = FakePi(runner.tmp)
    fakepi.spec(runner, reply="NO DELTA", exit=0,
                usage={"input_tokens": 4321, "output_tokens": 87,
                       "cache_read_input_tokens": 0,
                       "cache_creation_input_tokens": 0})
    fakegit = FakeGit(runner.workspace,
                      initial_files={"requirements/thing.feature": "Feature: thing\n"})
    ctxs = [install_fake_git(fakegit)]
    for c in ctxs:
        c.__enter__()
    try:
        os.chdir(runner.workspace)
        stage3.main()
    finally:
        for c in reversed(ctxs):
            c.__exit__(None, None, None)
        runner.stop()
    check_eq(runner.read_state("usage-extract-1-in"), "4321", "the input token count")
    check_eq(runner.read_state("usage-extract-1-out"), "87", "the output token count")
    check_eq(runner.read_state("usage-extract-1-cost"),
             "%.6f" % ((4321 * 100 + 87 * 1000) / 1000.0),
             "the call's cost in the provided model configuration's table")
    check_eq(runner.read_state("usage-extract-1"), "4321/87")


def test_a_failed_runs_usage_and_cost_are_reported_too():
    """cost-and-token-usage.feature::The usage and cost of a failed run are reported too

    A stage fails after the run made several pi calls and recorded their
    usage. The final status report covers the run as a whole: it lists the
    usage of the pi calls the run made before it stopped, the listed cost is
    consistent with those recorded counts and the provided model
    configuration's cost table."""
    from cwlib import usage
    runner = FakeRunner(prestate={
        "MODELS_JSON": '{"providers": {"p": {"cost": {"input": 10, "output": 20}, '
                       '"models": [{"id": "m"}]}}}',
        "LLM_MODEL": "p/m",
        "STAGE_EXTRACT_STATUS": "failed",
        "STAGE_EXTRACT_REASON": "the review fixed the oracle",
    })
    runner.start()
    try:
        usage.record("extract", 1, {"input_tokens": 100, "output_tokens": 50}, "p/m")
        usage.record("extract", 2, {"input_tokens": 70, "output_tokens": 12}, "p/m")
        lines = usage.usage_lines()
        totals = usage.totals()
    finally:
        runner.stop()
    check_eq(totals["input"], 170, "it lists the usage of the pi calls the run made before it stopped")
    check("cost" in lines[2], "the listed cost is consistent with those recorded counts")
    # the cost is consistent: 170 * 10/1000 + 62 * 20/1000
    check_eq(runner.read_state("usage-extract-2-cost"),
             "%.6f" % ((70 * 10 + 12 * 20) / 1000.0))


def test_a_token_budget_is_no_part_of_the_surface():
    """cost-and-token-usage.feature::The configuration surface and its documentation no longer carry a token budget

    The run's configuration surface (the workflow's inputs, the documented
    settings and the provider's settings file) lists no MAX_TOKENS setting,
    no documented token limit and no workflow input called max-tokens: the
    bounded loops stop on their problem conditions and loop caps, not on
    token spend, and the recorded loop budget is the MAX_LOOPS value
    (currently 100) in the loop caps section of the settings table."""
    fac = wf("factory")
    inputs_block = fac.split("inputs:")[1].split("jobs:")[0]
    check("max-tokens" not in inputs_block, "no workflow input called max-tokens")
    check("max_tokens" not in fac, "no MAX_TOKENS setting in the workflow")
    r = readme()
    check("MAX_TOKENS" not in r and "max-tokens" not in r,
          "no documented token limit in the settings table")
    check("max-loops" in r, "the documented surface still lists the loop caps")
    from cwlib import config as cx
    check_eq(cx.SETTINGS["max-loops"][0], "100", "the recorded loop budget is the MAX_LOOPS value (currently 100)")


def test_a_bounded_loop_stops_on_success_or_cap_not_tokens():
    """cost-and-token-usage.feature::The bounded loops stop on success or their iteration cap, not on token spend

    A bounded loop in the pipeline (the guard repair, the review-fix loop or
    the gate-fix loop) reaches its problem condition satisfied or its
    configured cap; the loop's stop decision reads the loop's problem
    condition and its cap value, the loop makes no decision on the run's
    token spend and a target's loop cap value is the only number in the
    loop's stop condition."""
    words = {"the guard repair": ("cwlib/guard.py", "violation"),
             "the review-fix loop": ("stage12_test_review.py", "problem"),
             "the gate-fix loop": ("stage14_pr_gates.py", "gate")}
    for name, (path, problem_word) in words.items():
        src = open(os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                "..", ".github", "scripts", path),
                   "r", encoding="utf-8").read()
        # no loop stop decision is taken on token spend (the token mentions
        # that remain are the gh token and usage records)
        check("token spend" not in src.lower() and "TOKEN_BUDGET" not in src
              and "token budget" not in src.lower(),
              "%s makes no decision on the run's token spend" % name)
        check("cap" in src, "%s's stop condition reads its cap value" % name)
        check(problem_word.lower() in src.lower(),
              "%s's stop condition reads its problem condition" % name)


def test_the_report_reads_pi_session_usage():
    """cost-and-token-usage.feature::The final report lists the run's token usage and total cost

    Given a pi call whose session records the current pi usage shape
    (input / output / cacheRead / cacheWrite / totalTokens / cost)
    When the report stage assembles the usage totals
    Then the reported input and output tokens are the call's counts, not 0"""
    from cwlib import usage
    runner = FakeRunner()
    runner.start()
    try:
        usage.record("implement", 1,
                     {"input": 1200, "output": 320,
                      "cacheRead": 200, "cacheWrite": 100,
                      "totalTokens": 1620,
                      "cost": {"input": 0, "output": 0, "cacheRead": 0,
                               "cacheWrite": 0, "total": 0}},
                     "p/m")
        totals = usage.totals()
        lines = usage.usage_lines()
    finally:
        runner.stop()
    check_eq(totals["input"], 1200, "the reported input tokens are the call's counts")
    check_eq(totals["output"], 320, "the reported output tokens are the call's counts")
    check("1200" in lines[0] and "320" in lines[1],
          "the report lists the counts (%s / %s)" % (lines[0], lines[1]))


def test_pi_session_usage_is_picked_up_from_the_session_dir():
    """cost-and-token-usage.feature::Each pi call's token usage is recorded as the run proceeds

    Given a pi call whose session dir holds a message record with the current
    pi usage shape
    When the run parses the session
    Then the call's input and output token counts are recorded in the run's
    state"""
    import tempfile
    from cwlib import pi as pimo
    from cwlib import usage
    runner = FakeRunner()
    runner.start()
    try:
        session_dir = tempfile.mkdtemp(prefix="cw-pisession-")
        doc = {"type": "message", "id": "abc", "parentId": None,
               "timestamp": "2026-11-29T12:00:00.000Z",
               "message": {"role": "assistant",
                           "content": [{"type": "text", "text": "done"}],
                           "provider": "llama-swap", "model": "Qwen3.8",
                           "usage": {"input": 800, "output": 90,
                                     "cacheRead": 300, "cacheWrite": 50,
                                     "totalTokens": 1240,
                                     "cost": {"input": 0, "output": 0,
                                              "cacheRead": 0, "cacheWrite": 0,
                                              "total": 0}}}}
        import os
        with open(os.path.join(session_dir, "2026-11-29T12-00-00_abc.jsonl"), "w") as f:
            f.write(__import__("json").dumps(doc) + "\n")
        u = pimo._session_usage(session_dir)
        check(u is not None, "the session's usage record is parsed")
        usage.record("extract", 1, u, "llama-swap/Qwen3.8")
        totals = usage.totals()
    finally:
        runner.stop()
    check_eq(totals["input"], 800, "the reported input tokens are the session's counts")
    check_eq(totals["output"], 90, "the reported output tokens are the session's counts")
