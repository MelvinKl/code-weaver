"""The pi prompt templates: load and render from the runtime tree.

Project files are referenced by path in the invocation, not injected into
the prompt in full: their contents are NOT embedded, pi reads the ones the
task needs on demand with its read tool, and the invocation's token overhead
stays small. A file list appears in an instruction only where the set is the
instruction's scope — the changed requirements the plan must cover, the
off-limits files the guard reverts, the plan file the implement stage works.
Where a stage must hand a project file to pi in full, the plan files and the
system prompt are the only files it does so with.
"""
import os


def prompts_dir():
    """The prompt templates live beside the shared scripts, in the runtime
    tree; located from this file's own location (the runner's action var is
    only the first choice where the runner sets it)."""
    d = os.path.dirname(os.path.abspath(__file__))
    # the prompts live beside the scripts, under the .github tree:
    # .github/prompts, one level above the scripts dir this file's dir
    # sits in
    candidate = os.path.join(os.path.dirname(os.path.dirname(d)), "prompts")
    if os.path.isdir(candidate):
        return candidate
    via_var = os.environ.get("GITHUB_ACTION_PATH")
    if via_var:
        candidate = os.path.join(os.path.dirname(via_var), "prompts")
        if os.path.isdir(candidate):
            return candidate
    return os.path.join(os.path.dirname(d), "prompts")


def load(name):
    with open(os.path.join(prompts_dir(), name + ".md"), "r", encoding="utf-8") as f:
        return f.read()


def render(name, values):
    """Render one template. Values substitute {{NAME}} placeholders; an
    empty value renders as an empty line and removes its section's marker.

    When the optional CW_EXTRA_INSTRUCTIONS env var is set (a blank value
    reads as empty), its value is appended at the end of the rendered
    prompt, separated from the template body by a blank line; when unset,
    the returned text is byte-identical to the rendered template."""
    text = load(name)
    for key, value in values.items():
        value = "" if value is None else str(value)
        text = text.replace("{{%s}}" % key, value)
    extra = os.environ.get("CW_EXTRA_INSTRUCTIONS", "").strip()
    if extra:
        text = text.rstrip() + "\n\n" + extra + "\n"
    return text


SYSTEM_PROMPT = (
    "You are the code-weaver factory stage. You work inside the target "
    "project's working tree on the run's AI branch. You may read any file "
    "you need with your read tool, and you write the files your instructions "
    "name. You write exactly the files your instructions cover and no other "
    "file. You never edit files outside the sets your instructions name. "
    "You write valid, complete files: Gherkin files use only Gherkin "
    "keywords (Feature, Scenario, Background, Scenario Outline, Given, When, "
    "Then, And, But, Examples, tables and quoted doc-strings) — no markdown, "
    "no prose, no scratchpad text, no commentary. When you finish, reply "
    "with a short plain summary of the files you changed."
)
