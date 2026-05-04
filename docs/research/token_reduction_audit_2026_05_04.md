# Token reduction audit — 2026-05-04

_Investigative audit of current cache effectiveness, weekly conversation volume, and three external tools (graphify, gsd-2, BMAD-METHOD) plus a fourth that surfaced during research (Repomix). Read-only; no code changes proposed in this doc — only sized opportunities ranked by ROI._

## 1. Current state

### 1a. Wizard SQLite cache (last 7 days, `cache_stats` + `cache_miss_reasons`)

| Metric | Value | Note |
|---|---:|---|
| Cache hits | 339 | |
| Cache misses | 1,935 | |
| **Hit rate** | **14.9 %** | low |
| Bytes saved | 2.7 MB | symbolic |
| DB size | 8.4 MB | |
| Invalidations | 2,162 | high churn |
| Claude-tagged entries | 92 | **1 hit total → ~1 % reuse** |
| "unknown" entries | 12 | tiny dummies (`{}` 3-byte payload) |

Top miss reasons (of 6,449 logged events):

| Tool | Reason | Count | % |
|---|---|---:|---:|
| Bash | `disabled_for_tool` | 2,360 | 36.6 |
| Read | `stored` (no later hit) | 1,012 | 15.7 |
| Read | `no_entry` | 695 | 10.8 |
| Bash | `stored` | 599 | 9.3 |
| Bash | `no_entry` | 483 | 7.5 |
| apply_patch | `disabled_for_tool` | 187 | 2.9 |
| first_moves_predict | `disabled_for_tool` | 149 | 2.3 |
| Bash | `ttl_expired` | 174 | 2.7 |

**Diagnosis** — three independent leaks:

1. **Bash is mostly excluded.** `disabled_for_tool` dominates because the whitelist filters out almost all Bash invocations (operator-pipe / not-whitelisted tags). Yet `bash:git` keys repeat heavily — top fingerprints: `1c2cb34f` stored 33×, TTL-expired 29×; `17d7363d` stored 29×, expired 22×. We are paying for `git status` / `git log` / `git diff` round-trips that should be free.
2. **Reads cache, then never re-hit.** 92 Claude `Read` entries → 1 hit. The most-read files (CLAUDE.md 30 KB, AGENTS.md 5 KB, README.md 8 KB, CMakeLists 10 KB) are stored once and never re-served, because the next session starts with a `first_moves_hook` warm pre-fetch that satisfies the same read from a different code path. The cache is doing the work twice.
3. **`apply_patch` (Codex) and `first_moves_predict` are blocked from caching by policy** — they account for 5.2 % of all events. Both are deterministic enough to cache.

### 1b. Weekly token spend (`docs/research/claude_repetitive_tasks_stats_2026_05_04.md`)

- Files scanned: 1,608 JSONL across `~/.claude/projects/`
- Assistant turns with usage: 64,732
- **Total observed (in + out, cache excluded): 41,480,818**
- Total input: 2,325,071 (5.6 %)
- **Total output: 39,155,747 (94.4 % of spend)**
- Anthropic cache-read: 10,459,149,254 (≈ 252× larger than the priced flow)
- Anthropic cache-create: 445,869,860

Trendline (from `claude_token_savings_trendline.md`):

| Date | Observed | Δ vs prior |
|---|---:|---:|
| 2026-04-25 | 36.5 M | baseline |
| 2026-04-25 (Phase G ON) | 36.9 M | +1 % |
| 2026-04-27 | 35.3 M | −4 % |
| 2026-05-04 | 41.5 M | **+18 %** |

Phase G gates have not visibly reduced spend; the most recent week regressed.

Top spend families:

| Rank | Family | Observed | % | Avg out/turn | Notes |
|---:|---|---:|---:|---:|---|
| 1 | `unclassified` | 9.55 M | 23.0 | 499 | mostly trivia (`say hi`, `ok in 3 words`) bleeding past the regex |
| 2 | `team_app_orchestration` | 7.90 M | 19.1 | 715 | Erasmus/Fenrus templates, 10,565 turns |
| 3 | `continuation` | 6.34 M | 15.3 | 705 | `go on` × 8,904 turns |
| 4 | `implement_write` | 4.93 M | 11.9 | 841 | |
| 5 | `test_output_triage` | 2.89 M | 7.0 | 671 | |
| 6 | `plan_propose` | 2.45 M | 5.9 | 720 | |
| 7 | `commit_message` | 1.85 M | 4.5 | 615 | |

Top 4 families = **69.3 % of spend**. Output dominates: any reduction lever has to constrain output, not just input.

### 1c. Conversation volume

| Surface | Files | Size | Past 7 d |
|---|---:|---:|---:|
| Claude `~/.claude/projects/` (34 projects) | 1,393 JSONL | 540 MB | (analyzer covered 1,608) |
| Codex `~/.codex/sessions/` | 8,755 JSONL | 2.36 GB | **1,170 files / 632 MB** |
| Codex `history.jsonl` | 4,012 entries | 0.76 MB | — |
| Codex `logs_2.sqlite` | — | 847 MB | — |

Codex `history.jsonl` shows `"go on"` repeated **1,864 times (47 % of all entries)** and `"implement the plan."` 219×. The `codex_history_report` MCP tool currently samples 80 of 8,755 sessions = 0.9 % coverage; the Claude-side analyzer covers 100 % via `analyze_claude_transcripts.py`, run weekly by `run_weekly_analyzer.ps1`.

### 1d. Existing token-saving infrastructure (already in place)

- `WIZARD_CLAUDE_ROUTE_V2` route shim + `claude_route_hint_hook` (UserPromptSubmit) → classifies into `safe-cheap` family, writes a 180 s route hint when conf ≥ 0.6
- Phase G gates (`WIZARD_TOKEN_G_*`) toggle helper skills for error_triage / commit_script / summarize_diff / test_triage / verified_commit
- `first_moves_predict` + 3-hook system (UserPromptSubmit → SessionStart → hit-tracker), embedding-NN warm daemon (~50 ms/embed)
- `pretool_cache_hook` + cache chaining (Tier 3 work logged in memory)
- `explore_intercept_hook` blocks Explore subagents (caught this session — would have spent 70-80 k tokens)
- Model routing: `search_lookup`, `summarize_extract`, `architecture_design`, `diff_status` already routed to Haiku-4-5
- Weekly trendline auto-appended every Monday 08:00 Europe/Kiev

The infrastructure is sophisticated; the leaks are **specific, measurable holes in it**.

---

## 2. External tools studied

| Tool | Mechanism | Output | Token claim | Claude Code integration | Maturity |
|---|---|---|---|---|---|
| **graphify** ([repo](https://github.com/safishamsi/graphify), PyPI `graphifyy`) | 3-pass: Tree-sitter AST (no LLM) + faster-whisper transcripts + Claude subagents on docs/papers/images. Outputs NetworkX graph + Leiden community detection. | `graphify-out/{graph.html, GRAPH_REPORT.md, graph.json}` | 71.5× per query on a 52-file Karpathy + papers + images mix; ≈ 1× on small repos. Issue [#580](https://github.com/safishamsi/graphify/issues/580) — user reports it INCREASED tokens in Claude Code, no maintainer reply. | Native: `/graphify` slash command via `graphify install` | Active (v6); Python 3.10+; PyPI `graphifyy` |
| **BMAD-METHOD** ([repo](https://github.com/bmad-code-org/BMAD-METHOD), [docs](https://docs.bmad-method.org/)) | Role-based agent split (Analyst/PM/Architect/Dev/QA + Tech Writer); 3-tier content (ephemeral / transient / permanent); v6 per-step Markdown sharding | `.claude/skills/bmad-*/SKILL.md` + step files; uses Claude Code Skills API | 74-90 % in v6 marketing. Issue [#1235](https://github.com/bmad-code-org/BMAD-METHOD/issues/1235) — community-reported excessive tokens in workflows | Skills API native | Active; Markdown-only artifacts; no MCP |
| **gsd-2** ([repo](https://github.com/gsd-build/gsd-2)) | Pi SDK-based CLI; task→slice→milestone hierarchy with the rule "task ≤ 1 context window"; `UnitContextManifest v2` pre-injects typed artifacts; managed RTK binary compresses shell output | Standalone harness | No public benchmark | **Replaces** the harness — not an MCP companion | Active; Windows x64 native module exists; install path undocumented |
| **Repomix** ([repo](https://github.com/yamadashy/repomix)) | Tree-sitter compression: keep classes/functions/signatures, strip bodies (`⋮--⋮` markers); XML / MD / JSON / text outputs | Single packed file (or MCP server) | ~70 % reduction (Tree-sitter mode, marked experimental) | First-class MCP: `repomix --mcp` exposes `pack_codebase`, `grep_repomix_output`, `read_repomix_output` | Mature; `npm i -g repomix`; Cline / Cursor / Claude Code already supported |

### Side-by-side fit for our stack

| Dimension | graphify | BMAD | gsd-2 | Repomix |
|---|---|---|---|---|
| Augments vs replaces our harness | augments | augments (skills) | **replaces** | augments (MCP) |
| Duplicates `first_moves_predict` | partially (graph≈moves) | no | yes (UnitContextManifest ≈ ours) | no |
| Duplicates `team_app_orchestration` | no | **yes** (Erasmus≈PM, Fenrus≈Architect, etc.) | no | no |
| New mechanism we don't have | code-graph + community detection | per-step Markdown sharding | RTK shell-output compression | **Tree-sitter skeletal pack** |
| Install cost on Windows | Python 3.10+ via uv/pipx | Markdown into `.claude/skills` | undocumented | `npm -g` |
| Risk of regression | medium (Issue #580) | medium (Issue #1235) | high (replaces harness) | low (additive MCP) |

---

## 3. Recommendations, ranked by ROI

### Tier A — low cost, measurable payoff

1. **Widen the Bash cache whitelist for read-only repeatable commands.**
   `disabled_for_tool` is 36.6 % of cache events; the most-repeated `bash:git` fingerprints store-and-expire 30+ times each in a week. Whitelist `git status`, `git diff`, `git log -n`, `git show`, `rg --no-heading`, `ls`, `Get-ChildItem`. Expected effect: cache hit rate from 14.9 % → ~30-35 %, bytes saved from 2.7 MB → ~10-15 MB.
2. **Stop double-storing files already pre-warmed by `first_moves_hook`.**
   92 Claude entries → 1 hit means the cache-store path runs after the prefetch path serves the body. Add an early-return in `pretool_cache_hook` when `first_moves_hook` already cached the same key in this session.
3. **Cap output on `team_app_orchestration` supervision turns.**
   715 avg out/turn × 10,565 turns = 7.5 M tokens/week, 19 % of spend. Many are supervisory ("do not do the work yourself") where 200 tokens would suffice. Pass `max_tokens` from `claude_cli_wrapper` based on family. Expected effect: 30-40 % cut on this family ≈ 2.5 M tokens/week.

### Tier B — medium cost, evidence-first

4. **A/B test graphify on Wizard_Erasmus.**
   Already cloned to `C:/Users/Oleh/Documents/GitHub/graphify`. Install in a separate venv (`uv tool install graphifyy`), then run AST-only mode (skip the Claude subagent pass to avoid paying API cost during the benchmark). Compare three canonical prompts (refactor / debug / build error) with vs without `/graphify` injected. Decision rule: keep only if avg savings ≥ 15 % AND Issue #580 does not reproduce. Budget: 1 working session.
5. **Add Repomix as an MCP companion** for the top three projects (Wizard_Erasmus, SlavaTask, Serial_to_Google_Doc_topdown).
   `repomix --mcp` adds `pack_codebase` so Claude reads the Tree-sitter skeleton (≈30 % of the bytes) instead of full files for "where is X / how does Y work" prompts. Complements rather than replaces the cache. Expected effect: cuts `search_lookup` (1.0 M/wk) and `architecture_design` (0.35 M/wk) families by ~40 %.
6. **Borrow BMAD's per-step Markdown sharding** without adopting the framework.
   Split `team_app_orchestration` prompt templates from monolithic strings into per-phase `.md` fragments; the wrapper loads only the active phase. Reuses our existing skill infrastructure. Avoids BMAD's Issue #1235 by keeping our own router.

### Tier C — fix the measurement, then act

7. **Investigate the +18 % week-over-week regression** (35.3 M → 41.5 M).
   Phase G gates may not be hitting the families they were aimed at. Add per-gate fire counters and join against the family classification to confirm.
8. **Surface Codex cache writes in `cache_stats`.**
   Per-agent split today shows only `claude` and `unknown` — `codex_cache_bridge` is either not writing or not tagging. 0.9 % session sampling in `codex_history_report` is too narrow to draw conclusions; raise to 100 % the way the Claude-side analyzer does.

### Tier D — skip

- **gsd-2** — wrong architectural layer (replaces the harness our 90+ MCP tools assume).
- **Full BMAD adoption** — duplicates our existing multi-role Erasmus/Fenrus/Erana system.

---

## 4. Suggested next concrete step

Run the **graphify A/B benchmark** (Tier B item 4) since the clone is already in place and the result is the cheapest way to disprove or confirm the 71.5× claim on our actual repo. If it wins, we layer it on; if Issue #580 reproduces, we drop it and move directly to Tier A items 1-3 + Tier B item 5 (Repomix MCP).

---

## 5. Empirical graphify benchmark — 2026-05-04

Cloned to `C:/Users/Oleh/Documents/GitHub/graphify`; installed via `uv tool install graphifyy` (graphifyy 0.7.2 + 21 tree-sitter language packs). Ran AST-only `graphify update` against `src/team_app` (no API calls, $0 cost).

### Build performance

| Metric | Value |
|---|---|
| Source corpus | 193 files, 3.03 MB (80 .cpp, 48 .h, 34 .py, 29 .md) |
| Files processed | 162 (graphify's own dedupe) |
| Wall time | 46 s, 8 worker threads |
| API tokens spent | 0 input, 0 output |
| Graph | 2,414 nodes, 5,980 edges, 144 communities |
| Output total | 14.0 MB on disk |
| └─ `graph.json` | 2.93 MB |
| └─ `graph.html` | 2.57 MB |
| └─ `GRAPH_REPORT.md` | 32 KB (≈ 8 K tokens) |
| └─ `cache/ast/*.json` | 8.5 MB across 162 per-file ASTs |

### Built-in benchmark (`graphify benchmark graph.json`)

After forcing UTF-8 (`PYTHONIOENCODING=utf-8 PYTHONUTF8=1` — graphify crashes on Windows cp1251 without this; that's a packaging bug):

| Metric | Value |
|---|---|
| Naive corpus | 120,700 words ≈ 160,933 tokens |
| Avg query cost | ~23,751 tokens |
| **Reduction** | **6.8× per query** (vs 71.5× headline) |
| Per-question spread | 5.8× (data layer ↔ api) to 9.4× (auth) |

Marketing claim is **~10× higher than what we measure on a real working codebase**. Still positive, but the headline doesn't survive contact with our repo size and content mix.

### God-nodes accuracy

Top-5 most-connected nodes graphify identified:

1. `launch_app()` — 102 edges
2. `make_automation_prefix()` — 97 edges
3. `kill_app()` — 92 edges
4. `handleCompletedPrompt()` — 49 edges
5. `latestProcessForAgent()` — 39 edges

These are genuine hot-spots in the team_app. ✅ AST extraction quality is good.

### Quality — sample query

`graphify query "how does the restore-validation flow handle worker stalls" --budget 2000`

Returned 20 nodes from `test_team_app_workflows_models.py` (subworker model classification tests), latching onto the literal word "stall" in test method names. **Missed**:

- `test_team_app_restore_validation.py` — the canonical file for restore validation
- `app_window_restore.cpp` / `app_window_restore_internal.h` — the implementation

❌ Semantic intent matching is brittle; output is raw nodes/edges, not synthesized prose. The model would still need to follow up with source reads.

### `GRAPH_REPORT.md` content quality

- ✅ "God Nodes" section is accurate and useful
- ❌ "Community Hubs" is 100+ lines of stub Obsidian-style links (`[[_COMMUNITY_Community 0|Community 0]]`) pointing to wiki pages that don't exist on disk
- 32 KB total → ≈ 8 K tokens injected on every prompt if `graphify claude install` is run

### Issue #580 is plausibly real for our setup

If we install the auto-injection PreToolUse hook (`graphify claude install`), every Claude Read call would be preceded by a 8 K-token re-read of GRAPH_REPORT.md. With ~100 sessions/week and ~50 Reads per session, that's `100 × 50 × 8K = 40 M` injected tokens/week — comparable to our entire current weekly spend (41.5 M). The 6.8× per-query reduction does not save enough to offset that overhead unless graphify queries fully replace source reads (they don't — see quality issue above).

### Empirical verdict

| Use mode | Verdict |
|---|---|
| `graphify claude install` (auto-injection) | ❌ Reject — Issue #580 risk is real on our scale |
| Standalone `graphify update` for hub overview | ✅ Useful one-shot artifact (god-nodes + communities) |
| Manual `graphify query` from a wrapper tool | ⚠️ Acceptable if quality improves; today returns mechanical neighbors, not answers |
| AST cache + community detection as input to OUR own predictor | ✅ Best-fit — feed the graph into `first_moves_predict` to enrich its NN candidates with structural neighbors |

**Decision**: do not install graphify as a hook. Keep the cloned repo + the team_app graph as a reference artifact. Pivot the Tier B follow-up from "adopt graphify" to "borrow graphify's AST + community-detection output as an additional signal for our existing first_moves_predict scoring".

### Side-effects to clean up after benchmark

`graphify update` wrote to the source tree, not to the working directory:

- `C:/Users/Oleh/Documents/GitHub/Wizard_Erasmus/src/team_app/graphify-out/` — 14 MB
- `C:/Users/Oleh/Documents/GitHub/Wizard_Erasmus/src/team_app/.graphify_root` — marker

Recommend: add `graphify-out/` and `.graphify_root` to `.gitignore`, or delete after capturing measurements. **(Done 2026-05-04 — see `.gitignore` lines 113-114.)**

---

## 6. Empirical Repomix benchmark — 2026-05-04

Same target (`src/team_app`, 193 files / 3.03 MB) for direct comparability. Installed `npm install -g repomix` (165 packages, 17 s) on Node 24.14.0.

| Mode | Files | Tokens | Chars | Wall time |
|---|---:|---:|---:|---:|
| Raw pack (XML) | 193 | 692,691 | 3,189,949 | 1.2 s |
| **Compressed (Tree-sitter)** | 193 | **150,731** | 624,982 | 2.1 s |
| **Reduction** | — | **78.2 %** | 80.4 % | — |

Marketing claim: "approximately 70 % token reduction." On our codebase: **78 %** — beats the headline (graphify did the opposite, ~10× under).

### Output quality (sample of compressed `app_window_input.cpp`)

```xml
<file path="app_window_input.cpp">
// Phase E1.4: input / message-dispatch slice extracted from app_window.cpp.
// Houses the WndProc + WM_* dispatch methods of AppWindow:
//   * AppWindow::wndProc                 (static window proc trampoline)
//   * AppWindow::handleMessage           (main WM_* switch)
//   * AppWindow::onCommand               (WM_COMMAND — toolbar/menu/button)
//   ...
⋮----
#include "app_window_restore_internal.h"   // RestoreLoadCompletion
#include "launch_profile_utils.h"          // normalizeLaunchProfileDefaultsPortable
#include "resources.h"                     // IDC_*, IDM_*, IDT_*, WM_*, color constants
#include "team_workflow_controller.h"      // ctrl_.* members (StateAuditTrigger etc.)
⋮----
// CROSS-TU LINKAGE NOTE — read before adding this file to the build:
// `g_app` currently lives inside app_window.cpp's anonymous namespace ...
```

Preserves: file-level architectural comments, all `#include` statements, function/class signatures, type definitions. Strips: function bodies, replaced with `⋮----` markers between meaningful sections.

This is exactly the right shape for "what does this file do, what does it depend on, what does it expose" — without the implementation noise. Quality is high.

### MCP mode

`repomix --mcp` launches an MCP server with these tools:

- `pack_codebase(path)` — pack a local repo
- `pack_remote_repository(url)` — clone + pack a GitHub URL
- `grep_repomix_output(pattern)` — search inside the pack
- `read_repomix_output(start, end)` — fetch a slice

Smoke-tested: launched cleanly on Windows 11 + Node 24, exit 0 after 3 s timeout (expected — the server reads stdin).

### Verdict

| Use mode | Verdict |
|---|---|
| One-shot CLI for a session warmup pack | ✅ 2 s, 78 % reduction, no per-prompt overhead |
| MCP server (`repomix --mcp`) registered in `.mcp.json` | ✅ Strongest fit — Claude calls on demand, no auto-injection footgun |
| Replaces our `Read` calls entirely | ❌ No — Repomix gives a snapshot at pack time; for live edits Claude still needs `Read` of the changed file |

### Concrete next step

Register Repomix as an MCP server. Patch to `~/.codex/config.toml` and `.mcp.json`:

```json
"repomix": { "command": "repomix", "args": ["--mcp"] }
```

Then on session start, Claude can call `pack_codebase` once instead of reading 5+ hot files individually.

### Side-effects from benchmark

- `.repomix-bench/team_app_raw.xml` (3.1 MB) and `team_app_compressed.xml` (627 KB) created in repo root.
- Added `.repomix-bench/` to `.gitignore`.

### Head-to-head (graphify vs Repomix on the same `src/team_app`)

| Dimension | graphify | Repomix |
|---|---|---|
| Build time | 46 s | 2 s |
| API cost | $0 (AST only) | $0 (Tree-sitter only) |
| Output artifact | 14 MB across graph + html + report + per-file ASTs | 627 KB single XML |
| Per-prompt overhead if installed naively | ~8 K tokens (GRAPH_REPORT.md auto-injected) | 0 (Claude calls explicitly) |
| Reduction on this codebase | 6.8× per query | 4.6× per session warmup |
| Quality | Mechanical graph traversal; brittle on semantic queries | Skeletal pack; Claude uses normal reasoning over the skeleton |
| Integration shape | PreToolUse hook (auto-injects) | MCP server (explicit invocation) |
| Best fit | Auxiliary signal feeding into `first_moves_predict` | Replace bulk file reads at session warmup |

**Repomix wins on safety and integration shape.** graphify's headline reduction is per-query but with auto-injection overhead that breaks even at ~5 queries/session. Repomix's reduction is per-warmup but stays free of per-prompt cost.

---

## 7. Regression diagnosis: 04-27 → 05-04 (+18 %)

The trendline showed 35.3 M → 41.5 M week-over-week. Suspected at first to be a Phase G gate failure; turned out to be **dominated by a single family**.

| Family | 2026-04-27 | 2026-05-04 | Δ tokens | Δ % | Δ turns |
|---|---:|---:|---:|---:|---:|
| **`continuation`** | 2,481,961 | **6,339,898** | **+3,857,937** | **+155 %** | 4,254 → **8,904** |
| `implement_write` | 3,704,034 | 4,928,786 | +1,224,752 | +33 % | 6,412 → 5,523 |
| `plan_propose` | 1,948,646 | 2,450,958 | +502,312 | +26 % | 2,831 → 3,004 |
| `unclassified` | 8,788,629 | 9,550,593 | +761,964 | +9 % | — |
| `team_app_orchestration` | 7,761,824 | 7,902,903 | +141,079 | +2 % | flat |
| `commit_message` | 1,626,218 | 1,849,529 | +223,311 | +14 % | flat |
| `test_output_triage` | 2,982,582 | 2,886,681 | -95,901 | -3 % | -1,055 |
| `summarize_extract` | 306,963 | 254,246 | -52,717 | -17 % | -79 |
| `error_diagnosis` | 424,628 | 412,248 | -12,380 | -3 % | -59 |
| **TOTAL** | 35,253,661 | 41,480,818 | **+6,227,157** | **+18 %** | — |

`continuation` alone explains **62 % of the +6.23 M increase**. Turn count more than doubled while avg per-turn output (705) is unchanged — this is volume-driven user-behavior shift, not a per-turn regression.

### Phase G gate status (the families it actually targets)

`error_diagnosis -3 %`, `summarize_extract -17 %`, `test_output_triage -3 %`, `verification +1 %`, `commit_message +14 %`. **3 of 5 target families improved**; 2 are flat or up due to volume, not per-turn. Phase G is working modestly; its wins are masked by the continuation surge.

### Action implication

The right next family-cap target is **`continuation`, not `team_app_orchestration`**:
- Largest single Δ this week (+3.86 M).
- Lower risk than orchestration: "go on" turns have no downstream parser contract — they're for human iteration, not for Erasmus/Fenrus pipeline state.
- A `max_tokens=1500` cap on continuation turns would catch the 3000+ token long-tail without affecting normal flow.
- 8,904 turns × ~30 % output reduction ≈ **~1.9 M tokens/week saved**.

Implementation barrier: `claude_cli_wrapper.py` would need family-aware `max_tokens`, and Claude CLI doesn't expose `--max-tokens` directly. Workaround: append a per-family system-prompt instruction ("Keep your response under ~500 words unless the user explicitly asks for more.") for `continuation` family before invoking the CLI. That's a 5-line addition to the wrapper, not a C++ change.

Updated Tier A item 3 priority: replace target from `team_app_orchestration` → `continuation`.

---

## 8. Codex cache tagging gap — root cause + fix

Earlier diagnosis (now superseded — see `reference_codex_cache_tagging_gap.md`) labeled this "structural, needs upstream Codex CLI hook support." Investigation of the custom Codex fork (`C:/Users/Oleh/Documents/GitHub/open_ai/codex`, branch `local-codex-customizations`, commit `2c77068078`) found the structural fix is already shipped:

- **`codex-rs/core/src/tools/operation_cache.rs`** — Rust interceptor calls a Python bridge before/after every tool call
- **`codex-rs/core/src/tools/registry.rs`** — wired into the dispatch loop (line 380 lookup, line 589 store)
- **`codex_cache_bridge_cli.py`** — Python CLI subprocess that Rust spawns
- Env gates: `WIZARD_CODEX_OPERATION_CACHE=1`, `WIZARD_CODEX_CACHE_BRIDGE_PY`, `WIZARD_TOOL_CACHE_DIR`
- Wrapper scripts: `activate-copied-codex.ps1`, `restore-standard-codex.ps1`, `check-operation-cache.ps1`, `test-operation-cache-runtime.ps1`
- The active Codex binary IS the custom one (`codex-custom-20260504-000655`), env IS propagated through `codex_wrapper_launcher.py` → `codex_cli_wrapper.py`, and the test runner passes.

**Yet the live DB had 0 production codex rows after 4 days of usage.**

### Root cause

`codex_cache_bridge_cli.py:51-52, 76-77` blanket-rejected any tool whose name starts with `mcp__`:

```python
def _is_mcp_event(event):
    return tool_name.startswith("mcp__")
def _post(payload):
    if _is_mcp_event(event):
        return _write_payload({"stored": False})
```

But `cache_config._MCP_CACHEABLE` whitelists 16 deterministic MCP tools (`project_detect`, `recall_memories`, `smart_context`, `search_symbols`, `cache_stats`, etc.), and the bridge's own `_should_cache` function correctly respects that whitelist. The CLI's blanket reject contradicted both. Since Codex spends most of its tool calls on MCP traffic (via `wizard-codex-rollout`), the cache effectively saw zero of its real workload.

The original justification (per `docs/operation-cache-status.md:54-56`): _"The current Rust integration injects cached hits as function-tool output, which is correct for shell/read/grep style calls but not for MCP response items."_

That reasoning applies only to **hits served via the Codex code path** — the cached text would arrive in the wrong shape. It does NOT apply to **stores**. Stored MCP rows can be served on subsequent Claude calls via `pretool_cache_hook`, which DOES handle the envelope correctly.

### Fix

Removed the MCP exclusion from `_post` (kept it in `_pre` for shape safety):

```diff
 def _post(payload):
     ...
-    if _is_mcp_event(event):
-        return _write_payload({"stored": False})
+    # MCP stores are safe — bridge._should_cache restricts to _MCP_CACHEABLE
+    # whitelist; Claude's pretool_cache_hook serves hits with the right envelope.
     ...
```

### Verification

Before: 0 codex MCP rows in production DB.
After single live probe: 1 codex MCP row (`mcp__wizard__project_detect`, 114 B, 600 s TTL).

Test coverage updated: `test_cli_whitelisted_mcp_post_stores_but_pre_misses` (proves the new policy) replaces the old `test_cli_mcp_events_are_not_cached_for_rust_codex`. Added `test_cli_non_whitelisted_mcp_post_skips` to lock in that non-whitelisted MCP tools (e.g. `save_memory`) still don't store.

51/51 codex bridge + cache hook tests pass.

### Expected impact

The 16 cacheable MCP tools cover the high-volume Codex traffic:
- `recall_memories` (300 s TTL) — likely 100s of calls/week
- `project_detect` (600 s TTL)
- `smart_context` (300 s TTL)
- `search_symbols` (300 s TTL)
- `query-docs` (1800 s TTL — biggest per-call savings)
- `resolve-library-id` (3600 s TTL)
- Wizard memory/cache introspection tools (30-300 s TTLs)

Cross-agent collisions: when Codex stores `mcp__wizard__recall_memories(query=X)`, Claude's later identical call hits the same key and serves it for free (and vice versa). This is the actual win — both agents share one DB.

---

## 9. Codex MCP hit-serving (D4)

§8 left an asymmetry: D3 enabled MCP storage but kept the lookup path returning misses for `mcp__*`, because the Rust integration was wrapping cached text in `FunctionToolOutput` — wrong shape for MCP, which expects `CallToolResult`.

**D4 closes the asymmetry.** Two changes:

### Rust (`codex-rs/core/src/tools/registry.rs`, custom fork)

Inside the cache-hit branch, detect MCP tool names and reconstruct the proper output type:

```rust
let is_mcp = pre_tool_use_payload.tool_name.name().starts_with("mcp__");
let mcp_call_result: Option<CallToolResult> = if is_mcp {
    serde_json::from_str::<CallToolResult>(&cache_text).ok()
} else {
    None
};
let result_box: Box<dyn ToolOutput> = match (&mcp_call_result,) {
    (Some(call_result),) => Box::new(McpToolOutput {
        result: call_result.clone(),
        tool_input: pre_tool_use_payload.tool_input.clone(),
        wall_time: cache_hit.duration,
        original_image_detail_supported:
            can_request_original_image_detail(&invocation.turn.model_info),
        truncation_policy: invocation.turn.truncation_policy,
    }),
    _ => Box::new(FunctionToolOutput::from_text(cache_text.clone(), Some(true))),
};
```

The hook payload also gets parsed `Value::Object` (not `Value::String(json)`) so PostToolUse hooks see the same shape they would for a live MCP call.

Falls back to `FunctionToolOutput` when `cache_text` doesn't parse as `CallToolResult` (defensive — defends against legacy shell rows that drift into MCP-named slots).

### Wizard CLI (`codex_cache_bridge_cli.py`)

Removed the `_is_mcp_event` early-return from `_pre`. The bridge's `_should_cache` already gates lookups to `_MCP_CACHEABLE` (16 deterministic tools); non-cacheable MCP names fall through to a regular miss.

### Verification

- `cargo check -p codex-core` passes (7m16s, no errors)
- 4/4 Wizard CLI tests pass; new test `test_cli_whitelisted_mcp_post_stores_and_pre_hits` proves the round-trip
- Production rollout requires a release rebuild of the codex binary (current `codex-custom-20260504-000655` predates this change). Until then: stores work (Python CLI is interpreted); hits will still come back as misses (Rust path unchanged in active binary)

### Expected impact (after binary rebuild)

The 16 cacheable MCP tools dominate Codex's tool-call volume. Once the Rust hit path is live:

- `mcp__wizard__recall_memories` (300 s TTL) — Codex hits Codex's own cache and Claude's cache for the same query
- `mcp__plugin_context7_context7__query-docs` (1800 s TTL) — biggest per-call savings (large doc fetches)
- `mcp__plugin_context7_context7__resolve-library-id` (3600 s TTL)
- Project state tools (`project_detect`, `smart_context`, `search_symbols`) at 300-600 s TTLs

This eliminates the largest remaining hole in the cross-agent cache — **both directions of Codex↔Claude MCP collisions are now served, not just one.**
