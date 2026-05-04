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
