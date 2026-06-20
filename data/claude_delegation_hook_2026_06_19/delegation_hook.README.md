# delegation_hook.py — Wiring Guide & Caveats

This is a **CANDIDATE** hook — a reviewable artifact. Do NOT deploy before validating
the smoke tests below and reading the small-task regression caveat.

---

## What it does

Injects the Variant B "checklist" delegation-economy guidance into every non-trivial
`UserPromptSubmit` turn. The injection is:

```
[delegation-economy: decompose -> mini-plan with per-subtask token estimates ->
delegate big independent subtasks (>=K) to fresh workers, keep small/coupled/finalize
work inline, stay a lean coordinator. Apply to substantive work; SKIP on trivial or
conversational turns.]
- Delegation checklist (big tasks only; one-liners/chat -> skip, no plan): (1) DECOMPOSE ...
  (4) DELEGATE>K -- hand any subtask whose estimate >= K=20000 tokens AND that is
  independent to a FRESH subagent ... (6) INTEGRATE -- review each worker's result,
  then assemble + verify.
```

K is configurable via the state file without restarting Claude Code.

---

## State file schema

Path (CANDIDATE default — file lives next to the hook script):
`C:\Users\Oleh\Documents\GitHub\Wizard_Erasmus\data\claude_delegation_hook_2026_06_19\delegation-hook-state.json`

When deployed live, move this to `~/.claude/delegation-hook-state.json` and update
`STATE_FILE` at the top of the script (or accept the default by leaving absent).

Fields:
```json
{
  "status": "active",
  "k": 20000,
  "min_prompt_chars": 280
}
```

| Field | Type | Default | Notes |
|---|---|---|---|
| `status` | `"active"` \| `"disabled"` | `"active"` | Set `"disabled"` to turn off injection globally without touching settings.json |
| `k` | integer | `20000` | Delegation threshold in tokens. Change to sweep {15000, 20000, 26000, 35000} with zero code change. 20000 is recommended: matches Claude's own `delegate-independent-tasks.md` ~20k gate, valley-centered on the 5-task bimodal benchmark set. |
| `min_prompt_chars` | integer | `280` | The code-side size gate: inject ONLY when `len(prompt.strip()) >= this`. See caveat below. |

Missing / unreadable state file → defaults (active, k=20000, min_prompt_chars=280).

---

## K=20000 rationale

Claude's own `delegate-independent-tasks.md` rule fires its "Size" trigger at "~20,000 tokens
of work." Aligning K to 20000 means the injected guidance uses the SAME threshold the model
already reads from its rule files — no contradictory numbers, maximal uptake.

The benchmark anchor tasks are bimodal: inline cluster T4(6k)/T5(8k) vs delegate cluster
T2(40k)/T3(48k)/T1(65k). Every K in (8000, 40000) produces identical correct verdicts on all
5 tasks. 20000 is valley-centered (12k headroom below smallest delegate / 12k above largest
inline), giving maximum noise tolerance on self-estimates.

To run the full K-sweep {15000, 20000, 26000, 35000}: edit only `"k"` in the state file.

---

## PROMINENT CAVEAT: small-task regression (T3/T4 failure mode)

**The benchmark showed vB's 6-step checklist REGRESSES on small tasks:**
- A ~3k CSS fix produced a redundant full decomposition, then a module-breaking SyntaxError.
- A ~1.2k single-file change prompted an elaborate plan the model partially applied incorrectly.

The root cause: vB's model-side "one-liners/chat -> skip" escape hatch is unreliable.
The model sometimes follows the checklist even for tasks where it should skip.

**The code-side size gate (`min_prompt_chars = 280`) is the mitigation.** The hook
decides in code — not the model — whether to inject:
- Short prompt (< 280 chars stripped) → emit NOTHING. The model never sees the checklist.
- Long prompt (>= 280 chars) → inject the full vB text.

**280 chars** corresponds roughly to a 50-word prompt — enough for a one-liner or simple
chat (which should stay gateless) but below a typical multi-deliverable task brief. Adjust
`min_prompt_chars` in the state file if you find false positives (over-injection) or false
negatives (under-injection) in practice.

**VALIDATE before relying on this live.** Run at least these manual checks:

1. Short prompt (e.g. `fix the donut color in styles.css` = ~39 chars) → NO output.
2. Medium prompt (~150-250 chars, single task description) → NO output (still gateless).
3. Long multi-part prompt (>= 280 chars describing 3+ deliverables) → INJECTION appears,
   contains "DELEGATE" and "20000".
4. State file `"status": "disabled"` → NO output regardless of prompt length.

The smoke tests in the build verification section cover cases (1) and (3).

---

## settings.json hook entry (DO NOT apply — copy snippet only)

To wire this hook live, add the following entry to the `UserPromptSubmit` array in
`~/.claude/settings.json`:

```json
{
  "type": "command",
  "command": "& py -3.14 'C:\\Users\\Oleh\\Documents\\GitHub\\Wizard_Erasmus\\data\\claude_delegation_hook_2026_06_19\\delegation_hook.py'",
  "shell": "powershell",
  "timeout": 8
}
```

**Before adding this entry:**
1. Update `STATE_FILE` in the script to point to a durable location (e.g. `~/.claude/delegation-hook-state.json`).
2. Create the state file at that location with your desired `k` and `min_prompt_chars`.
3. Run the smoke tests below to confirm the gate works.
4. Only then add the entry to `~/.claude/settings.json`.

**Do NOT apply this during the A/B benchmark study** — the hook must stay in candidate
form until the benchmark concludes.

---

## Smoke test commands

```powershell
# (a) SHORT trivial prompt — expect NO output
echo '{"prompt":"fix the donut color in styles.css"}' | py -3.14 delegation_hook.py

# (b) LONG multi-part prompt — expect the vB checklist (contains "DELEGATE" and "20000")
echo '{"prompt":"Implement the full authentication flow: (1) add JWT middleware to the Express API, (2) create the /login and /register endpoints with bcrypt hashing, (3) write unit tests for token generation and validation, (4) update the React front-end to store tokens in httpOnly cookies and redirect on auth state changes, and (5) write an integration test covering the full sign-in/sign-out cycle across front and back end."}' | py -3.14 delegation_hook.py
```

Run from the hook's directory. Expected:
- (a): empty output (no text printed)
- (b): DELEGATION_HEADER + vB checklist containing "20000"

---

## Audit log

Written to `delegation-hook-fired.log` in the same directory as the hook.
Each line: `timestamp  status=...  k=...  min_chars=...  injected=True|False  char_len=N  pid=N  sid=...`

Useful for diagnosing whether the gate is firing correctly in practice.
