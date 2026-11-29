"""Per-call usage records and the run's usage totals.

Each pi call's token usage is recorded in the run's state as the run
proceeds; the usage record travels with the run's state artifacts like every
other stage value. The report stage adds up the usage of every pi call the
run made: a pi call that left no usage record contributes nothing to the
totals. The listed cost is consistent with the run's recorded token usage:
it is computed from the same recorded counts against the cost table of the
run's provided model configuration — the usage and the cost of a failed run
are reported too (the totals cover the pi calls the run made before it
stopped).
"""
from . import state

def _cost_table():
    """The cost table of the run's provided model configuration, keyed by
    'provider/model'."""
    raw = state.read("MODELS_JSON")
    table = {}
    if not raw:
        return table
    try:
        import json
        doc = json.loads(raw)
    except ValueError:
        return table
    for provider, pdoc in (doc.get("providers") or {}).items():
        if not isinstance(pdoc, dict):
            continue
        cost = pdoc.get("cost") or {}
        for m in pdoc.get("models") or []:
            mid = m.get("id") if isinstance(m, dict) else str(m)
            if not mid:
                continue
            merged = dict(cost)
            if isinstance(m, dict) and isinstance(m.get("cost"), dict):
                merged.update(m["cost"])
            table["%s/%s" % (provider, mid)] = merged
    return table


def _counts(usage):
    """The token counts of one pi call, from either usage shape: the pi
    session's (input / output / cacheRead / cacheWrite) or the legacy
    spelling (input_tokens / output_tokens / cache_read_input_tokens /
    cache_creation_input_tokens)."""
    tin = usage.get("input_tokens")
    tout = usage.get("output_tokens")
    cache_r = usage.get("cache_read_input_tokens")
    cache_w = usage.get("cache_creation_input_tokens")
    if tin is None and tout is None:
        # the pi session shape
        tin = usage.get("input")
        tout = usage.get("output")
        cache_r = usage.get("cacheRead")
        cache_w = usage.get("cacheWrite")
    try:
        tin = int(tin or 0)
        tout = int(tout or 0)
        cache_r = int(cache_r or 0)
        cache_w = int(cache_w or 0)
    except (TypeError, ValueError):
        tin = tout = cache_r = cache_w = 0
    return tin, tout, cache_r, cache_w


def record(stage, index, usage, model):
    """Record one pi call's usage. A call that left no usage record
    (usage is None) contributes nothing to the totals."""
    if not usage:
        state.write("usage-%s-%d" % (stage, index), "no-usage-record")
        return None
    table = _cost_table()
    cost_per_m = table.get(model) or table.get(model.rsplit("/", 1)[-1])
    if not cost_per_m:
        # the run may record the bare model id while the table keys the full
        # provider-qualified name (or the reverse) — match on the id
        want = model.rsplit("/", 1)[-1]
        for key in table:
            if key.rsplit("/", 1)[-1] == want:
                cost_per_m = table[key]
                break
    cost_per_m = cost_per_m or {}
    def per_m(field, key=None):
        # a models.json provider spells the cache rates in either casing
        v = cost_per_m.get(key, cost_per_m.get(field)) if key else cost_per_m.get(field)
        try:
            return float(v) if v is not None else 0.0
        except (TypeError, ValueError):
            return 0.0
    tin, tout, cache_r, cache_w = _counts(usage)
    billed_in = max(0, tin - cache_r - cache_w)
    cost = (billed_in * per_m("input") + tout * per_m("output")
            + cache_r * per_m("cacheRead", "cache_read")
            + cache_w * per_m("cacheWrite", "cache_write")) / 1000.0
    state.write("usage-%s-%d-in" % (stage, index), str(tin))
    state.write("usage-%s-%d-out" % (stage, index), str(tout))
    state.write("usage-%s-%d-cost" % (stage, index), "%.6f" % cost)
    state.write("usage-%s-%d" % (stage, index), "%d/%d" % (tin, tout))
    return {"input": tin, "output": tout, "cost": cost}


def totals():
    """Add up the usage of every pi call the run made."""
    tin = tout = 0
    cost = 0.0
    calls = 0
    for key in state.keys(prefix="usage-"):
        if key.endswith("-in"):
            stage_idx = key[:-3]
            try:
                tin += int(state.read(key, "0") or 0)
            except ValueError:
                pass
        elif key.endswith("-out"):
            try:
                tout += int(state.read(key, "0") or 0)
            except ValueError:
                pass
        elif key.endswith("-cost"):
            try:
                cost += float(state.read(key, "0") or 0)
            except ValueError:
                pass
        elif "-in" not in key and "-out" not in key and "-cost" not in key:
            value = state.read(key, "")
            if value and value != "no-usage-record":
                calls += 1
    return {"input": tin, "output": tout, "cost": cost, "calls": calls}


def usage_lines():
    """The same usage numbers the PR description and the issue comment list."""
    t = totals()
    return [
        "input tokens: %d" % t["input"],
        "output tokens: %d" % t["output"],
        "total cost: $%.4f" % t["cost"],
    ]
