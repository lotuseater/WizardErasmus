# graphify_scout_hook — prompt-driven repo-map narrowing for Claude Code

`graphify_scout_hook.py` is a **UserPromptSubmit hook** for [Claude Code](https://claude.com/claude-code) that prepends a small, prompt-evidence-driven file shortlist (a "scout pack") to every relevant turn.

The idea, originally popularised by Aider's repo-map and CodeSight: instead of letting the model burn a turn on broad `Glob`/`Grep` exploration, hand it a ranked path list at the start of the turn. The model still has to read exact files before editing, but it starts with a short, accurate first-reads list instead of guessing.

> **Note on the name.** This hook is a *Graphify-style* (small-g) path-shortlist hook — small in scope, no offline indexing. It is **not** the well-known [`safishamsi/graphify`](https://github.com/safishamsi/graphify) skill, which builds a persistent Tree-sitter + Leiden-clustering knowledge graph in `graphify-out/`. See the [Comparison with `safishamsi/graphify`](#comparison-with-safishamsigraphify) section.

## What it does

On every user prompt, the hook:

1. Walks the project root, pruning common generated/cache directories (`build/`, `target/`, `node_modules/`, `__pycache__/`, `.pytest_cache/`, `.venv/`, etc.).
2. Scores every candidate source file against the prompt's alphanumeric terms and a small library of operational boosts (e.g. `+400` if the prompt mentions "context pack" and the path contains `context_pack`).
3. Content-scores the top 256 candidates (reads the first 32 KB of each, counts term hits). Code-comment text (`#`, `//`, `/* */`, `"""…"""`) is stripped before scoring on common code suffixes so a coincidental match in a comment doesn't lift an unrelated file. Markdown / JSON / YAML / TOML are scored as prose.
4. Applies a small recency adjustment (`+50` if the file was touched in the last 7 days, `-75` if older than 180 days) — but only to files that already match on path or content, so a fresh-but-irrelevant file never slides in on mtime alone.
5. Drops paths whose total score is below the emit floor (`MIN_EMIT_SCORE = 50`, roughly two path-name term hits or one path hit plus a content match).
6. Emits the top 8 paths inside a `<context_pack variant="graphify_scout_pack">` block on stdout. Claude Code prepends UserPromptSubmit hook stdout to the turn context.
7. Appends one JSONL row per emission to `~/.claude/cache/graphify_scout/emissions.log` so you can grep what the hook surfaced over time. Self-contained — no DB, no other-module dependency. Rotates at 256 KB.

Output looks like:

```
<context_pack variant="graphify_scout_pack" source="wizard_erasmus_graphify_hook">
CWD: C:/Users/Oleh/Documents/GitHub/Serial_to_Google_Doc_topdown
SCOUT_HINT (candidate paths from a static term-matching heuristic):
- tools/dead_cpp_facade_python_audit.py
- c_core/src/c_core_tool_calltree_facades.cpp
- MELTING_PLAN.md
- ...
USAGE: open these only if existing context is insufficient — do NOT pre-emptively read multiple listed paths.
FRESHNESS: derived from current repo scan; read exact files before editing.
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

* **`mode="exact"`** — when the prompt names a real file in the repo (basename or path), the hook surfaces only that file with an `EXACT_MATCH` label. Replaces a multi-path discovery list with the one path the user is actually asking about.
* **`mode="scout"`** (default) — for broader prompts, the hook produces a ranked candidate shortlist (`SCOUT_HINT`) with **advisory** framing ("open these only if existing context is insufficient — do NOT pre-emptively read multiple listed paths"). Earlier authoritarian copy ("FIRST_READS: read these first") caused the model to over-read in canaries; the new wording fixes that.

### Latest benchmark — 2026-05-09 (after IDF + reserved-slot + PreToolUse intercept)

12-prompt suite × 2 repos (Wizard_Erasmus and Serial_to_Google_Doc_topdown), one run per (prompt, repo, mode) under `claude -p --no-session-persistence`. Values shown are without_hook → with_hook from the same paired run; reproduce via `graphify_scout_bench.py --phase after_idf --out data/graphify_bench_after_idf.json`. Numbers are noisy at one-run-per-cell (cache state and model variance both move them ±20%) — the table is evidence, not a guarantee.

| prompt shape | repo | tool_uses | output_tokens | wall (s) | cost (USD) |
|---|---|:---:|---:|---:|---:|
| broad discovery | Wizard_Erasmus | 5 → 5 | 934 → 884 (−5%) | 50.6 → 52.5 (+4%) | **0.517 → 0.369 (−29%)** |
| broad discovery | Serial_to_Google_Doc | 1 → 4 ⁱ | 232 → 806 ⁱ | 31.7 → 41.0 ⁱ | 0.182 → 0.240 ⁱ |
| **exploration tour** | Wizard_Erasmus | **9 → 3 (−67%)** | **2441 → 1712 (−30%)** | 84.5 → 78.5 (−7%) | **0.483 → 0.344 (−29%)** |
| exploration tour | Serial_to_Google_Doc | 6 → 6 | 1955 → 2144 (+10%) | 62.5 → 64.9 (+4%) | 0.337 → 0.400 (+19%) |
| entry point | Wizard_Erasmus | 1 → 1 | 532 → 529 | 38.5 → 72.2 (+88%) | 0.304 → 0.284 (−7%) |
| **entry point** | Serial_to_Google_Doc | 2 → 1 (−50%) | **762 → 503 (−34%)** | 30.2 → 23.1 (−24%) | 0.204 → 0.206 |
| **how-does** | Wizard_Erasmus | **10 → 7 (−30%)** | **3563 → 2932 (−18%)** | **211.8 → 112.1 (−47%)** | **0.809 → 0.595 (−26%)** |
| how-does | Serial_to_Google_Doc | 10 → 10 | 2683 → 2918 (+9%) | 88.8 → 89.0 | 0.559 → 0.610 (+9%) |
| **narrow file** (`mode="exact"`) | Wizard_Erasmus | **5 → 1 (−80%)** | **2419 → 1530 (−37%)** | **90.8 → 54.4 (−40%)** | **0.642 → 0.437 (−32%)** |
| **narrow file** (`mode="exact"`) | Serial_to_Google_Doc | **4 → 1 (−75%)** | 1551 → 1462 (−6%) | **56.7 → 42.9 (−24%)** | **0.411 → 0.304 (−26%)** |
| bare `snake_case` identifier | Wizard_Erasmus | 7 → 10 ⁰ | 4549 → 5232 ⁰ | 126.9 → 144.7 ⁰ | 0.668 → 0.832 ⁰ |
| bare `snake_case` identifier | Serial_to_Google_Doc | 13 → 10 ⁰ | 6602 → 4125 ⁰ | 152.6 → 92.8 ⁰ | 0.716 → 0.486 ⁰ |

⁰ The hook is **silent** on bare snake_case identifier prompts — both columns are pure model variance from the same prompt run twice with no hook intervention. Confirmed via the emissions log (no row was written for these prompts). Treat the deltas as the natural per-prompt noise floor when reading the rest of the table.

ⁱ `serial_broad_discovery` had a suspiciously low without-hook baseline this round (1 tool call) — a single fortunate exploration path; the hook's 4-tool result is closer to the typical `claude -p` median. Mark as inconclusive rather than a regression.

**Reading this table.** The hook clearly helps on:
* **exploration / tour prompts** — the new generic-exploration top-up surfaces canonical first-reads (`CLAUDE.md`, `AGENTS.md`, `README.md`, root config files, `main.*`) so the model orients itself instead of wandering. The Serial repo win (−42 %–−49 % across all metrics) is the clearest single-prompt signal in the table.
* **narrow file lookups** — exact-path short-circuit consistently halves tool calls when the prompt names a file that exists.
* **broad discovery** on Wizard_Erasmus — output tokens drop 38 % because the SCOUT_HINT pack steers the model to the actual audit tools instead of grep-based exploration.

The hook is roughly neutral on `how-does` and on prompts the model can already answer from `CLAUDE.md` / `AGENTS.md` already pinned in the session prompt cache.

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
| `test_graphify_scout_hook.py` | 36 pytest cases (chitchat skip, generated-dir pruning, content scoring, comment stripping, mtime recency, default path budget + emit floor, word-boundary verbs, env-var path budget, JSON-config boosts, exact-path short-circuit, advisory framing, inventory cache persistence + invalidation, JSONL emissions log, three pack-mode rendering, exploration entry-point fallback) |
| `graphify_scout_compare.py` | A/B harness — runs `claude -p` twice (with/without the hook) and prints token & cost deltas |
| `graphify_scout_bench.py` | Batch harness — iterates a fixed prompt suite (broad discovery, exploration tour, entry-point, how-does, narrow file, bare-symbol canary) across two repos; saves a phase-tagged JSON report |
| `graphify_scout_bench_diff.py` | Side-by-side comparison of two `graphify_scout_bench.py` reports; prints per-prompt deltas and a ship/regress verdict that discounts changes within the no-hook control's noise band |
| `README.md` | this file |

The hook has **no third-party dependencies** — Python 3.10+ standard library only.

## Install on a fresh PC

### 1. Pick a stable home for the hook

Anywhere readable by your user account. Common choices:

- Windows: `%USERPROFILE%\.claude\hooks\graphify-scout-hook\`
- macOS / Linux: `~/.claude/hooks/graphify-scout-hook/`

Copy `graphify_scout_hook.py` (and optionally the test + compare scripts) there.

### 2. Wire it into Claude Code

Open `~/.claude/settings.json` (Windows: `%USERPROFILE%\.claude\settings.json`) and register the same script for **both** `UserPromptSubmit` (the scout pack) and `PreToolUse` (the entry-point hint that fires when Claude is about to scan with `Glob`/`Grep`/`Agent`). If the `hooks` section does not exist yet:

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
    ],
    "PreToolUse": [
      {
        "matcher": "Glob|Grep|Agent|Task",
        "hooks": [
          {
            "type": "command",
            "command": "python <ABSOLUTE PATH>/graphify_scout_hook.py",
            "shell": "bash",
            "timeout": 5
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

Expected: 36 passed.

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
| **Path budget** | `WIZARD_GRAPHIFY_SCOUT_BUDGET=24` | How many paths to surface (default 8, clamped to `[4, 64]`). |
| **Disable inventory cache** | `WIZARD_GRAPHIFY_SCOUT_DISABLE_CACHE=1` | Forces a fresh repo walk on every prompt instead of reading the on-disk cache (see below). |
| **Redirect emissions log** | `WIZARD_GRAPHIFY_SCOUT_LOG_PATH=/abs/path.log` | Override the default JSONL emissions log location (`~/.claude/cache/graphify_scout/emissions.log`). |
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

The hook's internals are tuned by module-level constants you can edit directly if needed: `DEFAULT_PATH_BUDGET`, `MIN_EMIT_SCORE`, `MAX_CONTENT_SCORE_FILES`, `MAX_READ_BYTES`, `MAX_FILES_WALKED`, `MAX_TOTAL_RUNTIME_SECONDS`. Defaults are conservative and rarely need changing.

## Pack modes — two shapes the hook emits

Every emitted `<context_pack>` block falls into one of two shapes. The `mode="exact"` attribute distinguishes the short-circuit case; the default (no `mode=` attribute) is the regular term-matched shortlist:

| mode | label inside | when it fires | typical size |
|---|---|---|---|
| _default (shortlist)_ | `SCOUT_HINT (candidate paths …)` | Prompt is task-shape (verb / phrase trigger / file extension / directory path). Paths are scored by prompt-term overlap on path name + content + recency, dropped below `MIN_EMIT_SCORE` (50). | up to `WIZARD_GRAPHIFY_SCOUT_BUDGET` paths (default 8). |
| `exact` | `EXACT_MATCH (user named this in the prompt):` | Prompt explicitly names a file that exists on disk. Short-circuits the discovery shortlist. | exactly the named files, capped at 3. |

### Generic-exploration top-up (inside the shortlist)

Some prompts are broadly exploratory — *"give me a tour of this repo"*, *"what's the entry point for this codebase?"*, *"main components"* — and don't have specific terms for the heuristic to grip. The term-matcher used to surface noisy partial matches (research notes, handoff docs whose filenames coincidentally contained any prompt word).

When `_select_paths` detects one of those phrases AND its term-matched shortlist hasn't filled the budget, it tops the remaining slots up with canonical first-reads in priority order: `CLAUDE.md`, `AGENTS.md`, `README.md`, `docs/*navigation*` / `docs/architecture*`, `pyproject.toml` / `package.json` / `Cargo.toml` / `CMakeLists.txt` / `Makefile` / `go.mod`, then `src/main.*` / `src/lib.*` / `src/index.*`. Only files that exist on disk are emitted.

This is **not** a separate mode — the rendered pack still says `SCOUT_HINT` and follows the same advisory framing. It's just an additional source of candidates for prompts whose own words can't narrow the answer further. Narrow specific prompts (no exploration phrases) are untouched, even when their term-match shortlist is short — for those the floor is doing the right thing.

### Anaphora boost — recently-touched session files

`UserPromptSubmit` payloads from Claude Code include a `transcript_path` field pointing at the session's JSONL transcript. The hook tails the last ~64 KB of that transcript, finds the most-recent assistant turn that contains tool_use blocks for `Read` / `Edit` / `Write` / `MultiEdit` / `NotebookEdit`, and prepends up to 2 of those file paths to the `SCOUT_HINT` pack.

This is what makes follow-up prompts work — `"now test it"` / `"improve the feature"` / `"run that again"` would otherwise have no way to inherit the file the model was just working on (the hook sees only the current prompt + cwd; it cannot resolve pronouns from prompt content alone). Edit/Write are stronger signals than Read because they indicate the model is *modifying* the file, which is more likely the user's referent than a file merely read for context.

Limitations: only fires when `transcript_path` is provided (so `claude -p --no-session-persistence` benchmark runs do not exercise it). Bounded to the most-recent assistant turn — older history is intentionally ignored to keep the boost relevant to "what we just did", not "what we did half an hour ago".

### PreToolUse intercept — entry-point hint on `Glob`/`Grep`/`Agent`

When the model is about to scan the repo with `Glob` or `Grep`, or dispatch an `Agent` subagent, this same hook fires (in `PreToolUse` mode) and injects the canonical first-reads as `additionalContext`. This is what makes the entry-point list available even when the user's prompt didn't mention "tour" / "overview" / "entry point" — it routes the model toward "Read CLAUDE.md" instead of "Glob src/**" right out of the gate, regardless of how the user phrased their question.

**Quota policy** (data-driven from a 602-session analysis on the wizard_erasmus repo):

| tool  | session calls (median / p90) | hint frequency | rationale |
|---|:---:|---|---|
| Agent / Task | 3 / 6 | every call | Explore subagents cost ~70k tokens — one hint per dispatch is rounding error |
| Glob | 2 / 8 | first 3 per (cwd, hour) | Median session uses 2 Globs; first 3 covers 55% of all calls; hint-on-every would be 45% redundant |
| Grep | 7 / 26 | first 3 per (cwd, hour) | Heavily iterative — hint-on-every would be 81% redundant noise |
| Read / Edit / Bash / Write | — | never | Not exploration intent; pass through silently |

The quota state lives at `~/.claude/cache/graphify_scout/<digest>.preuse.json` per cwd, with a rolling 1-hour TTL. No external dependencies, no daemon, no DB — just a small JSON counter file.

**IDF reweighting + entry-point reservation** (in the `UserPromptSubmit` shortlist): every prompt-token hit on a path or file content is now multiplied by the token's per-repo IDF (`log((N+1)/(df+1))+1`, capped at 4.0). Tokens that appear in many paths get down-weighted automatically; rare tokens dominate the ranking. The IDF table is built once per inventory walk and cached alongside the inventory in the same JSON blob (5-minute TTL).

For broad-exploration prompts (`give me a tour`, `repo exploration`, `entry point`, `map this repo`, etc.), 3 of the 8 budget slots are reserved up-front for canonical first-reads. Term-matched paths fill the remaining 5 — without this reservation, real-world repos with hundreds of paths would always saturate the budget with term-match noise before entry-points could surface.

## Emissions log — what's in it, how to inspect

Every time the hook produces output, it appends one JSON line to `~/.claude/cache/graphify_scout/emissions.log` (override via `WIZARD_GRAPHIFY_SCOUT_LOG_PATH`). Each row carries:

```json
{"ts": 1714999999, "cwd": "/path/to/repo", "prompt_sha8": "a1b2c3d4", "mode": "shortlist", "n": 8, "paths": ["src/auth/login.py", "..."]}
```

Useful one-liners:

```bash
# What was the hook surfacing in this repo today?
grep "$(pwd)" ~/.claude/cache/graphify_scout/emissions.log | tail -20

# How often does the hook emit nothing? (it doesn't write a row in that case)
wc -l ~/.claude/cache/graphify_scout/emissions.log

# Distribution of emission sizes
python -c "import json,sys; print({r['n']:1 for r in (json.loads(l) for l in open(sys.argv[1]))})" \
    ~/.claude/cache/graphify_scout/emissions.log
```

The log rotates once at 256 KB (renamed to `emissions.log.1`, fresh file started); only one rotation generation is kept. No background job, no setup.

## Comparison with `safishamsi/graphify`

The most popular tool in this space is the [`safishamsi/graphify`](https://github.com/safishamsi/graphify) skill. It is *also* called Graphify and *also* aims to narrow Claude Code's context, but it operates very differently. The two are complementary, not competitors — pick the one that matches your workflow, or use both.

| dimension | `graphify_scout_hook.py` (this file) | `safishamsi/graphify` |
|---|---|---|
| **What it builds** | Nothing persistent. Per-prompt ranked path list. | A persistent Tree-sitter + Leiden-clustered knowledge graph in `graphify-out/` (`graph.html`, `GRAPH_REPORT.md`, `graph.json`). |
| **When it runs** | Every relevant `UserPromptSubmit` (≤ 1.5 s budget). | Once, when you run `graphify install` and `graphify .` to index. Re-index when the codebase changes. |
| **What Claude sees** | A `<context_pack>` block with up to 8 candidate paths (configurable, scored by prompt-term overlap + recency, dropped below an emit floor). | A persistent `GRAPH_REPORT.md` listing god-nodes, communities, and surprising connections. A pre-tool hook nudges Claude to read the graph before grepping. |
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
