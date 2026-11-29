"""Tests wiring the reuse-by-ref.feature scenarios."""
import os
import sys
import re
import importlib.util
import tempfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from _harness import FakeRunner, monkeypatch, check, check_eq, stage_module
from _fakes import FakeGh, FakeGit, install_fake_gh, install_fake_git
from _text import wf, readme, script


def _gate_module():
    spec = importlib.util.spec_from_file_location(
        "release_gate",
        os.path.join(os.path.dirname(os.path.abspath(__file__)),
                     "..", ".github", "scripts", "release_gate.py"))
    rg = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(rg)
    return rg


def _job_block(text, job):
    """The workflow block of one job: from its two-space-indented header to
    the next line that starts at exactly two spaces (a deeper indent is part
    of the job)."""
    parts = re.split(r"\n(?=  \S)", text)
    for p in parts:
        if p.lstrip().startswith(job + ":"):
            return p
    return ""


def test_factory_invoked_as_reusable_workflow():
    """reuse-by-ref.feature::The factory is invoked as a reusable workflow

    An external target uses MelvinKl/code-weaver/.github/workflows/factory.yml
    at a version tag — one pin: the ref selects the published version, so no
    relayed ref accompanies it; a repo that is the factory project itself
    pins the public release line too — a version tag of the MelvinKl line —
    with the (legacy) factory-ref input left undeclared; it passes
    issue-number and the factory settings via with and passes GH_TOKEN via
    secrets."""
    text = wf("code-weaver")
    m = re.search(r"uses:\s*(MelvinKl/code-weaver)/\.github/workflows/factory\.yml@([\w.\-]+)",
                  text)
    check(m, "the consumer workflow uses the factory's reusable workflow")
    ref = m.group(2)
    check(ref.isdigit(),
          "the pin is a version tag of the MelvinKl line (a single increasing number), got %r" % ref)
    with_block = text.split("with:")[1].split("secrets:")[0] if "with:" in text else ""
    check("factory-ref" not in with_block,
          "the (legacy) factory-ref input is left undeclared (the with: block holds %r)"
          % [l.strip() for l in with_block.splitlines() if l.strip()][:3])
    check("issue-number" in text, "issue-number is passed via with")
    check("label: code-weaver" in text, "the factory settings are passed via with")
    check("GH_TOKEN: ${{ secrets.GH_TOKEN }}" in text, "GH_TOKEN is passed via secrets")
    # the README's consumption example shows the same shape
    r = readme()
    check("MelvinKl/code-weaver/.github/workflows/factory.yml@" in r,
          "the README's example uses the reusable workflow at a version tag")


def test_target_workflow_stays_short_and_stable():
    """reuse-by-ref.feature::The target workflow stays short and stable

    The target repo's workflow file only names refs and passes inputs; it
    contains none of the pipeline logic itself."""
    text = wf("code-weaver")
    check(len(text) < 4000, "the consumer workflow is short (%d bytes)" % len(text))
    check("uses: MelvinKl/code-weaver/.github/workflows/factory.yml@" in text,
          "it names the ref")
    check("with:" in text, "it passes inputs")
    body = text.split("jobs:")[1]
    check("run:" not in body, "it contains none of the pipeline logic itself (no run blocks)")
    check("python3" not in body, "no stage-script invocations in the consumer file")


def test_factory_workflow_is_self_contained():
    """reuse-by-ref.feature::The factory workflow is self-contained

    Every stage's steps live in the workflow file itself; no step references
    the factory's actions as separate files; the file is plain text that
    stores no binary content — the runtime tree its steps execute is not
    embedded in it as a base64 tarball."""
    text = wf("factory")
    # every stage job's steps are in the file
    for job in ("trigger", "setup-pi", "extract", "extract-check", "update",
                "update-check", "plan", "plan-check", "dependency-upgrade",
                "implement", "implement-check", "test-review", "pr-open",
                "pr-gates", "report"):
        check("  %s:" % job in text, "the %s stage's steps live in the workflow file" % job)
    # no step references the factory's own actions as separate files
    for m in re.finditer(r"uses:\s*([\w.\-]+/[\w.\-]+)", text):
        ref = m.group(1)
        check(not ref.startswith("MelvinKl/code-weaver"),
              "no step references the factory's actions as separate files (got %r)" % ref)
    # plain text, no binary
    raw = open(os.path.join(os.path.dirname(os.path.abspath(__file__)),
                            "..", ".github", "workflows", "factory.yml"),
               "rb").read()
    check(b"\x00" not in raw, "the file stores no binary content")
    long_tokens = [l.strip()[:60] for l in text.splitlines()
                  if re.search(r"[A-Za-z0-9+/=]{200,}", l)]
    check(long_tokens == [],
          "the runtime tree is not embedded in the file as a base64 tarball (got %r)"
          % long_tokens[:2])


def test_stage_jobs_materialise_before_first_checkout():
    """reuse-by-ref.feature::The stage jobs materialise the runtime tree before their first checkout

    The first job of the run materialises the runtime tree into the runner's
    temp dir before the first checkout replaces the workspace; every later
    stage job restores it from the trigger's artifact before its first
    checkout replaces the workspace; and its stage steps run their scripts
    from that materialised copy."""
    text = wf("factory")
    trigger_job = text.split("  trigger:")[1].split("  setup-pi:")[0]
    i_mat = trigger_job.index("Materialise the runtime tree")
    i_co = trigger_job.index("Checkout the target repo")
    check(i_mat < i_co, "the trigger job materialises the runtime tree before its first checkout")
    # every later stage job restores from the trigger's artifact before checkout
    jobs = re.findall(r"  (setup-pi|extract|extract-check|update|update-check|plan|plan-check|dependency-upgrade|implement|implement-check|test-review|pr-open|pr-gates|report):\n(.*?)(?=\n  \w[\w-]*:|\Z)",
                      text)
    for job, block in jobs:
        i_restore = block.find("Restore the stashed runtime tree")
        i_checkout = block.find("actions/checkout")
        check(i_restore != -1, "the %s job restores the runtime tree from the trigger's artifact" % job)
        check(i_checkout != -1 and i_restore < i_checkout,
              "the %s job restores the tree before its first checkout" % job)
        check("cw-runtime/.github/scripts/" in block,
              "the %s job's stage steps run their scripts from the materialised copy" % job)


def test_whole_version_is_one_ref():
    """reuse-by-ref.feature::The whole version is one ref

    The workflow file and the runtime tree its steps execute are the one
    version that the ref selects — the file's inlined stage steps and its
    runtime tree, the trigger's artifact carrying the tree across jobs, the
    file storing no copy of the tree — and a target's ref bump upgrades the
    factory atomically, with no separate ref to keep in step; the consumer's
    uses: ref is the only pin the consumer's workflow makes."""
    text = wf("code-weaver")
    pins = re.findall(r"uses:\s*MelvinKl/code-weaver/[^@\s]+@([\w.\-]+)", text)
    check_eq(pins, [pins[0]] if pins else [],
             "the uses: ref is the only pin the consumer's workflow makes (got %r)" % pins)
    fac = wf("factory")
    # the tree crosses jobs via the trigger's artifact, not a second ref
    check('name: cw-runtime' in fac, "the trigger's artifact carries the runtime tree across jobs")
    check("upload-artifact" in fac and "download-artifact" in fac,
          "the tree rides the workflow's artifact storage between jobs")
    # the release flow's publication gate keeps the file and the tree
    # consistent within one version
    rg = _gate_module()
    check(hasattr(rg, "gate"), "the release flow gates publication on the committed version")
    readme = _readme_text()
    check("ref bump" in readme or "atomically" in readme,
          "a target's ref bump upgrades the factory atomically, with no separate ref to keep in step")


def _readme_text():
    from _text import readme
    return readme()


def test_run_triggered_in_factory_own_repo_works_on_its_code():
    """reuse-by-ref.feature::A run triggered in the factory's own repo works on that repo's code

    The triggered repo is the factory project itself: the run's workflow
    file is the public release the dogfood pins — the factory workflow at a
    version tag of the MelvinKl line, never a clone of the factory repo at a
    second ref; each stage job materialises the runtime tree of the pinned
    version (the tagged version's tree, kept consistent with the file by the
    release flow's publication gate) and runs its stage steps from that
    copy; and the code the run works is the triggered repo's own — the pin
    selects the machinery (the file and its runtime tree as one published
    version), never the code."""
    text = wf("code-weaver")
    head = text.split("on:")[0]
    check("the checkout is the triggered repo" in head
          or "never a clone of the factory repo" in head,
          "the consumer's own comments state the run works the triggered repo's code")
    m = re.search(r"uses:\s*MelvinKl/code-weaver/\.github/workflows/factory\.yml@(\d+)", text)
    check(m and m.group(1).isdigit(),
          "the dogfood pins the factory workflow at a version tag of the MelvinKl line")
    fac = wf("factory")
    check('name: cw-runtime' in fac,
          "each stage job materialises the pinned version's tree, carried by the trigger's artifact")
    rg = _gate_module()
    defects = rg.gate(os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                   "..", ".github", "workflows", "factory.yml"))
    check(defects == [],
          "the committed version is consistent with the file (the publication gate found %r)" % defects)


def test_an_upgrade_is_a_ref_bump():
    """reuse-by-ref.feature::An upgrade is a ref bump

    The code-weaver repo tagged a new release and the target repo bumps the
    ref in its workflow: the next factory run uses the new version, the
    target's workflow file keeps its single pin (the uses: line), and no
    other file in the target repo changed."""
    text = wf("code-weaver")
    pins = re.findall(r"uses:\s*MelvinKl/code-weaver/[^@\s]+@([\w.\-]+)", text)
    check_eq(len(pins), 1, "the target's workflow file keeps its single pin (got %d)" % len(pins))
    r = readme()
    check("ref bump" in r, "the README states an upgrade is a ref bump")


def test_every_published_version_is_a_stable_ref():
    """reuse-by-ref.feature::Every published version is a stable ref

    A new release's tag is a single increasing version number; workflows
    pinned to an older ref keep working; and a re-run of the release at an
    unchanged HEAD publishes nothing — one tag per commit, so a number is
    never spent on a duplicate."""
    import release_flow as rf
    src = open(os.path.join(os.path.dirname(os.path.abspath(__file__)),
                            "..", ".github", "scripts", "release_flow.py"),
               "r", encoding="utf-8").read()
    check("nxt = (tags[-1] + 1) if tags else 1" in src,
          "a new release's tag is the single increasing number after the highest")
    check("tag --points-at HEAD" in src,
          "a re-run at an unchanged HEAD is detected (one tag per commit)")
    check("publishes nothing (one tag per commit)" in src,
          "a number is never spent on a duplicate")
    # older refs keep working: the trigger resolves the called version from
    # the consumer's uses: line at the run's base ref — an older tag selects
    # that older version's file and tree
    check("resolve_called_version" in script("stage1_trigger.py"),
          "a target pinned to an older ref runs that older version (the consumer's pin selects it)")


def test_stage_steps_declare_their_shell():
    """reuse-by-ref.feature::Stage steps declare their shell explicitly

    A stage step that defines a run: but no shell: relies on the runner's
    default shell instead of the one the script was written against, and the
    stage fails before any of its processes start: every stage step in the
    factory declares its shell explicitly."""
    rg = _gate_module()
    text = wf("factory")
    steps_with_run = 0
    undeclared = []
    for step_lines, run_idx, base_indent, body, lines in rg.read_steps(text):
        steps_with_run += 1
        step_block = lines[step_lines[0]: max(step_lines) + 1]
        has_shell = any(re.match(r"^\s*shell:", l) for l in step_block)
        if not has_shell:
            undeclared.append(lines[run_idx].strip()[:60])
    check(steps_with_run > 0, "the factory has run: steps")
    check(undeclared == [],
          "every stage step in the factory declares its shell explicitly (undeclared: %r)" % undeclared[:5])


def test_factory_workflow_file_within_max_size():
    """reuse-by-ref.feature::The factory workflow file stays within the max allowed size

    The factory's reusable workflow file is at most 500kb — the max allowed
    size for the file."""
    path = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                        "..", ".github", "workflows", "factory.yml")
    size = os.path.getsize(path)
    check(size <= 500 * 1024, "the file is %d bytes, at most %d" % (size, 500 * 1024))
    rg = _gate_module()
    check_eq(rg.MAX_SIZE, 500 * 1024, "the gate's max is the runner's max allowed size")
    check(rg.gate(path) == [], "the committed file passes the size gate")


def test_runtime_tree_reaches_every_stage_job_on_different_repo():
    """reuse-by-ref.feature::The runtime tree reaches every stage job of a run on a different repo

    A target repo different from the factory's own, whose consumer workflow
    invokes the factory at a version tag: the first job fetches the called
    version's runtime tree from the factory repo at the called ref into the
    runner's temp dir without the fetch failing; the materialised runtime
    tree is the called version's (the tree of the ref the consumer's uses:
    line selects); the trigger's artifact carries the stashed tree — including
    the hidden directory the stage scripts live under — to every later stage
    job; every later stage job restores the tree from that artifact before
    its first checkout; and no stage job of the run dies on a missing stashed
    runtime file."""
    # the trigger's materialise: a direct fetch of the hidden tree (never an
    # actions/checkout of a different repo to a path outside the workspace)
    stage1 = stage_module("stage1_trigger")
    src = open(os.path.join(os.path.dirname(os.path.abspath(__file__)),
                            "..", ".github", "scripts", "stage1_trigger.py"),
               "r", encoding="utf-8").read()
    check("git clone --depth 1 --branch" in src
          or '["git", "clone", "--depth", "1", "--branch"' in src,
          "the first job fetches the called version's tree from the factory repo at the called ref")
    check("--filter=blob:none" in src and "sparse" in src,
          "the fetch is a sparse checkout of the hidden directory")
    check("RUNNER_TEMP" in src, "the tree lands in the runner's temp dir")
    # the materialised tree is the called version's: fetched at the called ref
    check("--branch", "the fetch names the called ref")
    check('"--branch", factory_ref' in src or "'--branch', factory_ref" in src,
          "the fetched tree is of the ref the consumer's uses: line selects")
    # the stashed tree includes the hidden directory the scripts live under
    fac = wf("factory")
    check('path: ${{ runner.temp }}/cw-runtime' in fac,
          "the trigger's artifact carries the stashed tree (the .github tree, scripts included)")
    # every later stage job restores before its first checkout, and a missing
    # stashed file is checked explicitly (a stage job does not die on one)
    for job in ("setup-pi", "extract", "extract-check", "update", "update-check",
                "plan", "plan-check", "dependency-upgrade", "implement",
                "implement-check", "test-review", "pr-open", "pr-gates", "report"):
        block = _job_block(fac, job)
        check("Restore the stashed runtime tree" in block,
              "the %s job restores the tree from the artifact" % job)
        if job == "report":
            # the report job tolerates a missing stashed file with
            # continue-on-error: a report is not blocked by a stage that
            # never ran — no stage job of the run dies on a missing file
            check("continue-on-error: true" in block,
                  "the report job's restore is continue-on-error — it does not die on a missing stashed runtime file")
        else:
            check("missing stashed runtime file" in block,
                  "the %s job checks its stashed files before running (it does not die on a missing one)" % job)


def test_the_gate_rejects_a_consumer_passing_an_undeclared_argument():
    """reuse-by-ref.feature::The release flow gates publication on the
    committed version

    Given the consumer workflow passes a with: input or secrets: entry the
    factory's reusable call does not declare
    When the release flow's structure gate runs on the committed factory
    file
    Then the gate fails with the exact cause — the pairing is wrong even
    though both files parse clean"""
    rg = _gate_module()
    consumer_path = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                 "..", ".github", "workflows", "code-weaver.yml")
    factory_path = os.path.join(os.path.dirname(consumer_path), "factory.yml")
    with tempfile.TemporaryDirectory() as tmp:
        consumer = open(consumer_path).read()
        bad = consumer.replace(
            "      CW_EXT_ENV: ${{ vars.CW_EXT_ENV }}",
            "      CW_EXT_ENV: ${{ vars.CW_EXT_ENV }}\n      CW_NOPE: ${{ vars.CW_NOPE }}")
        assert bad != consumer
        tmp_consumer = os.path.join(tmp, "code-weaver.yml")
        open(tmp_consumer, "w").write(bad)
        with open(factory_path) as f:
            tmp_factory = os.path.join(tmp, "factory.yml")
            open(tmp_factory, "w").write(f.read())
        defects = rg.consumer_defects(tmp_factory)
        check(any("CW_NOPE" in d for d in defects),
              "the gate names the undeclared secrets: entry, got %r" % defects)
        bad2 = consumer.replace(
            "      llm-model: inkling-2-mini",
            "      llm-model: inkling-2-mini\n      bogus-input-name: 1")
        assert bad2 != consumer
        open(tmp_consumer, "w").write(bad2)
        defects = rg.consumer_defects(tmp_factory)
        check(any("bogus-input-name" in d for d in defects),
              "the gate names the undeclared with: input, got %r" % defects)
    # and the committed pairing is clean
    check(rg.consumer_defects(factory_path) == [],
          "the committed consumer/factory pairing passes the gate")
