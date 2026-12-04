"""The configurable surface and its resolution.

Every setting has a default and can be overridden per target repo via
workflow inputs. A stage resolves its inputs without trusting the runner's
env plumbing: the value comes from the action input (the with:→INPUT_*
binding), the CW_<name> job env, or the trigger artifact's state files —
which exist regardless. The with: mappings stay declared for portability
to a healthy runner. A stage fails with a precise error only if all three
sources are absent (and the setting has no default).

A stage job may not take trigger values from the job-outputs relay: this
resolver's sources are the three above, never outputs.
"""
import os

from . import state

# name: (default, description, required-when-resolved)
SETTINGS = {
    "issue-number": ("", "the issue the run works (trigger-time: the event payload, the dispatch input, or the resolved state)", False),
    "label": ("code-weaver", "the trigger label", False),
    "bug-label": ("bug", "the label that marks an issue as a bug issue", False),
    "target-branch": ("main", "the branch the PR is opened against", False),
    "git-author-name": ("", "the git author name for the run's commits", False),
    "git-author-email": ("", "the git author email for the run's commits", False),
    "requirements-dir": ("requirements/", "the oracle directory", False),
    "plan-dir": ("plans/", "the per-issue plan directory", False),
    "doc-dir": ("docs/", "the arc42 documentation directory", False),
    "llm-model": ("Qwen3.8", "which configured model the run's pi calls use", True),
    "max-loops": ("25", "the iteration cap of every bounded loop; 0 means no cap", False),
    "pi-timeout": ("21600", "the pi call time cap, in seconds", False),
    "job-timeout": ("480", "the job-level timeout backstop, in minutes", False),
    "fastmode-threshold": ("5", "a plan below this step count is implemented in a single iteration", False),
    "dependency-upgrade": ("true", "run the dependency-upgrade stage", False),
    "auto-update": ("true", "run the update stage", False),
    "factory-ref": ("", "(legacy) the called version ref, relayed by the consumer", False),
    "deps-install-cmd": ("", "the target-declared step that installs the project's dependencies", False),
    "deps-upgrade-break-system-packages": ("false", "run the pip ecosystem upgrade against the system interpreter with --break-system-packages (explicit opt-in)", False),
    "deps-upgrade-fail-on-error": ("false", "fail the run when the ecosystem upgrade cannot install (explicit opt-in)", False),
}

# The headroom the stage's non-call work (checkout, state relay, commit and
# push, artifact upload) needs between the pi call cap and the job timeout.
HEADROOM_SECONDS = 30 * 60


def _sources(name):
    """Yield (source, value) over the three resolution sources, in order.
    Each env source is read under both the setting's raw uppercased name and
    its underscored form: the workflow's job env uses the underscored form
    (a shell name), the runner's with: binding keeps the raw key — either
    plumbing is honoured."""
    up = name.upper()
    v = os.environ.get("INPUT_" + up) or os.environ.get("INPUT_" + up.replace("-", "_"))
    if v is not None and v != "":
        yield "action input", v
    v = os.environ.get("CW_" + up) or os.environ.get("CW_" + up.replace("-", "_"))
    if v is not None and v != "":
        yield "job env", v
    v = state.read("CONFIG_" + up)
    if v is not None and v != "":
        yield "trigger artifact state", v


def resolve(name):
    """Resolve one setting. Returns (value, source). A value from any of the
    three sources wins; the default applies where all three are absent. A
    required setting absent from all three sources raises the precise error."""
    for source, value in _sources(name):
        return value, source
    default, _desc, required = SETTINGS[name]
    if default != "" or not required:
        return default, "default"
    raise ConfigurationError(
        "the run's configuration is incomplete: setting '%s' is absent from the "
        "action input, the CW_%s job env and the trigger artifact's state files"
        % (name, name.upper())
    )


class ConfigurationError(Exception):
    pass


def resolve_all():
    out = {}
    for name in SETTINGS:
        value, source = resolve(name)
        out[name] = value
        state.write("CONFIG_" + name.upper(), value)
        state.write("CONFIG_" + name.upper() + "_SOURCE", source)
        # the canonical unprefixed key beside the CONFIG_ record: the shared
        # modules resolve their own inputs from these keys (the oracle dir the
        # gherkin oracle reads, the plan and doc dirs the prompts and the
        # guard's allowed sets name, the loop cap the guard's fallback reads)
        # — the resolved value lands there whether the setting came from the
        # action input, the job env or the default, so a configured dir is
        # the dir every module of the run sees
        if name in ("requirements-dir", "plan-dir", "doc-dir", "max-loops"):
            state.write(name.upper().replace("-", "_"), value)
    return out


def validate(resolved):
    """Trigger-time validation: a declared timeout that fails ends the run
    before any stage runs. Returns the list of violations (empty = valid)."""
    violations = []
    jt = resolved.get("job-timeout", "480")
    pt = resolved.get("pi-timeout", "21600")
    try:
        jt_min = int(str(jt).strip())
        if jt_min <= 0:
            raise ValueError
    except (TypeError, ValueError):
        violations.append(
            "a job timeout that is not a number of minutes: job-timeout is %r" % (jt,)
        )
        return violations  # the pair check needs a number; report the precise cause
    try:
        pt_sec = int(str(pt).strip())
        if pt_sec <= 0:
            raise ValueError
    except (TypeError, ValueError):
        violations.append(
            "a pi call cap that is not a number of seconds: pi-timeout is %r" % (pt,)
        )
        return violations
    # the pair check: the job timeout must exceed the resolved pi call cap by
    # at least the headroom the stage's non-call work needs
    if jt_min * 60 < pt_sec + HEADROOM_SECONDS:
        violations.append(
            "a PI_TIMEOUT and job-timeout pair with no headroom between them: the "
            "job timeout of %d minutes does not exceed the resolved pi call cap of "
            "%d seconds by at least the %d-minute headroom the stage's non-call "
            "work needs" % (jt_min, pt_sec, HEADROOM_SECONDS // 60)
        )
    return violations


def record_resolved(resolved):
    """The resolved configuration rides the resolved-configuration record in
    the workflow log — never committed to the repo."""
    lines = ["resolved configuration:"]
    for name in SETTINGS:
        source = state.read("CONFIG_" + name.upper() + "_SOURCE", "?")
        value = resolved.get(name, "")
        if name == "issue-number" or (value and len(value) > 64):
            value = "<set, %d chars>" % len(value)
        lines.append("  %-22s = %s   (%s)" % (name, value, source))
    text = "\n".join(lines)
    state.write("CONFIG_RESOLVED", text)
    print(text)
    return text
