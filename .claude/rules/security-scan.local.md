---
name: security-scan-before-commit
enabled: true
event: stop
action: warn
conditions:
  - field: transcript
    operator: contains
    pattern: git commit|git push
  - field: transcript
    operator: not_contains
    pattern: analyze_git_diff|security-scan|security_scan
---

**Code committed without security review!**

Before pushing, run `analyze_git_diff` to check for:
- Hardcoded secrets/tokens
- SQL injection, shell injection, XSS
- Missing test coverage for changed code
- Overly large changesets
