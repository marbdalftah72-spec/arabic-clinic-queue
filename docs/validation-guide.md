# Validation Guide

This guide complements the README and the existing documentation for **Arabic Clinic Queue** (Arabic RTL clinic queue management). It records the checks that keep changes safe and the test scenarios worth adding next. Nothing here replaces the API reference; it is a quality checklist for contributors and reviewers.

## Validation checklist

- Verify Arabic names render right-to-left without reversing numbers such as ticket or phone-free queue positions.
- Test duplicate check-ins, cancelled tickets, and calling the next patient from an empty queue.
- Keep priority rules deterministic: equal-priority patients should keep arrival order (FIFO) unless a documented rule says otherwise.
- Check that department filters never leak tickets from another department into the active queue.

## Suggested test additions

- Add an end-to-end scenario: check in three patients, call one, cancel one, and assert the remaining order.
- Add a test with Arabic names containing diacritics and mixed Arabic/Latin text.

## Running the existing tests

From the repository root, run the test suite with the project's documented command. If none is documented, the standard-library runner works for `unittest`-style suites:

```bash
python -m unittest discover -s tests -v
```

If `pytest` is available in your environment, `python -m pytest -q` runs the same suite. A change is ready when the full suite passes and any new behaviour ships with a test that fails without the change.

## Contribution notes

- Keep examples synthetic and self-contained; do not commit real personal data, credentials or private documents.
- Prefer small, focused commits with a message that states the behaviour changed.
- Update the README or API documentation in the same change whenever public behaviour changes.
