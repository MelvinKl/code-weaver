# 5 Solution scope

The factory is a reusable GitHub Actions workflow (`factory.yml`) plus its
runtime tree (the `.github/scripts` and `.github/prompts` of the published
version). The pipeline is fifteen stage jobs: trigger, setup-pi,
requirement-extraction, requirement-check, update, update-check, plan,
plan-check, dependency-upgrade, implement, implement-check, test-and-review,
pr-open, pr-gates, report.

In scope: deriving delta requirements from the target project; planning;
implementing on the AI branch; testing against the Gherkin requirements;
opening and gating a PR; reporting cost and usage; publishing versions from
the main branch. Out of scope: merging the PR (a human decision), and any
work on the target's main branch (the factory never modifies it).
