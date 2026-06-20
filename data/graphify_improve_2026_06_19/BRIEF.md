# BRIEF — Improve the Graphify Scout Hook (more useful + precise) + DonutGame benchmark

**Date:** 2026-06-19 • **Owner repo:** `C:\Users\Oleh\Documents\GitHub\Wizard_Erasmus`
**Read this first, then do ONLY your assigned slice.** Bank progress to your own output file as you go.

## Goal
Make the graphify scout hook's predicted `CANDIDATE_PATHS` **more useful and precise** — the top-k
should reliably contain the file(s) the agent actually needs next — and make the smart-tool **gate**
helpful rather than punitive. Prove the improvement with a **precision/recall benchmark against real
ground truth**, including **real DonutGame dev tasks** (double-plus: also advances the game).

## The system (ground truth — verified 2026-06-19)
- **Live hook:** `src/mcp/hooks/graphify_scout_hook.py` (1683 lines). UserPromptSubmit + PreToolUse
  hook (registered in `~/.claude/settings.json`). A **port** of a Rust scout pack at
  `open_ai/codex/codex-rs/context-pack/src/lib.rs` (origin: `context-reducer-lab/.../context_pack.rs::render_graphify_scout_pack`).
- **Current ranking:** score every walked file by the prompt's **alphanumeric terms** — path-name
  match + bounded content scan of the top-N candidates — plus **IDF** weighting and manual
  **operational boosts** (`{prompt:[...], path:[...], score:N}` from `.graphify-scout.json` /
  `~/.claude/graphify_scout_boosts.json`). Emit top-8 (`WIZARD_GRAPHIFY_SCOUT_BUDGET`, [4,64]).
  Floor `MIN_EMIT_SCORE=50`. Fail-open (any exception → exit 0, no output).
- **The gate:** the emitted `CANDIDATE_PATHS` are "gate-enforced" — the agent's first Read must hit
  one of them to lift a smart-tool gate that otherwise blocks Read/Glob/Grep. This is what makes a
  *wrong* prediction actively costly (forces a wasteful read).
- **Prediction log (GOLD):** every emission appends one JSONL row to
  `~/.claude/cache/graphify_scout/emissions.log` → `{ts, cwd, prompt_sha8, mode, n, paths}`
  (override via `WIZARD_GRAPHIFY_SCOUT_LOG_PATH`; rotates at 256KB). **Join this with the session
  transcripts** (`~/.claude/projects/<proj>/*.jsonl` — find the matching prompt, then the Read/Edit
  tool calls that followed) to recover **ground truth** = which files the agent actually needed.
- **Existing A/B harness:** `src/mcp/hooks/graphify_scout_compare.py` (228 lines) spawns `claude -p`
  twice (hook on/off) and compares **tokens/cost/turns** — slow + costs real $. Prior runs:
  `data/graphify_bench_{baseline,after,after_idf}.json` + `data/graphify_compare_*.json`. These
  measured **token usage**, NOT prediction precision. The big gap we fill: a **cheap, deterministic
  precision metric** (no `claude -p` spawning) — run the ranking function directly and score its
  output list against ground-truth needed-files.
- **Backend:** `src/mcp/wizard_db_graph.py` (304 lines) + `src/team_app/graphify-out/graph.json` +
  `GRAPH_REPORT.md` — a code graph that an improved ranker could exploit (centrality, co-edit edges).
- **Tests:** `src/mcp/hooks/test_graphify_scout_hook.py` (1266 lines) — keep these passing; the v2
  candidate should have its own tests or reuse these.
- **DonutGame:** `C:\Users\Oleh\Documents\GitHub\DonutGame` (a git repo; worktree siblings exist).

## The precision metric we standardize on (use this everywhere)
For each eval item `{cwd, prompt, needed_files[]}` (needed_files = ground truth, repo-relative):
- Run the ranker → ordered `predicted[]` (top-k, k=8 default).
- **precision@k** = |predicted∩needed| / |predicted| ; **recall@k** = |predicted∩needed| / |needed| ;
  **MRR** = 1/(rank of first needed file in predicted, else 0) ; **hit@k** = 1 if any needed in top-k.
- Report per-item + macro-averages, for **OLD (live hook)** vs **NEW (v2 candidate)**, on the SAME set.
- Path matching: compare normalized repo-relative paths (forward slashes, case-insensitive on Windows).

## Output conventions (ALL workers)
- Write every artifact under `C:\Users\Oleh\Documents\GitHub\Wizard_Erasmus\data\graphify_improve_2026_06_19\`.
- The improved hook is a **NEW** file `src/mcp/hooks/graphify_scout_hook_v2.py` — **never overwrite the
  live `graphify_scout_hook.py`**; do not edit `~/.claude/settings.json`. The orchestrator reviews and
  deploys live separately.
- Work ONLY under `Wizard_Erasmus` and `DonutGame`. **Do NOT run git commit/push/any git mutation**,
  do NOT touch the `open_ai/codex` repo. Leave edits on disk for the orchestrator to review.
- **Bank-as-you-go:** write your output/progress to your own file incrementally, not only at the end.
  If your context grows large (≈150k tokens or you sense an auto-compact), FIRST append a short handoff
  (current state, exact remaining steps, gotchas) to your file, THEN continue; after any compaction
  re-read your file before doing anything else.
- Windows: invoke Python as `py -3.14 <script>`. Keep everything fail-open and UTF-8.

## Candidate improvement directions (for the design phase — not exhaustive)
- **Semantic/intent routing:** map "tooling" intents (build/deploy/schema/release/test) to the repo's
  actual tool surfaces (justfile recipes, `scripts/`, `*/bin/*`, `Makefile`) — the current literal
  matcher misses these.
- **Symbol-aware scoring:** match prompt terms against DEFINED symbols (fn/class/const names) from the
  graph, not just file paths + raw content.
- **Graph signals:** centrality / co-change / import-neighbourhood boosts from `wizard_db_graph`.
- **Recency/co-edit:** boost files recently edited or historically co-edited with term-matched files.
- **Gate softening:** smaller higher-precision top-k; lift the gate on ANY relevant read (not just the
  listed ones); or make it advisory when confidence is low instead of blocking.
