---
name: run-checks
description: Run the same checks CI runs (black, isort, flake8, Django tests) locally and report what fails. Use before committing, before opening a PR, or when asked to "run checks", "run CI", "run tests" or "check formatting".
---

# Run CI checks locally

Mirror `.github/workflows/test.yml`. CI runs four steps and all four must pass.

## Steps

Run from the repo root, using the project venv (`venv/bin/...`; black, isort and
flake8 are not on the global PATH). Run every step even if an earlier one fails,
so the report is complete.

1. `venv/bin/python -m black --check .`
2. `venv/bin/python -m isort --check .`
3. `venv/bin/flake8`
4. `cd web && ../venv/bin/python manage.py test`

Exclusions (migrations, `experiments/`, `venv/`, `settings.py`) come from
`pyproject.toml` and `.flake8`. Don't pass extra paths or flags that override them.

If the user asks for a narrower run (one app, one test), pass the label to step 4,
e.g. `manage.py test slurper` or `manage.py test slurper.tests.OEISTests`, and
say that the other steps were skipped.

## Fixing failures

- **black / isort**: fix by running `venv/bin/python -m black .` and
  `venv/bin/python -m isort .`, then re-run the check.
- **flake8**: these need code changes. Fix them by hand and keep within the
  88-character limit. Don't add `# noqa` or change `.flake8` unless the user agrees.
- **tests**: read the traceback and fix the cause in the code. Don't weaken or
  delete an assertion to make a test pass. Tests must not hit the network. If a
  failure looks like a network call (timeouts, connection errors), the fix is to
  mock HTTP in the test, not to retry.

Only fix things when the user asked for fixes. If they only asked to run the
checks, report and stop.

## Report

Finish with one line per step: pass or fail, plus for each failure the file and
line and a short reason (for tests: test name and the assertion or exception).
If you fixed anything, list what you changed and confirm the re-run passed.
