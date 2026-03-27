---
name: require-tests-before-stop
enabled: true
event: stop
action: warn
conditions:
  - field: transcript
    operator: not_contains
    pattern: smart_test|pytest|ctest|cargo test|npm test
---

**No tests detected in this session!**

Before stopping, run tests to verify your changes:
- Use `smart_test` tool (auto-detects framework)
- Or run tests manually: `pytest -v`, `ctest --output-on-failure`, etc.

If no code was changed, you can safely ignore this warning.
