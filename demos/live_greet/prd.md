# Live demo PRD — greet helper

## Summary
Tiny Python helper used to exercise the coder agent loop end-to-end.

## Requirements

### REQ-1 — greet
Implement `greet(name: str) -> str` in `greet.py`.
- Returns exactly `Hello, <name>!` (comma + space, exclamation mark).
- Empty or whitespace-only `name` raises `ValueError`.

Acceptance:
- `greet("Ada") == "Hello, Ada!"`
- `greet("  ")` raises `ValueError`

### REQ-2 — tests
Add `test_greet.py` with pytest cases covering REQ-1 happy path and the ValueError case.
Tag tests with the requirement id in the function name or docstring.
