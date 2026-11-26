# 3 Business goals and constraints

**Goal:** one factory fits different projects without forking the code —
every setting is configurable per target repo, and factory upgrades are a
one-line ref bump with zero drift.

**Constraint:** the factory must be safe by default — automated AI work can
never compromise the target repo or run away. All writes land on the AI
branch; the target's main branch is never modified by the factory; every
loop respects its cap; secrets are never plain inputs.

**Constraint:** the factory consumes LLM tokens and creates cost for the
repo, so it is intended for use in a private repo where issue rights are
narrow (see the README's top warning).
