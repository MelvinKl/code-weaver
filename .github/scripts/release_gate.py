#!/usr/bin/env python3
"""The release flow's structure gate: a structurally broken factory workflow
file publishes no version.

The run fails at the structure gate with the exact cause, before the tag —
and no new version tag is created and no new GitHub release is published, so
a target pin never lands on a file whose steps the runner mis-reads. The
gate checks the committed version's factory workflow file for:
- a step the runner's YAML parser mis-reads — a step key declared after its
  run block, or a run block past the giant-body budget;
- a step whose run block's heredoc terminator sits indented past the block's
  base indent, or a heredoc the block never terminates — bash reads to end
  of file;
- a step whose python3 code-heredoc has its body's first line indented past
  the block's base indent — the python program dies with an IndentationError;
- a step whose field value holds an opening `${` with whitespace after the
  brace — the runner passes the literal text through as the field's value.

The file must also stay within the max allowed size (500kb) and store no
binary content.
"""
import os
import re
import sys

MAX_SIZE = 500 * 1024
RUN_BODY_BUDGET = 64 * 1024


def read_steps(text):
    """Yield (step_start_line, indent, key_lines, run_block_lines) for each
    `run:` block in the file's steps, using the runner's YAML reading rules
    (block-scalar indentation)."""
    lines = text.splitlines()
    i = 0
    while i < len(lines):
        m = re.match(r"^(\s*)-\s+(name:|run:|uses:|id:|if:|with:|env:)", lines[i])
        if m and m.group(2) in ("name:", "run:"):
            step_indent = len(m.group(1))
            step_lines = [i]
            j = i + 1
            # the step's keys, at the step's content indent
            content_indent = None
            while j < len(lines):
                line = lines[j]
                if line.strip() == "":
                    j += 1
                    continue
                ind = len(line) - len(line.lstrip())
                if ind <= step_indent:
                    break
                if content_indent is None:
                    content_indent = ind
                step_lines.append(j)
                j += 1
            i = j - 1
            run_idx = None
            for k in step_lines:
                if re.match(r"^\s*run:\s*[|>]", lines[k]):
                    run_idx = k
                    break
            if run_idx is None:
                i += 1
                continue
            base_indent = None
            body = []
            k = run_idx + 1
            while k < len(lines):
                line = lines[k]
                if line.strip() == "":
                    body.append((k, ""))
                    k += 1
                    continue
                ind = len(line) - len(line.lstrip())
                if ind <= (len(lines[run_idx]) - len(lines[run_idx].lstrip())):
                    break
                if base_indent is None:
                    base_indent = ind
                body.append((k, line))
                k += 1
            i += 1
            yield step_lines, run_idx, base_indent, body, lines
        else:
            i += 1


def gate(path):
    """Run the structure gate. Returns the list of defects with the exact
    cause (empty = the committed version's workflow file is sound)."""
    defects = []
    if not os.path.isfile(path):
        return ["the factory workflow file is missing from the committed "
                "version"]
    with open(path, "rb") as f:
        raw = f.read()
    if len(raw) > MAX_SIZE:
        defects.append(
            "the factory workflow file is %d bytes — past the max allowed size "
            "(%d)" % (len(raw), MAX_SIZE))
    if b"\x00" in raw:
        defects.append(
            "the factory workflow file stores binary content — the file must be "
            "plain text (the runtime tree its steps execute is not embedded in "
            "it as a base64 tarball)")
        return defects
    text = raw.decode("utf-8", "replace")
    for d in consumer_defects(path):
        defects.append(d)
    for step_lines, run_idx, base_indent, body, lines in read_steps(text):
        step_no = step_lines[0] + 1
        run_line = lines[run_idx]
        run_indent = len(run_line) - len(run_line.lstrip())
        body_text = "\n".join(l for _k, l in body)
        if len(body_text) > RUN_BODY_BUDGET:
            defects.append(
                "a step (line %d) has a run block past the giant-body budget "
                "(%d bytes)" % (step_no, len(body_text)))
        body_end = max((k for k, _line in body), default=run_idx)
        # the step's field/key lines are the lines of the step outside its
        # run block — never the run block's body, whose content is bash text
        field_lines = [k for k in step_lines
                       if k <= run_idx or k > body_end]
        # a step key declared after its run block is a step the runner's YAML
        # parser mis-reads — the runner reads the block as the step's tail
        key_after = [k for k in step_lines
                     if k > body_end and re.match(
                         r"^\s*(name:|run:|uses:|id:|if:|with:|env:|shell:|continue-on-error:|working-directory:|timeout-minutes:)",
                         lines[k])]
        for k in key_after:
            defects.append(
                "a step (line %d) declares a key (line %d) after its run block — "
                "the runner's workflow parser mis-reads the step: %r"
                % (step_no, k + 1, lines[k].strip()[:80]))
        # a field value holds an opening `${` with whitespace after the brace
        for k in field_lines:
            if k == run_idx:
                continue
            m = re.search(r"\$\{\s", lines[k])
            if m and not re.search(r"\$\{\{", lines[k]):
                defects.append(
                    "a step's field value (line %d) holds an opening `${` with "
                    "whitespace after the brace — the runner passes the literal "
                    "text through as the field's value: %r"
                    % (k + 1, lines[k].strip()[:80]))
        if base_indent is None:
            continue
        # heredoc checks on the run block
        for idx, (k, line) in enumerate(body):
            m = re.search(r"<<-?\s*['\"]?(\w+)['\"]?", line)
            if m:
                term = m.group(1)
                # the terminator sits at the heredoc's column, not past the
                # block's base indent
                closed = False
                for k2, l2 in body[idx + 1:]:
                    l2s = l2.strip()
                    if l2s == term:
                        if len(l2) - len(l2.lstrip()) > base_indent:
                            defects.append(
                                "a step (line %d) has a heredoc terminator %r "
                                "sitting indented past the block's base indent "
                                "(column %d > %d)"
                                % (step_no, term,
                                   len(l2) - len(l2.lstrip()), base_indent))
                        closed = True
                        break
                if not closed:
                    defects.append(
                        "a step (line %d) has a heredoc %r the block never "
                        "terminates — bash reads to end of file" % (step_no, term))
            # a python3 code-heredoc whose body's first line is indented past
            # the block's base indent dies with an IndentationError
            if "python3" in line and re.search(r"<<-?\s*['\"]?(\w+)['\"]?", line):
                for k2, l2 in body[idx + 1:]:
                    if l2.strip():
                        if len(l2) - len(l2.lstrip()) > base_indent:
                            defects.append(
                                "a step's python3 code-heredoc (line %d) has its "
                                "body's first line indented past the block's base "
                                "indent — the python program dies with an "
                                "IndentationError" % (k + 1))
                        break
    return defects


def consumer_defects(factory_path):
    """Cross-check the consumer workflow against the factory's declared
    arguments: every key the dogfood's consumer passes to the reusable
    call — every with: input and every secrets: entry — must be declared
    in the factory workflow's workflow_call inputs/secrets blocks. An
    undeclared argument makes the runner reject the workflow at startup,
    the zero-jobs failure ("This run likely failed because of a workflow
    file issue"), with no artifact or log to point at the cause — nothing
    else in the gate suite catches that class: the factory file parses
    clean and the consumer file parses clean, only the pairing is wrong."""
    import re
    consumer_path = os.path.join(os.path.dirname(factory_path),
                                 "code-weaver.yml")
    defects = []
    if not os.path.isfile(consumer_path):
        return defects  # no dogfood consumer file — nothing to cross-check
    with open(factory_path, "rb") as f:
        factory_text = f.read().decode("utf-8", "replace")
    with open(consumer_path, "rb") as f:
        consumer = f.read().decode("utf-8", "replace")

    declared_inputs = set()
    declared_secrets = set()
    block = None
    for line in factory_text.splitlines():
        m = re.match(r"^    (inputs|secrets):", line)
        if m:
            block = m.group(1)
            continue
        if re.match(r"^  \w", line):
            block = None
            continue
        m = re.match(r"^      ([A-Za-z][A-Za-z0-9_-]*):", line)
        if m and block in ("inputs", "secrets"):
            (declared_inputs if block == "inputs" else declared_secrets).add(
                m.group(1))

    lines = consumer.splitlines()
    uses_line = None
    for i, line in enumerate(lines):
        if "factory.yml" in line and "uses:" in line:
            uses_line = i
            break
    if uses_line is None:
        return defects  # no reusable call — nothing to cross-check

    def section_keys(section):
        keys = set()
        for i in range(uses_line, len(lines)):
            line = lines[i]
            if line.strip() == section and line.startswith("    "):
                j = i + 1
                while j < len(lines):
                    key_line = lines[j]
                    m = re.match(r"^      ([A-Za-z][A-Za-z0-9_-]*):", key_line)
                    if m:
                        keys.add(m.group(1))
                        j += 1
                        continue
                    if key_line.strip() and not key_line.lstrip().startswith("#"):
                        if not key_line.startswith("      "):
                            break
                    j += 1
                return keys
        return keys

    with_keys = section_keys("with:")
    for key in sorted(with_keys):
        if key not in declared_inputs:
            defects.append(
                "the consumer workflow passes an undeclared with: input %r to "
                "the reusable call (the factory declares inputs %s) — the "
                "runner rejects the workflow at startup with the zero-jobs "
                "failure" % (key, ", ".join(sorted(declared_inputs)) or "none"))
    secrets_keys = section_keys("secrets:")
    for key in sorted(secrets_keys):
        if key not in declared_secrets:
            defects.append(
                "the consumer workflow passes an undeclared secrets: entry "
                "%r to the reusable call (the factory declares secrets %s) — "
                "the runner rejects the workflow at startup with the "
                "zero-jobs failure" % (key,
                                       ", ".join(sorted(declared_secrets)) or "none"))
    return defects


def main():
    path = sys.argv[1] if len(sys.argv) > 1 else ".github/workflows/factory.yml"
    defects = gate(path)
    if defects:
        for d in defects:
            print("structure gate defect: %s" % d)
        print("the structure gate failed with %d defect(s) — publication is "
              "gated; the run fails before the tag" % len(defects))
        return 1
    print("structure gate: the committed version's factory workflow file is "
          "sound")
    return 0


if __name__ == "__main__":
    sys.exit(main())
