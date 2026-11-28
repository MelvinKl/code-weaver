"""The extension's environment: provider, delivery check, entry snapshots.

The pi extension's environment variables are provided as a GitHub secret in
".env" style (the consumer workflow's secrets block). Each value is recorded
as a state file in the run's state dir beside the trigger's recorded state,
rides the run's artefact chain to every later stage job, and is relayed into
that job's environment like the other trigger-state keys.

Every program of the run (a stage job, the guard's own entry, the workflow's
inline step programs) applies the recorded extension env to its own process
at its entry. The entry persists the values it applied to a state file of its
own: the in-process environment is not a durable store — a host may reset a
long-lived process's view mid-run (the applied values and the entry's marker
erased together, and the process's reads of the restored tree's files
answering empty, while a fresh process on the same host reads them fine). A
later CLI the program spawns, whose process environment the host has since
lost a value the entry applied — the reset's extent varying between runs —
re-derives it from the entry's own file into the child's environment (a
value the environment still carries wins — leave-untouched): the trigger is
the variable's absence against that file, never the marker's state.
"""
import os

from . import state

SECRET_ENV = "CW_EXT_ENV"


class StageEntryFailure(Exception):
    """A declared harness provider whose recorded values did not arrive
    fails the stage at its entry, before any pi call of the stage."""


def parse_env(text):
    """Parse ".env" style content: KEY=VALUE lines, comments and blanks
    skipped, surrounding quotes stripped."""
    values = {}
    if not text:
        return values
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        key = key.strip()
        if not key:
            continue
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "'\"":
            value = value[1:-1]
        values[key] = value
    return values


def provider_secret():
    """The provider's content from the job's environment (the GitHub secret
    the consumer workflow's secrets block carries)."""
    return os.environ.get(SECRET_ENV, "") or ""


def provider_declared():
    return state.read("EXT_ENV_DECLARED") == "true"


def declared_keys():
    raw = state.read("EXT_ENV_KEYS")
    if raw is None or raw.strip() == "":
        return []
    return [k.strip() for k in raw.splitlines() if k.strip()]


def record_provider(values):
    """Record the provider's values as state files in the run's state dir,
    beside the trigger's recorded state. An empty or absent provider leaves
    no files and no flag — a run without the provider is unchanged."""
    if not values:
        state.write("EXT_ENV_DECLARED", "false")
        state.write("EXT_ENV_KEYS", "")
        return 0
    for key, value in values.items():
        state.write("EXT_ENV_%s" % key, value)
    state.write("EXT_ENV_KEYS", "\n".join(sorted(values)))
    state.write("EXT_ENV_DECLARED", "true")
    return len(values)


def entry_file(identity):
    return "extenv-applied-%s" % identity


def apply_to_env(env, identity):
    """Apply the recorded extension env for this entry's child processes:
    a value the environment still carries wins (leave-untouched); a value
    the environment no longer carries is re-derived from the entry's own
    file. Where the file itself reads empty, the failure names the host's
    process-view reset as the cause."""
    raw = state.read(entry_file(identity))
    if raw is None:
        return  # no provider: unchanged — no files, no flag
    if raw.strip() == "":
        raise StageEntryFailure(
            "the host reset this process's view mid-run and the entry's own "
            "snapshot file reads empty: the extension-env values the entry "
            "certified cannot be re-derived — the cause is the host's "
            "process-view reset, the runner host's, for the runner host to "
            "make whole"
        )
    for key, value in parse_env(raw).items():
        if key not in env or env.get(key, "") == "":
            env[key] = value


def certified(key, identity="stage"):
    """The value the entry certified — the entry's own snapshot file is the
    shared witness (its read is the one that varies between the marker's
    fates). The commit resolves the identity the entry certified rather
    than dying on it."""
    raw = state.read(entry_file(identity))
    if raw is None:
        return ""
    return parse_env(raw).get(key, "")


def delivery_check(settle_timeout=30.0, identity="entry"):
    """The delivery check applies to every declared harness provider: a
    declared provider whose recorded values did not arrive fails the stage
    at its entry, before any pi call of the stage. A harness that would
    otherwise fall back silently is treated as the same class of loss.

    Returns the stage-summary line for the extension env:
    "extension env: delivered (N values)", "missing (provider declared)"
    or "n/a (no provider)".
    """
    if not provider_declared():
        return "extension env: n/a (no provider)"
    if identity == "setup-pi":
        # the recorder: setup-pi is the stage that records the provider's
        # values into the run's state — at its entry the value files do not
        # exist yet (the trigger records the declaration flag only, no value
        # of the provider appears in the recorded state). Its delivery check
        # is that the provider's content arrived in the job's environment
        # (the secret the consumer's secrets block binds); a declaration
        # whose content did not arrive fails the stage at its entry.
        if not provider_secret().strip():
            raise StageEntryFailure(
                "declared provider 'extension-env': the consumer's secrets "
                "block declares the provider, but its content did not arrive "
                "in this job's environment — the values cannot be recorded "
                "for the run")
        return ("extension env: declared; delivered in the job's environment "
                "(the stage records the values into the run's state)")
    keys = declared_keys()
    # a declared provider with nothing recorded to expect (trigger recorded
    # the flag only) passes the entry check — the failure surfaces at the
    # commit, whose factory-level diagnosis names the cause
    expected = ["EXT_ENV_%s" % k for k in keys]
    # the entry's wait certifies the restored tree on a content read: a file
    # counts materialised only when a read of it returns non-empty content
    landed, never_landed = state.settle_wait(settle_timeout, expected=expected)
    env_delivered = bool(provider_secret().strip())
    missing = [k for k in expected if k not in landed]
    if missing:
        # the check logs which relay half delivered what — the job's
        # environment and the state dir
        half = ("the job's environment: %s; the state dir: lost"
                % ("delivered" if env_delivered else "absent"))
        shape = ("the value files' entries are present in the restored state "
                 "dir, their data never materialising within the settle window"
                 if never_landed
                 else "the provider's state files are absent from the state dir")
        raise StageEntryFailure(
            "declared provider 'extension-env': its recorded values were not "
            "restored into this job (%s). Which relay half delivered what: "
            "%s. The run's artefact log names the relay loss as the "
            "failure's cause." % (shape, half)
        )
    # the values arrived: apply them to this process at the entry
    values = {k: state.read("EXT_ENV_%s" % k, "") for k in keys}
    for key, value in values.items():
        if key not in os.environ or os.environ.get(key, "") == "":
            os.environ[key] = value
    # the entry persists the values it applied to a state file of its own;
    # an entry that certified no values writes no file at all — a file that
    # later reads empty is a certified file whose data the host reset, never
    # a no-provider entry
    if values:
        state.write(entry_file(identity),
                    "\n".join("%s=%s" % (k, v)
                                for k, v in sorted(values.items())))
    return "extension env: delivered (%d values)" % len(values)


def harness_delivery_check(settle_timeout=30.0):
    """The same class of loss for the run's other harness providers — the
    model configuration, the additional packages, the MCP configuration:
    each declared provider is subject to the same check, and a harness that
    would otherwise fall back silently is treated as the same class of loss.

    Returns {provider: state-file prefix} delivery lines for the summary
    channel; raises StageEntryFailure on a lost provider."""
    lines = []
    for provider, flag, file_prefix, values_key in (
        ("model configuration", "MODELS_DECLARED", "MODELS_", "CW_MODELS"),
        ("additional packages", "SETTINGS_DECLARED", "SETTINGS_", "CW_SETTINGS"),
        ("MCP configuration", "MCP_DECLARED", "MCP_", "CW_MCP"),
    ):
        if state.read(flag) != "true":
            continue
        keys_raw = state.read(file_prefix + "KEYS") or ""
        keys = [k.strip() for k in keys_raw.splitlines() if k.strip()]
        # a declared provider with nothing recorded to expect (the trigger
        # recorded the flag only) passes the entry check — the failure
        # surfaces at the commit, whose factory-level diagnosis names the cause
        expected = [file_prefix + k for k in keys]
        landed, never_landed = state.settle_wait(settle_timeout, expected=expected)
        missing = [k for k in expected if k not in landed]
        env_delivered = bool(os.environ.get(values_key, "").strip())
        if missing:
            shape = ("entries present in the restored state dir, their data "
                     "never materialising within the settle window"
                     if never_landed
                     else "state files absent from the state dir")
            raise StageEntryFailure(
                "declared provider '%s': its recorded values were not restored "
                "into this job (%s). Which relay half delivered what: the "
                "job's environment: %s; the state dir: %s. A harness that "
                "would otherwise fall back silently is treated as the same "
                "class of loss." % (provider, shape,
                                    "delivered" if env_delivered else "absent",
                                    "lost")
            )
        lines.append("harness provider '%s': delivered" % provider)
    return lines
