# graphify_scout_hook — prompt-driven repo-map narrowing for Claude Code

`graphify_scout_hook.py` is a **UserPromptSubmit hook** for [Claude Code](https://claude.com/claude-code) that prepends a small, prompt-evidence-driven file shortlist (a "scout pack") to every relevant turn.

The idea, originally popularised by Aider's repo-map and CodeSight: instead of letting the model burn a turn on broad `Glob`/`Grep` exploration, hand it a ranked path list at the start of the turn. The model still has to read exact files before editing, but it starts with a short, accurate first-reads list instead of guessing.

> **Note on the name.** This hook is a *Graphify-style* (small-g) path-shortlist hook — small in scope, no offline indexing. It is **not** the well-known [`safishamsi/graphify`](https://github.com/safishamsi/graphify) skill, which builds a persistent Tree-sitter + Leiden-clustering knowledge graph in `graphify-out/`. See the [Comparison with `safishamsi/graphify`](#comparison-with-safishamsigraphify) section.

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

A/B comparisons on `claude -p --no-session-persistence --output-format stream-json`, default model, recorded with `graphify_scout_compare.py` against `Serial_to_Google_Doc_topdown` (~70 KLOC C++/Python). Each invocation is a fresh stateless run — there is no warm prompt cache carrying state from prior turns into the measured run.

The hook ships with **two output modes**:

* **`mode="exact"`** — when the prompt names a real file in the repo (basename or path), the hook surfaces only that file with an `EXACT_MATCH` label. Replaces a 16-path discovery list with the one path the user is actually asking about.
* **`mode="scout"`** (default) — for broader prompts, the hook produces a ranked candidate shortlist (`SCOUT_HINT`) with **advisory** framing ("open these only if existing context is insufficient — do NOT pre-emptively read multiple listed paths"). Earlier authoritarian copy ("FIRST_READS: read these first") caused the model to over-read in canaries; the new wording fixes that.

### Latest benchmark (post-improvement)

| prompt shape | wall (no→hook, s) | tool_uses (no→hook) | output_tokens (no→hook) | cost (no→hook) |
|---|---:|:---:|---:|---:|
| **broad discovery** — *"find three audit tools…"* | 63.9 → 37.2 (**−42 %**) | **4 → 0** | 689 → 186 (−73 %) | $0.273 → $0.157 (**−43 %**) |
| **how-does question** — *"how does the verify_mar08 parity gate work?"* | 84.9 → 78.3 (−8 %) | **6 → 5** | 1408 → 1272 (−10 %) | $0.391 → $0.335 (**−14 %**) |
| **file-extension lookup** *(now `mode="exact"`)* — *"summarise pipeline_runner.cpp"* | 52.7 → 43.0 (−18 %) | **2 → 1** | 504 → 500 | $0.240 → $0.274 (+14 %) ⁱ |
| **descriptive verb** — *"show high-level structure of c_core"* | 45.9 → 46.6 (≈ flat) | **4 → 2** | 680 → 408 (−40 %) | $0.222 → $0.214 (−4 %) |
| narrow symbol — *"line range of py_runtime_bridge_…_facade"* | 36.8 → 39.5 (+7 %) | 1 → 1 | 397 → 395 | $0.220 → $0.220 (flat) |
| bare `snake_case` identifier (no verb) | — | — | — | excluded by trigger ✓ |

ⁱ The `mode="exact"` output is a new prefix the prompt cache has not yet seen for the very first invocation, so cache-creation cost rises one-shot. The +14 % is mostly that one-time hit. Tool-call count still drops 2 → 1.

### Tip: prefer naming the file

The single biggest improvement you can make on a per-prompt basis is to **name the target file in your prompt** (e.g. `"refactor src/auth/login.py"` rather than `"refactor the auth code"`). This triggers the exact-path short-circuit, replaces the candidate list with a confirmed target, and reliably saves a tool call.

### How to read this

* The hook **eliminates 1–4 tool calls** on the prompts it was designed for: open-ended discovery, how-does explanation, descriptive listings.
* On prompts the model can already answer from `CLAUDE.md` / `AGENTS.md` or prior session context, the hook is **near-neutral** — it adds ~250 input tokens for the shortlist (advisory framing keeps the model from chasing them).
* `claude -p --no-session-persistence` is the **least** favourable scenario for the hook (no warm prompt cache). On a long interactive session the path-pack prefix lands in the read-only cache and the overhead drops further. Numbers in this table are therefore close to a worst-case lower bound, not an average.
* Run the harness on your own repo before promising any specific number to a team:
  ```
  python graphify_scout_compare.py --cwd /path/to/your/repo \
      --prompt "Find three audit tools in this repo, one-line each."
  ```
* **Bare `snake_case` identifier prompts are intentionally excluded** — an early canary showed the candidate list invited a 3-tool-call deep dive for a one-symbol question (+29 % cost). The trigger conditions never fire on those.
* The hook **never blocks prompt submission** — any exception or missing dependency exits 0 silently.

> ⚠️ **Reproducibility caveat.** Numbers above were measured on a single test machine. Anthropic's pricing, the model's tool-call patterns, and the wall-clock latency drift over time. Treat the table as evidence, not a guarantee. The claim we stand behind is qualitative: *the hook helps on multi-file discovery and how-does prompts, makes narrow file-extension lookups slightly tighter via the exact-path short-circuit, and is intentionally gated against bare-symbol prompts where it would backfire*.

## Files in this distribution

| file | role |
|---|---|
| `graphify_scout_hook.py` | the hook itself; runs on `UserPromptSubmit` |
| `test_graphify_scout_hook.py` | 25 pytest cases (chitchat skip, generated-dir pruning, content scoring, word-boundary verbs, env-var path budget, JSON-config boosts, exact-path short-circuit, advisory framing, inventory cache persistence + invalidation, etc.) |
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

Expected: 25 passed.

### 6. (Optional) Run the A/B comparison harness

```bash
python graphify_scout_compare.py \
  --cwd /path/to/your/repo \
  --prompt "Find three audit tools in this repo. Output path: one-line summary." \
  --save compare_report.json
```

The harness runs `claude -p` twice (once with the hook, once with `WIZARD_GRAPHIFY_SCOUT=0`) and prints a side-by-side metrics table. Use `--order with_first` to flip the run order — useful for controlling Anthropic prompt-cache warm-up bias when you re-run the same prompt several times.

## Disable / configure

All configuration is optional and uses environment variables or a JSON file in the target repo. No code edits are required.

| knob | how | effect |
|---|---|---|
| **Disable** | `WIZARD_GRAPHIFY_SCOUT=0` | Hook exits silently for the whole session. |
| **Path budget** | `WIZARD_GRAPHIFY_SCOUT_BUDGET=24` | How many paths to surface (default 16, clamped to `[4, 64]`). |
| **Disable inventory cache** | `WIZARD_GRAPHIFY_SCOUT_DISABLE_CACHE=1` | Forces a fresh repo walk on every prompt instead of reading the on-disk cache (see below). |
| **Repo-local boosts** | `<repo>/.graphify-scout.json` | Bias the ranking toward repo-specific terms (see below). |
| **User-level boosts** | `~/.claude/graphify_scout_boosts.json` | Same shape; used as fallback if no repo-local file. |
| **Explicit boosts file** | `WIZARD_GRAPHIFY_SCOUT_BOOSTS=/abs/path.json` | Wins over the two above. |
| **Per-turn timeout** | `timeout` field in settings.json | Outer kill-switch. The hook itself also enforces an internal 1.5 s deadline. |

The boosts JSON has this shape:

```jsonc
{
  "boosts": [
    {
      "prompt": ["context pack", "context-pack"],
      "path":   ["context_pack"],
      "score":  400
    },
    {
      "prompt": ["payments", "billing"],
      "path":   ["src/payments/", "billing"],
      "score":  300
    }
  ]
}
```

Each entry adds `score` to a candidate path's ranking when **any** of the `prompt` substrings appear in the user prompt **and any** of the `path` substrings appear in the candidate path. Use it for repo-specific routing — e.g. push the `auth/` directory above unrelated `lib/` files when the prompt mentions login. The hook ships with a tiny conservative default set (`context pack`, `first_moves`, hook-file paths) that applies everywhere.

The hook's internals are tuned by module-level constants you can edit directly if needed: `DEFAULT_PATH_BUDGET`, `MAX_CONTENT_SCORE_FILES`, `MAX_READ_BYTES`, `MAX_FILES_WALKED`, `MAX_TOTAL_RUNTIME_SECONDS`. Defaults are conservative and rarely need changing.

## Comparison with `safishamsi/graphify`

The most popular tool in this space is the [`safishamsi/graphify`](https://github.com/safishamsi/graphify) skill. It is *also* called Graphify and *also* aims to narrow Claude Code's context, but it operates very differently. The two are complementary, not competitors — pick the one that matches your workflow, or use both.

| dimension | `graphify_scout_hook.py` (this file) | `safishamsi/graphify` |
|---|---|---|
| **What it builds** | Nothing persistent. Per-prompt ranked path list. | A persistent Tree-sitter + Leiden-clustered knowledge graph in `graphify-out/` (`graph.html`, `GRAPH_REPORT.md`, `graph.json`). |
| **When it runs** | Every relevant `UserPromptSubmit` (≤ 1.5 s budget). | Once, when you run `graphify install` and `graphify .` to index. Re-index when the codebase changes. |
| **What Claude sees** | A `<context_pack>` block with up to 16 first-read paths, derived from this prompt's terms. | A persistent `GRAPH_REPORT.md` listing god-nodes, communities, and surprising connections. A pre-tool hook nudges Claude to read the graph before grepping. |
| **How it picks files** | Term-frequency overlap between prompt and path / file content. | Static analysis of imports, calls, and symbol references; community detection identifies tightly-coupled modules. |
| **Setup cost** | Drop in one Python file, add one settings.json line. No deps. | `pip install graphify-skill` (Tree-sitter parsers, NetworkX, etc.), then `graphify .` to build the graph. |
| **Ongoing cost** | None. | Re-run `graphify .` whenever the repo changes (or wire it into a git hook). |
| **Repo footprint** | Zero. | A `graphify-out/` directory you should `.gitignore`. |
| **Where it shines** | Any prompt that mentions a verb / file extension / path. Open-ended discovery. New repos, fresh sessions, and stateless `claude -p` calls. | Very large codebases (500+ files) where naïve grep is pathological. Cross-module questions where structural relationships matter ("what calls X?", "which parts of the system depend on Y?"). |
| **Where it does not help** | Bare `snake_case` symbol prompts (intentionally excluded). Very small repos where the model can already answer from `CLAUDE.md`. | Single-file edits, small repos, and prompts whose answer is obvious from the file path (the graph adds setup cost without corresponding benefit). |
| **Reported wins** | 30–40 % cost reduction on multi-file discovery prompts in our measurements (with high run-to-run variance — see the table above). | Up to 49–70x token reduction reported on 500+ file projects, especially for review and daily-coding tasks. |

### Pros & cons of this hook (`graphify_scout_hook.py`)

**Pros**
- **Zero setup, zero deps.** One stdlib-only Python file plus a settings.json line. Works on any machine that already has Python ≥ 3.10.
- **Always fresh.** Sees the current state of the repo on every prompt — no stale graph, nothing to re-index.
- **No repo footprint.** Nothing committed, nothing gitignored, no `graphify-out/` to explain to teammates.
- **Cheap on every turn** — typical wall time well under 1 second on small-to-medium repos, with a hard 1.5 s deadline.
- **Stateless and forkable.** Subagents inherit the path list naturally because it is part of the user prompt; no shared graph file to coordinate.

**Cons**
- **No structural understanding.** Just term overlap — does not know that `auth.py` imports `users.py`. A real knowledge graph (like `safishamsi/graphify`) does.
- **Walks the repo on first prompt of a session.** Capped at 12 000 files and 1.5 s. The walk result is cached on disk under `~/.claude/cache/graphify_scout/<repo-hash>.json` with a 5-minute TTL, so subsequent prompts in the same session skip the walk. A 500 KLOC monorepo is still slow on the very first turn — above that scale, an offline-indexed graph is the right answer.
- **High variance per prompt.** The same prompt can win or be neutral depending on whether the model decides to use the path list (e.g. it may ignore the list when it can already answer from `CLAUDE.md`). Statistical wins emerge over a session, not on every single prompt.
- **Not multi-modal.** Code files only — does not index SQL schemas, Jupyter notebooks, papers, or images the way `safishamsi/graphify` does.

If you have a 500+ file repo and want the structural-understanding benefits, install [`safishamsi/graphify`](https://github.com/safishamsi/graphify) — that is the right tool. This hook is the right tool when you want a tiny, no-setup nudge that sharpens the model's first reads on routine prompts and small/medium repos.

## Compatibility

- Tested on Windows 11 Pro with Python 3.14 and Claude Code 2025-Q4 builds.
- Cross-platform: no Windows-specific code.
- Works alongside other UserPromptSubmit hooks; chains via standard Claude Code hook semantics.
- Skips when `<context_pack>` is already present in the prompt (so externally-prepended packs do not get double-wrapped).

## License & provenance

This Python port is original work and is redistributed under the same terms as the rest of your local toolkit.
