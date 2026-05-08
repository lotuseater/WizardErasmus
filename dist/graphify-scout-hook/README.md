# graphify_scout_hook — prompt-driven repo-map narrowing for Claude Code

`graphify_scout_hook.py` is a **UserPromptSubmit hook** for [Claude Code](https://claude.com/claude-code) that prepends a small, prompt-evidence-driven file shortlist (a "scout pack") to every relevant turn. It mirrors what OpenAI's Codex agent already does via `codex-rs/context-pack/src/lib.rs::render_graphify_scout_pack`, which in turn was promoted from the [`context-reducer-lab`](https://github.com/oraios/serena) `2026-05-08` canary suite.

The idea, originally popularised by Aider's repo-map and CodeSight: instead of letting the model burn a turn on broad `Glob`/`Grep` exploration, hand it a ranked path list at the start of the turn. The model still has to read exact files before editing, but it starts with a short, accurate first-reads list instead of guessing.

## What it does

On every user prompt, the hook:

1. Walks the project root, pruning common generated/cache directories (`build/`, `target/`, `node_modules/`, `__pycache__/`, `.pytest_cache/`, `.venv/`, etc.).
2. Scores every candidate source file against the prompt's alphanumeric terms and a small library of operational boosts (e.g. `+400` if the prompt mentions "context pack" and the path contains `context_pack`).
3. Content-scores the top 256 candidates (reads the first 32 KB of each, counts term hits).
4. Emits the top 16 paths inside a `<context_pack variant="graphify_scout_pack">` block on stdout. Claude Code prepends UserPromptSubmit hook stdout to the turn context.

Output looks like:

```
<context_pack variant="graphify_scout_pack" source="wizard_erasmus_graphify_hook">
CWD: C:/Users/Oleh/Documents/GitHub/Serial_to_Google_Doc_topdown
SCOUT_EVIDENCE:
- tools/dead_cpp_facade_python_audit.py
- c_core/src/c_core_tool_calltree_facades.cpp
- MELTING_PLAN.md
- ...
FIRST_READS: read the listed paths first when they fit the task.
FRESHNESS: derived from current repo scan; read exact files before editing.
VERIFICATION: treat these paths as first reads, not answers.
</context_pack>
```

## When the hook fires

It fires when **all** of the following hold:

1. Prompt is non-empty and has at least 2 alphanumeric tokens of length ≥ 3.
2. The prompt does **not** already contain a `<context_pack>` block (so it is safe to chain).
3. One of:
   - Prompt contains a task-shape verb (`implement`, `fix`, `refactor`, `convert`, `port`, `find`, `inspect`, `audit`, `verify`, `show`, `list`, `explain`, `summarize`, `compare`, `how does`, `what does`, `where is`, …).
   - Prompt contains a file extension (`.py`, `.cpp`, `.rs`, `.md`, …) **and** ≥ 2 terms.
   - Prompt contains a directory-style path (`src/foo/bar.py`).
   - Prompt is an explicit repo-routing request (`map this repo`, `where is the auth code?`, …).

Pure chitchat (`thanks`, `ok`, `please continue`, `go on`) skips silently and produces no output.

`WIZARD_GRAPHIFY_SCOUT=0` disables the hook globally regardless of prompt shape.

## Why use it

Real-world A/B comparisons on `claude -p --output-format stream-json`, default model, recorded with the harness in `graphify_scout_compare.py`:

| prompt shape (Serial_to_Google_Doc_topdown, ~70 KLOC) | tool_uses (no→hook) | num_turns | wall | cost |
|---|:---:|:---:|---:|---:|
| **broad discovery** — *"find three audit tools, one-line summary each"* | **4 → 0** | 5 → 1 | **−48 %** | **−42 %** |
| **how-does question** — *"how does the verify_mar08 parity gate work?"* | **7 → 4** | 8 → 5 | **−11 %** | **−32 %** |
| file-extension lookup — *"summarise pipeline_runner.cpp"* | 1 → 1 | 2 → 2 | −17 % | flat |
| narrow symbol — *"line range of py_runtime_bridge_rssi_usage_enabled_facade"* | 1 → 1 | 3 → 3 | flat | flat |
| descriptive verb — *"show high-level structure of c_core"* | 3 → 2 | 4 → 3 | flat | flat |

In short: the hook delivers the most value on **multi-file discovery** and **how-does explanation** prompts, where it routinely **eliminates 3–4 tool calls and cuts cost 30–50 %**. On narrow symbol lookups it is essentially free (~250 input tokens, mostly cache-read after the first turn).

A canary on a prompt with a *bare* `snake_case` identifier (no verb, no extension) showed the hook can backfire there — the path list invites unnecessary exploration. The current trigger conditions skip that case.

The hook never blocks prompt submission — any exception or missing dependency exits 0 silently.

## Files in this distribution

| file | role |
|---|---|
| `graphify_scout_hook.py` | the hook itself; runs on `UserPromptSubmit` |
| `test_graphify_scout_hook.py` | 14 pytest cases (chitchat skip, generated-dir pruning, content scoring, etc.) |
| `graphify_scout_compare.py` | A/B harness — runs `claude -p` twice (with/without the hook) and prints token & cost deltas |
| `README.md` | this file |

The hook has **no third-party dependencies** — Python 3.10+ standard library only.

## Install on a fresh PC

### 1. Pick a stable home for the hook

Anywhere readable by your user account. Common choices:

- Windows: `%USERPROFILE%\.claude\hooks\graphify-scout-hook\`
- macOS / Linux: `~/.claude/hooks/graphify-scout-hook/`

Copy `graphify_scout_hook.py` (and optionally the test + compare scripts) there.

### 2. Wire it into Claude Code

Open `~/.claude/settings.json` (Windows: `%USERPROFILE%\.claude\settings.json`) and add an entry under `hooks.UserPromptSubmit`. If the section does not exist yet:

```json
{
  "hooks": {
    "UserPromptSubmit": [
      {
        "hooks": [
          {
            "type": "command",
            "command": "python <ABSOLUTE PATH>/graphify_scout_hook.py",
            "shell": "bash",
            "timeout": 8
          }
        ]
      }
    ]
  }
}
```

Notes:
- On Windows with PowerShell, replace `bash` with `powershell` and `python` with `& py -3.14` (or whichever Python launcher you have):
  ```json
  "command": "& py -3.14 'C:\\Users\\<you>\\.claude\\hooks\\graphify-scout-hook\\graphify_scout_hook.py'",
  "shell": "powershell"
  ```
- If you already have other UserPromptSubmit hooks (for example, `cognitive_pulse_hook` or `first_moves_hook`), append this one at the end of the existing `hooks: [ ... ]` array. Hooks run in order; running this one **last** lets the path list stay closest to the user prompt in the model's context window.
- A `timeout` of 8 seconds is plenty — typical wall time is under 1 second on small-to-medium repos.

### 3. Restart Claude Code

UserPromptSubmit hooks load at session start. Quit and reopen Claude Code; the next turn will print a small `<context_pack>` line at the top of the model's incoming context.

### 4. (Optional) Verify it is firing

Send a task-shape prompt like *"List three audit tools in this repo. Output `path: one-line summary` per line."* In the next turn, the assistant's tool calls should reach the right files faster. If you want a hard signal, run:

```bash
echo '{"prompt":"find the test runner","cwd":"."}' | python graphify_scout_hook.py
```

You should see a `<context_pack ...>` block on stdout. Empty stdout means the trigger conditions did not match (chitchat or single-term prompt) — that is the correct behaviour.

### 5. (Optional) Run the unit tests

```bash
pip install pytest
pytest test_graphify_scout_hook.py -v
```

Expected: 14 passed.

### 6. (Optional) Run the A/B comparison harness

```bash
python graphify_scout_compare.py \
  --cwd /path/to/your/repo \
  --prompt "Find three audit tools in this repo. Output path: one-line summary." \
  --save compare_report.json
```

The harness runs `claude -p` twice (once with the hook, once with `WIZARD_GRAPHIFY_SCOUT=0`) and prints a side-by-side metrics table. Use `--order with_first` to flip the run order — useful for controlling Anthropic prompt-cache warm-up bias when you re-run the same prompt several times.

## Disable / configure

- Globally disable for a session: set `WIZARD_GRAPHIFY_SCOUT=0` in the environment before launching Claude Code.
- Lower per-turn timeout: edit the `timeout` field in the settings.json entry. Internally the hook also enforces `MAX_TOTAL_RUNTIME_SECONDS = 1.5`.
- Tune budget: edit `DEFAULT_PATH_BUDGET` (default 16) in `graphify_scout_hook.py`. Lower means a smaller pack and less cache pressure, larger means more candidates (rarely worth it past 24).
- Add operational boosts: extend `_OPERATIONAL_BOOSTS` with `(prompt_needles, path_needles, score)` triples for repo-specific terms.

## Compatibility

- Tested on Windows 11 Pro with Python 3.14 and Claude Code 2025-Q4 builds.
- Cross-platform: no Windows-specific code.
- Works alongside other UserPromptSubmit hooks; chains via standard Claude Code hook semantics.
- Skips when `<context_pack>` is already present in the prompt (so Codex-generated packs forwarded into Claude Code do not get double-wrapped).

## License & provenance

The algorithm follows OpenAI Codex's `context-pack/src/lib.rs::render_graphify_scout_pack` (`open_ai/codex` repo) and the lab prototype in `context-reducer-lab/src/context_pack.rs`. This Python port is original work for use in Claude Code; redistribute under the same terms as your local Wizard Erasmus toolkit.
