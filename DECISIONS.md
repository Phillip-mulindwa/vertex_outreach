# Decisions

Choices made where the brief left room. One line each: decision — why.

## Ops brief of 10–11 Dec 2026
- The test guard is a `before_tests` hook that refuses any site but tests.localhost — Frappe runs it for
  `--app` and `--module` runs alike, before any test module is imported.
