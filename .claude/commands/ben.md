---
description: Dispatch a task to Ben (helper subagent). Reads persisted model, escalates if needed, returns Ben's report.
argument-hint: <task description, e.g. "survey app_window.cpp">
---

The user invoked `/ben` with the following task brief:

```
$ARGUMENTS
```

Your job is to dispatch this to Ben following the protocol in the `ben-handoff` skill. Specifically:

1. **Read** `C:\Users\Oleh\.claude\ben-memory\last_model.txt` to get the persisted model bucket. Default `haiku` if missing.
2. **Decide the model for this call**:
   - If the task description matches an "upward" class from the `ben-handoff` quick-reference table (coupling, refactor slice prep, ambiguous triage, dead code scan, spec compliance, PR diff, build-log triage, cross-project pattern lookup, test-failure triage), use `sonnet`.
   - Otherwise use the persisted bucket.
   - `opus` only if the user explicitly asked for "best Ben can do".
3. **If the chosen model differs from persisted**, write the new value to `last_model.txt` (no newline) using PowerShell `Set-Content -NoNewline` BEFORE invoking Ben.
4. **Invoke**:
   ```
   Agent(
     subagent_type: "ben",
     model: "<chosen>",
     description: "<3-5 word summary of the task>",
     prompt: "<self-contained brief — see template in ben-handoff skill>"
   )
   ```
5. **Relay Ben's report** back to the user. If Ben recommends re-running on `sonnet` and you used `haiku`, do so and update `last_model.txt`.

If `$ARGUMENTS` is empty, ask the user what they want Ben to investigate.

Do not perform the task in the main thread. The whole point of `/ben` is delegation.
