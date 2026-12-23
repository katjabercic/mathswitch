---
name: write-tests
description: Write Django tests for new or changed code in mathswitch (slurpers, models, commands, views). Use when adding a feature, fixing a bug, or when asked to write or improve tests.
---

## Purpose of the tests
Tests must be written so they test vulnerabilities and cases we might have missed. Do not write tests just to pass, but to be informative. They should test how a user could use the software.

## No network
Tests must never make real HTTP requests. Mock every call to an external source with `unittest.mock.patch`, following the existing tests in `web/slurper/tests.py` (for example, patching `OeisSlurper.fetch_names` and `OeisSlurper.parse_names`). If a test fails with a timeout or connection error, something is not mocked: fix the mock, don't retry.

## Style
- Keep tests deterministic: don't depend on the current date, real API data or unseeded random values. Use `timezone.now()` only relative to fixed offsets, or patch it.
- Keep test data small: a few items are enough to show the behaviour.
- Give tests descriptive names that say what they check, e.g. `test_reimport_does_not_duplicate_items`.

## When a test finds a bug
Keep the failing test. Do not change the test, or the code under test, just to make it pass. Report the bug, explain what the test expected and what happened, and ask before changing the code.

## Report
Explain what the tests test for, what could be missing from the tests and why.
Report how many tests pass and which tests fail. 
Explain why they failed. Think of how to improve the code (Don't just fix it yet. Ask), not just how to make the tests pass.
