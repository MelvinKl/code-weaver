# 2 Stakeholders

- **The maintainer of a target project** — tags an issue with the trigger
  label to kick off the whole pipeline with a single label change; reviews
  the resulting PR before merging anything; configures the factory per
  target repo via workflow inputs without forking the code.
- **The operator of the factory** — wants the factory safe by default:
  automated AI work can never compromise the target repo or run away.
- **The code-weaver maintainer** — publishes versions from the main branch;
  keeps the runtime tree and the workflow file as one published version.
