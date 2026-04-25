---
name: test-failure-triage
description: Use when a test or build just failed and the user wants a fast structured triage — first error, likely cause, known-fix procedure if any, suggested next step. Forces a compact format instead of free-form narrative.
---

# Test-Failure Triage

Use this when the user reports a failed test or build and asks "what broke", "why did this fail", "triage this", or any close paraphrase. Output is structured and short so it's cheaper than free-form reasoning over raw build logs.

## Workflow

1. Call `parse_build_errors` on the failure output to get a structured error list.
2. Call `recall_procedure` with the first error's message — return any known-fix steps.
3. Call `recall_memories` with the same query — surface past episodic occurrences only if recent (≤ 30 days).
4. Compose the triage card.

## Output format (strict)

```
## Triage: <first error code or short message>

- **First error**: <file:line> — <message>
- **Other errors**: <count> (<list first 2 file:line refs, or "—">)
- **Known fix**: <procedure name + 1-line summary, or "none in memory">
- **Recent occurrences**: <count> in last 30 days, or "none"
- **Next step**: <one specific action, e.g. "fix `foo.cpp:42`: declare X before use">
```

## Boundaries

- Word cap: 200 words.
- Do not paste the raw build log back to the user — they already saw it.
- Do not write the fix yet; this Skill only triages. If the user asks to fix, hand off to `verified-delivery` or `debug-investigation`.
- If `parse_build_errors` returns no entries but the tool clearly failed, say so explicitly: "parse_build_errors found no structured errors; raw output likely needed". Do not hallucinate causes.
- Skip the recall steps if they take > 1 second combined; surface "memory recall slow, skipping" rather than blocking the user.
