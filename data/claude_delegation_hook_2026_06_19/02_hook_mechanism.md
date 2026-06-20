# Hook Mechanism: UserPromptSubmit Injection — Exact Documentation
# Slice C2 — 2026-06-19

## 1. What fires this hook

Claude Code fires the `UserPromptSubmit` hook event on **every user message**, before it
is sent to the model. The harness collects stdout from every registered hook command and
**prepends that text to the user's prompt** as additional context. Each hook runs
independently; the outputs are concatenated in registration order.

## 2. Registration in `~/.claude/settings.json`

The `prompt_economy_hook.py` is wired in the `"hooks"` → `"UserPromptSubmit"` array as
the last entry in the final hook group:

```json
{
  "hooks": [
    {
      "type": "command",
      "command": "& py -3.14 'C:\\Users\\Oleh\\.claude\\hooks\\prompt_economy_hook.py'",
      "shell": "powershell",
      "timeout": 8
    }
  ]
}
```

Key facts from the actual settings.json:
- **Shell**: `"powershell"` — the hook is launched via PowerShell, which resolves `py -3.14`.
- **Timeout**: 8 seconds. If the script takes longer, the hook is skipped silently.
- **Hook type**: `"command"` (not `"block"` or `"approve"`); exit code 0 means "pass text
  through"; non-zero is treated as an error but the harness continues.
- **Matcher**: absent on this group — the hook fires on **all** user prompts regardless of
  content.
- The hook lives in the **fourth** UserPromptSubmit group in the settings array; Claude
  collects all groups' outputs and prepends them in order.

## 3. The stdout contract (exactly how injection works)

The hook writes to **stdout** only. The harness captures that output and prepends it
verbatim to the turn's context before the model receives it.

From `prompt_economy_hook.py` line 140:
```python
sys.stdout.write(HEADER + "\n" + "\n".join(selected_lines(variant)) + "\n")
```

**Stdout structure:**
```
[prompt-economy: proven token-saving behaviors (live-measured). Apply to substantive work; SKIP the overhead on trivial or conversational turns.]
- <injection line 1>
- <injection line 2>
```

One header line, then one bullet per selected variant, separated by `\n`, terminated with
`\n`. No JSON envelope, no special markers — plain text that becomes part of the model's
context.

**Failure modes (lines 143–152):**
```python
if __name__ == "__main__":
    try:
        try:
            sys.stdin.read()  # drain the UserPromptSubmit JSON payload; we don't need it
        except Exception:
            pass
        main()
    except Exception:
        pass
    sys.exit(0)
```

- The hook always exits 0. A crash produces no output (silent pass-through), never a block.
- The harness sends a JSON payload on stdin describing the turn; the hook drains it but
  ignores it. No parsing of the user's actual message is needed for this injection pattern.
- The state file is read once per invocation; a missing/corrupt file falls open to
  `active + default`.

## 4. State file: `~/.claude/prompt-economy-state.json`

```json
{
  "status": "active",
  "variant": "default"
}
```

**Fields:**
| Field | Values | Effect |
|-------|--------|--------|
| `status` | `"active"` \| `"disabled"` \| `"off"` \| `"0"` \| `"false"` \| `"no"` | `disabled`/off/0/false/no → emit nothing |
| `variant` | `"default"` \| `"batch_programming"` \| `"python_usage"` \| `"token_economy_planning"` \| `"data"` \| `"all"` \| comma-list | Selects which injection lines to emit |

**Edit and it applies on the next user turn — zero restart required.**

### Variant resolution logic (`selected_lines`, lines 96–110)

1. If variant is a named preset (`default`, `recommended`, `generalists`, `both`, `data`,
   `batch_python`, `all`, `all_three`) → return that preset's fixed list.
2. If variant is a single token alias (`batch`, `batch_programming`, `bp`, `python`,
   `python_usage`, `py`, `planning`, `token_economy_planning`, `token_economy`, `te`) →
   return that single injection.
3. Otherwise split on `,`, whitespace, or `+`; look each part up as a token alias; return
   matched injections in canonical order (BATCH → PYTHON → TOKEN_ECONOMY).
4. Unknown variant → fall through to DEFAULT.

## 5. The three injection constants (verbatim, from lines 46–68)

### `BATCH_PROGRAMMING`
```
- Batch-programming for deterministic work: when several local reads, scans, transforms,
assertions, loops, or reductions for a step are already clear, do them in ONE combined
batch or script instead of many separate tool calls -- a single consolidated operation you
can diagnose at once (a quick shell/grep for one-off searches, a short script for richer or
reusable logic).
```

### `PYTHON_USAGE`
```
- Script-first for data work: for any extract / filter / parse / rank / count /
multi-file aggregate, write ONE short Python script and read its result, instead of
issuing many separate read/search tool calls or reasoning through the data by hand.
Use plain tools only for trivial one-offs.
```

### `TOKEN_ECONOMY`
```
- Token-economy planning: before a non-trivial step, choose the lowest-overhead route
that still yields reliable evidence; batch deterministic work; avoid re-reading what
you've already seen; don't pull bulk data through reasoning when a script or a targeted
read would do; parallelize independent steps. When the route is unclear, sketch 2-3
candidate plans with a one-line token/time cost each and take the best per token.
```

### `HEADER`
```
[prompt-economy: proven token-saving behaviors (live-measured). Apply to substantive
work; SKIP the overhead on trivial or conversational turns.]
```

## 6. Canonical emit order and current default

Canonical order (line 72): `[BATCH_PROGRAMMING, PYTHON_USAGE, TOKEN_ECONOMY]`

Current default (line 83): `[BATCH_PROGRAMMING, TOKEN_ECONOMY]` — the two robust
generalists from the 2026-06-18 blind benchmarks. `PYTHON_USAGE` is available as the
`"data"` or `"python_usage"` variant but is not in the default because it fell below
control on creative work.

## 7. Audit trail

Every invocation appends one TSV line to `~/.claude/.prompt-economy-fired.log`:
```
<ISO-timestamp>  status=<status>  variant=<variant>  emitted=<True|False>  pid=<pid>  sid=<session_id>
```

## 8. Codex reference: `DEFAULT_PLAN_TOKEN_ECONOMY_PROMPT_TEXT` (read-only)

From `codex-rs/agent-policy/src/plan_prompt.rs`:

- **Default K**: `26_000` tokens (`DEFAULT_PLAN_TOKEN_ECONOMY_DELEGATION_K`)
- **Core prompt text** (`DEFAULT_PLAN_TOKEN_ECONOMY_PROMPT_TEXT`, verbatim):
  > "Consider whether the current task can be decomposed into subtasks efficiently. If so,
  > decompose it, make a mini-plan, and estimate the token cost of each subtask. Delegate a
  > subtask only when expected cost is at least [K] tokens and delegation has positive ROI
  > after coordination overhead. Use the same model and reasoning effort as yourself for
  > delegated agents as a floor; prefer the highest-capability/best model and highest
  > reasoning effort whenever you are not sure a cheaper worker can do the task with the same
  > quality. For large subtasks unrelated to a previous worker's context, prefer spawning a
  > fresh worker or clearing the previous worker's context before reuse. Keep yourself
  > primarily as planner, coordinator, and reviewer. Prefer bounded sequential delegation
  > when a child may recursively subdivide work. Do not check worker sessions too often;
  > sleep roughly 1-5 minutes between useful checks while workers are doing useful work. When
  > command output may be long or precision matters, write it to a temporary file and inspect
  > targeted slices from that file, because prompt reduction may clip inline output."

The codex implementation uses two generator functions:
- `default_multi_agent_v2_root_usage_hint_text_with_k(k)` — for the root/planner agent
- `default_multi_agent_v2_subagent_usage_hint_text_with_k(k)` — for worker agents

Both embed `DEFAULT_PLAN_TOKEN_ECONOMY_PROMPT_TEXT` at the end with `K = {k}` appended.
They also include ROI rubric, agent ledger format, Codex-exec-vs-in-session policy, and
a `MAIN_AGENT_PLAN_DELEGATION_PROMPT` that adds a compact net-score formula:
`net = parallel_gain + context_gain + repeat_gain + loop_followup_gain - cost - risk_penalty`,
spawn only when `net >= 2`.

## 9. Exact steps to add a new "delegation" variant as a drop-in

### Step A: Add the injection constant to the candidate hook file

In the candidate file (e.g.
`claude_delegation_hook_2026_06_19/delegation_hook.py`), add:

```python
DELEGATION = (
    "- Task-delegation planning: when the task is non-trivial, decompose it into subtasks,"
    " write a short mini-plan with a one-line token-cost estimate per subtask,"
    " and delegate any subtask whose estimate exceeds K tokens to a fresh subagent;"
    " stay a lean coordinator/reviewer in the root context."
    " K=<chosen_value>."
)
```

### Step B: Register the new alias in `_TOKENS` and add it to `_ORDER`

```python
_TOKENS = {
    # ... existing entries ...
    "delegation": DELEGATION,
    "delegate": DELEGATION,
    "dl": DELEGATION,
}
_ORDER = [BATCH_PROGRAMMING, PYTHON_USAGE, TOKEN_ECONOMY, DELEGATION]
```

### Step C: Add it to any desired presets

```python
_PRESETS = {
    # ... existing entries ...
    "all": list(_ORDER),       # naturally includes DELEGATION now
    "full": list(_ORDER),
    # or a new preset:
    "economy_plus_delegation": [BATCH_PROGRAMMING, TOKEN_ECONOMY, DELEGATION],
}
```

### Step D: Select it via the state file (zero restart)

```json
{ "status": "active", "variant": "delegation" }
```
or as part of a combination:
```json
{ "status": "active", "variant": "batch,delegation" }
```

### Step E: Wire the candidate file in settings.json (orchestrator reviews first)

Add a new hook entry to the same `UserPromptSubmit` array:
```json
{
  "hooks": [
    {
      "type": "command",
      "command": "& py -3.14 'C:\\path\\to\\delegation_hook.py'",
      "shell": "powershell",
      "timeout": 8
    }
  ]
}
```

The orchestrator reviews the candidate file at the output dir first; only after approval
does it modify `~/.claude/settings.json` (the live file must not be edited mid-study).

Alternatively, if the delegation variant is added to `prompt_economy_hook.py` itself (the
natural extension), no new registration is needed — just extend the constants, `_TOKENS`,
`_ORDER`, and optionally `_PRESETS` in the candidate copy, and flip the state file.

## 10. Summary table

| Layer | File | Role |
|-------|------|------|
| Registration | `~/.claude/settings.json` `hooks.UserPromptSubmit[3]` | Fires the hook on every turn |
| Runtime state | `~/.claude/prompt-economy-state.json` | status + variant selector, editable live |
| Hook logic | `~/.claude/hooks/prompt_economy_hook.py` | Reads state, selects lines, writes to stdout |
| Audit | `~/.claude/.prompt-economy-fired.log` | Per-invocation TSV log |
| Reference prompt | `codex-rs/agent-policy/src/plan_prompt.rs` | Codex K=26000 delegation text (read-only) |

**The injection contract is: hook stdout → prepended verbatim to the model turn. Plain
text, no envelope, always exit 0.**
