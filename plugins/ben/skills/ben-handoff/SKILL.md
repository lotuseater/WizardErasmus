---
name: ben-handoff
description: Use whenever the orchestrator (you) is about to invoke the Ben subagent. Tells you how to read Ben's persistent model preference, what model bucket to pass for the current task, when to escalate from haiku to sonnet, and how to update the persistent state. Trigger this skill any time you write `Agent(... subagent_type: "ben" ...)` or are deciding whether a task should be offloaded to Ben at all.
---

# Ben handoff protocol

Ben is a subagent for read-heavy offload tasks. You decide his model per call. The chosen model persists across calls until you change it.

## Step 1 — Decide whether to use Ben

Use Ben when:
- The task requires reading >5K tokens of source / log / doc to answer.
- The task is "survey", "inventory", "scan", "summarize", "look through", "what's in", "who calls", "what depends on".
- A subagent_type=Explore call would have been appropriate, but you want memory-equipped delegation.
- You want to keep your own context clean so you can stay focused on the user's actual goal.

Do **not** use Ben when:
- The task is a single targeted Read or Grep — just do it yourself.
- The task requires editing files (Ben is read-only by default).
- The task is the user's primary creative/decisional work — that's yours.

## Step 2 — Read the persistent model preference

Before invoking Ben, read his last-chosen model:

```
Read: C:\Users\Oleh\.claude\ben-memory\last_model.txt
```

The file contains exactly one of: `haiku`, `sonnet`, `opus`. If the file does not exist, treat the value as `haiku`.

## Step 3 — Decide the model for THIS call

Default rule: use the persisted value.

Override **upward** to `sonnet` for:
- Multi-source synthesis (combining several files into a single conclusion).
- Refactor planning that requires judgment about coupling, not just listing it.
- Triage where the failure mode is genuinely ambiguous.
- Anything you'd hesitate to trust haiku to get right on the first pass.

Override **downward** to `haiku` for:
- Pure inventory / listing / counting.
- Mechanical "find all X" tasks.
- Re-runs of a task ben already did once successfully on haiku.

`opus` is reserved — only use it when the user explicitly asked for "best Ben can do" or when sonnet has already failed once on the same task.

## Step 4 — If the model changed, persist it

If the model you're about to use differs from what's in `last_model.txt`, update the file **before** invoking Ben:

```powershell
Set-Content -Path C:\Users\Oleh\.claude\ben-memory\last_model.txt -Value haiku -NoNewline
```

(Or write `sonnet` / `opus` as appropriate.)

This is the "last choice persistent" guarantee: the next call defaults to whatever you chose this time.

## Step 5 — Decide: spawn fresh OR reuse warm thread

Before invoking, check if a Ben thread is already warm in this session. Each fresh spawn re-pays ~10–15K tokens of init overhead (system prompt, memory protocol Reads, preflight Read). Reusing a warm thread via `SendMessage` skips that cost entirely.

Run `ben_thread_state.get_or_spawn(prompt)` (Python helper at `<repo>/src/mcp/ben_thread_state.py`) — it returns one of three modes:

* **`mode == "reuse"`** — there's a live `agent_id`, reuse it:
  ```
  SendMessage(to: "<agent_id>", prompt: "<self-contained task brief>")
  ```
  After it returns, call `ben_thread_state.record_reuse()` to bump the counter.

* **`mode == "spawn"`** — no warm thread (first delegation, stale id, or invalidated). Fresh `Agent(...)` call:
  ```
  Agent(
    description: "<3-5 word task>",
    subagent_type: "ben",
    model: "<haiku|sonnet|opus>",
    prompt: "<self-contained task brief — see template below>"
  )
  ```
  After it returns, parse the `agentId` from the result text and call `ben_thread_state.record_spawn(agent_id)`.

* **`mode == "spawn_after_handoff"`** — the cap was reached (10 reuses on the existing thread). The orchestrator should:
  1. First send the existing thread a final SendMessage requesting a handoff memory:
     ```
     SendMessage(to: "<agent_id>", prompt: "HANDOFF REQUEST: write a 150-word memory file at C:\\Users\\Oleh\\.claude\\ben-memory\\handoff_<UTC-iso-ts>.md summarising what you've established in this thread (files surveyed, key findings, next-step recommendations, open questions). Use the standard `type: project` frontmatter. Keep it ≤ 150 words.")
     ```
  2. Call `ben_thread_state.invalidate(reason="handoff_complete")`.
  3. Then `Agent(...)` fresh on the next delegation. The new Ben reads the handoff via his memory protocol.

If `SendMessage` fails (stale id, framework expired the thread): catch the error, call `ben_thread_state.invalidate(reason="stale_id")`, fall through to fresh `Agent(...)`.

The smart-tool-gate's deny message also lists Ben as alternative #5 with this same protocol — if you see it, you're being directed to use Ben for the current task.

### Prompt template

Ben starts each call cold. Brief him like a smart colleague who didn't see the conversation:

```
Task: <one sentence stating the goal>

Context: <2-4 sentences — what surrounds this task, what you've already learned, what's been ruled out>

Specifics:
- Target: <file path / dir / log path / symbol>
- Scope: <what's in scope, what's not>
- Format: <what shape the report should take, if not the default>

Constraints: <e.g., "do not read more than 200 lines per file", "skip generated dirs", "max 3 grep iterations">
```

Bad prompt: "look at the file and tell me what's there" — Ben will read too much.
Good prompt: "Survey app_window.cpp methods 4000–6500. Group by cohesion (input handling vs lifecycle vs render). Report cluster names, line ranges, and any cross-cluster calls. Do not read outside that range."

## Step 6 — When Ben returns

- Treat his report as evidence, not gospel. He cites locations — verify if you're about to act on a critical claim.
- If he wrote memories, they live in `~/.claude/ben-memory/`. Future calls will pick them up automatically.
- If his report says "Recommend re-running on sonnet", consider doing so before you make a decision — and update `last_model.txt` if you do.

## Quick reference (expanded)

| Task class | Trigger phrases (illustrative) | Default model |
|------------|--------------------------------|---------------|
| Survey / inventory | look through, scan, summarize, what's in, survey, inventory, list all | haiku |
| Coupling / "who calls" | who calls, who depends on, what uses, references to | sonnet |
| Log triage (clear markers) | parse the build log, triage the error log | haiku |
| Log triage (ambiguous) | why did it crash, what's wrong with the output | sonnet |
| Refactor slice prep | extract methods, carve out, slice, identify cluster | sonnet |
| Doc/spec factual lookup | scan spec, according to memo | haiku |
| Spec compliance audit | does implementation match spec, compliance check | sonnet |
| Git history search | when did X change, who touched, git blame, history of | haiku |
| Memory recall + synthesis | what did we decide, find a memory about, last session | haiku → sonnet if >10 hits |
| Test-failure triage | why did the suite fail, parse pytest output | sonnet |
| PR diff summarization | summarize the diff, group commits, what changed in branch | sonnet |
| Repository onboarding | brief me on, introduce me to, where do I add | haiku |
| Codex transcript review | read the codex log, what did codex do | haiku |
| Snapshot / state diff | diff between two beacons, what drifted | haiku |
| Build / CI log triage | parse the build log, why didn't it compile | sonnet |
| TODO / FIXME inventory | list all TODOs, find pending markers | haiku |
| Dead code scan | find unused, unreferenced symbols | sonnet |
| Stack trace mapping | trace says X, show me the lines from traceback | haiku |
| Settings / config audit | what does my settings do, audit hooks | haiku |
| Cross-project pattern lookup | how did we solve X in repo Y | sonnet |
| Memory hygiene | survey memory dir for stale entries | haiku |
| Conversation transcript review | what did we discuss in session N | haiku |
| Generated code summarization | what does this auto-gen file do | haiku |
| Dependency manifest summary | what's in package.json / Cargo.toml / CMakeLists | haiku |

## Structural triggers (hooks that already do this for you)

Two hooks may pre-fire and emit `<ben-route-hint>` or `<ben-large-read>` blocks
into your context — when they do, treat them as binding suggestions:

- **`ben_route_hint_hook`** (UserPromptSubmit): pattern-matches the user's
  prompt against the trigger classes above and emits an
  `additionalContext` block telling you to delegate. Mode env
  `WIZARD_BEN_ROUTE_MODE` = `off | hint (default) | required`.
- **`large_read_to_ben_hook`** (PreToolUse:Read): when you issue an
  unbounded `Read` on a file >800 lines and it's not in an allowlist,
  emits a hint suggesting Ben. Mode env `WIZARD_BEN_LARGE_READ_MODE`
  = `off | hint (default) | deny`.

If you see one of these blocks, read it before deciding what to do next.

## Escalation guidance (Haiku tool-shape lesson)

Smoke testing showed Haiku-mode Ben occasionally renders tool calls with
wrong parameter names (e.g., `Read(path=...)` instead of
`Read(file_path=...)`), which silently produces empty results. Two
mitigations:

1. **For first-time tool shapes** (Ben hasn't done this exact tool dance
   in his memory) — invoke on `sonnet` for the first call; Haiku is fine
   on subsequent calls of the same shape.
2. **For pure-read or pure-grep tasks** that only use `Read(file_path)`
   and `Grep(pattern, path)` — Haiku is reliable.
3. **If Ben returns suspiciously empty findings** ("memory entries=0",
   "no matches" on a file you know exists) — re-run on `sonnet` and
   write that to `last_model.txt` for the next call.

## Related files

- `~/.claude/ben-memory/MEMORY.md` — Ben's memory index
- `~/.claude/ben-memory/last_model.txt` — persisted model bucket
- `<repo>/plugins/ben/agents/ben.md` — Ben's agent definition (his system prompt)
- `<repo>/src/mcp/ben_route_hint_hook.py` — UserPromptSubmit trigger hook
- `<repo>/src/mcp/large_read_to_ben_hook.py` — PreToolUse:Read trigger hook
- `<repo>/.claude/commands/ben.md` — `/ben <task>` slash command for explicit invocation
