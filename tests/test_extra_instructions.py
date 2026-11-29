"""Tests wiring the configuration.feature extra-instructions scenario."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from _harness import envpatch, check, check_eq

PROMPTS_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                           "..", ".github", "prompts")


def _templates():
    return sorted(f[:-3] for f in os.listdir(PROMPTS_DIR) if f.endswith(".md"))


def test_extra_instructions_appended_at_end_when_set():
    """configuration.feature::An optional extra-instructions env var is appended to every instruction prompt

    When the optional extra-instructions env var is set, the var's value is
    added at the end of the rendered prompt."""
    sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                    "..", ".github", "scripts"))
    from cwlib import prompts
    with envpatch({"CW_EXTRA_INSTRUCTIONS": "REPLY IN SPANISH"}):
        text = prompts.render("plan", {})
    check(text.endswith("REPLY IN SPANISH\n"),
          "the value is appended at the end of the rendered prompt")
    body = text[:-len("REPLY IN SPANISH\n")].rstrip()
    check(body.endswith("{{BUG_NOTE}}") or body,
          "the template body is still present")
    check("\n\nREPLY IN SPANISH" in text,
          "a blank line separates the value from the template body")


def test_every_template_carries_the_value_when_set():
    """configuration.feature::An optional extra-instructions env var is appended to every instruction prompt

    Every instruction prompt the factory renders (the full .github/prompts
    set) carries the value when the env var is set."""
    sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                    "..", ".github", "scripts"))
    from cwlib import prompts
    for name in _templates():
        with envpatch({"CW_EXTRA_INSTRUCTIONS": "EXTRA-%s" % name}):
            text = prompts.render(name, {})
        check(text.rstrip().endswith("EXTRA-%s" % name),
              "every rendered instruction prompt carries the value (%s)" % name)


def test_unset_leaves_prompts_unchanged():
    """configuration.feature::An optional extra-instructions env var is appended to every instruction prompt

    When the env var is unset, the rendered prompts are unchanged."""
    sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                    "..", ".github", "scripts"))
    from cwlib import prompts
    with envpatch({"CW_EXTRA_INSTRUCTIONS": None}):
        for name in _templates():
            text = prompts.render(name, {})
            expected = prompts.load(name)
            check_eq(text, expected,
                     "when the var is unset, the rendered prompt is unchanged (%s)" % name)
