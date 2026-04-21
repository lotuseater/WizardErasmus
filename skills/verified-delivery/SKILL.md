---
name: verified-delivery
description: Use when the user wants an end-to-end fix with verification, or explicitly asks for test it yourself, fix till it works, commit, push, or commit all useful verified changes.
---

# Verified Delivery

Use this when the user wants completion, not partial analysis.

## Workflow

1. Verify the reported issue or state first.
2. Patch only the proven problem or the highest-value adjacent defect found during verification.
3. Re-run focused validation after the change.
4. If the user requested version-control completion:
   - inspect the dirty tree carefully
   - keep unrelated work out of the commit unless requested
   - commit and push only the useful verified changes

## Boundaries

- Do not stop at “next step” language when the next repo-controlled action is clear.
- Do not commit speculative or unverified fixes.
- If the task is only research or planning, use `research-to-md` instead.
