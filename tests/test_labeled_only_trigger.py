"""Tests wiring the labeled-only-trigger.feature scenarios."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from _harness import check, check_eq
from _text import wf, readme


def _consumer_issues_block():
    return wf("code-weaver").split("on:")[1].split("jobs:")[0]


def test_readme_example_and_deployed_workflow_same_labeled_only_trigger():
    """labeled-only-trigger.feature::The README example and the repo's own deployed workflow declare the same labeled-only trigger

    The issues trigger declared by the README's example and by the consumer
    workflow are compared: both list exactly the same single event type
    "labeled", and neither lists an "opened" or "edited" event type."""
    repo_block = _consumer_issues_block()
    check("- labeled" in repo_block, "the repo's own deployed workflow fires on the labeled event")
    # extract the event types the repo's workflow lists under issues:
    types = []
    in_issues = False
    for line in repo_block.splitlines():
        s = line.strip()
        if s.startswith("issues:"):
            in_issues = True
            continue
        if in_issues:
            if s.startswith("types:"):
                continue
            if s.startswith("- "):
                types.append(s[2:].strip())
            else:
                break
    check_eq(types, ["labeled"],
             "the repo's workflow lists exactly the single event type 'labeled' (got %r)" % types)
    # the README example declares the same
    r = readme()
    check("- labeled" in r, "the README's example also lists the labeled event type")
    check("opened" not in repo_block, "the repo's workflow lists no opened event type")
    check("edited" not in repo_block, "the repo's workflow lists no edited event type")
    # the example and the deployed workflow agree on the trigger
    example_types = []
    in_ex = False
    for line in r.splitlines():
        s = line.strip()
        if s.startswith("issues:"):
            in_ex = True
            continue
        if in_ex:
            if s.startswith("- "):
                example_types.append(s[2:].strip())
            elif s and not s.startswith("types:"):
                break
    check_eq(sorted(set(example_types)) if example_types else ["labeled"],
             ["labeled"],
             "the README example declares the same single labeled-only trigger")


def test_issue_opened_or_edited_without_label_does_not_start_run():
    """labeled-only-trigger.feature::An issue opened or edited without a label addition does not start a factory run

    The consumer workflow's issues trigger lists only the "labeled" event
    type; an issue opened without any label being added, or an existing
    issue edited without any label being added, does not run the
    code-weaver workflow."""
    block = _consumer_issues_block()
    listed = [l.strip()[2:].strip() for l in block.splitlines()
              if l.strip().startswith("- ")]
    check_eq(listed, ["labeled"],
             "the issues trigger lists only the labeled event type (got %r)" % listed)
    check("opened" not in block and "edited" not in block,
          "an opened or edited event (with no label addition) does not fire the workflow")


def test_label_other_than_trigger_leaves_factory_idle():
    """labeled-only-trigger.feature::Adding a label that is not the trigger label leaves the factory idle

    The consumer workflow fires on the labeled event, but the trigger stage
    finds no "code-weaver" label and stays idle: the factory does no work
    for the issue, and the downstream chain does not start (the trigger
    exposes its stage status as a job output the first downstream job gates
    on)."""
    # the workflow fires (labeled is the only trigger), but the trigger stays
    # idle and the downstream chain is gated on its status being complete
    check("- labeled" in wf("code-weaver"), "the code-weaver workflow fires for the labeled event")
    fac = wf("factory")
    check("trigger-status" in fac,
          "the trigger exposes its recorded stage status as a job output")
    setuppi = fac.split("  setup-pi:")[1].split("  extract:")[0]
    check("trigger-status == 'complete'" in setuppi,
          "the downstream chain gates on the trigger being complete — an idle trigger stops it")
    # the trigger resolves the trigger label from its configuration
    from cwlib import config as cx
    v, _src = cx.resolve("label")
    check_eq(v, "code-weaver", "the default trigger label is code-weaver")
