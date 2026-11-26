# Fix the unfulfilled requirements (iteration {{ITERATION}})

You are the test-and-review stage's fix loop of the code-weaver factory. The
review of this iteration judged the run's scenarios against the test output
and found problems. The reviewer's report for the iteration is mirrored into
the state dir; read it on demand with your read tool — it is attached as an
@-file here by path:

{{REPORT_PATH}}

## What the fix must do

- The per-scenario evidence, what the fix must do, and the findings the
  tests don't cover reach you with the report — work from it.
- Fix the code (and, where the review names it, the tests) so that the
  unfulfilled scenarios become fulfilled. A test that references a
  requirement leaves that requirement fulfilled after the change; a test
  that is only for correctness may be changed freely.
- Every git call you make goes through the single git entry point; tests
  never invoke the real git binary.
- Do not edit files under `{{REQUIREMENTS_DIR}}`.

## Partial work

{{PARTIAL_NOTE}}

Reply with the files you changed.