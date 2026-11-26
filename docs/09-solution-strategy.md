# 9 Solution strategy

**Reuse by ref, never copy-paste.** The factory code lives in the code-weaver
repo and is referenced by ref. The reusable workflow is self-contained:
every stage's steps live in the workflow file itself, and no step references
the factory's actions as separate files. The file is plain text that stores
no binary content — the runtime tree its steps execute is not embedded in it.

**One version is one ref.** The consumer's `uses:` ref is the only pin a run
makes: it selects the published version — the workflow file and the runtime
tree of that ref's commit. The trigger job materialises that version's
runtime tree into the runner's temp dir (a direct fetch of the hidden
directory the stage scripts live under, so a run on a different repo never
crashes the way an actions/checkout of a different repo to a path outside the
workspace does), and the trigger's artifact carries the stashed tree to every
later stage job. A target's ref bump upgrades the factory atomically, with no
separate ref to keep in step.

**The dogfood.** This repo is the factory project itself: a run triggered in
it checks and works the code of the repo it was triggered in. Its consumer
workflow pins the public release line (a version tag of the MelvinKl line) —
the same shape its external targets use — with the (legacy) factory-ref input
left undeclared. The pin selects the machinery, never the code a run works.

**Automatic release.** A change on main publishes the next version
automatically: a single increasing number, never semver; a consumer-
workflow-only push publishes nothing; a structurally broken factory workflow
file fails the structure gate before the tag; a re-run at an unchanged HEAD
publishes nothing (one tag per commit).
