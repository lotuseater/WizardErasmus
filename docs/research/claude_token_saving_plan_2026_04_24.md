# Plan: Data-driven Claude token savings — cheaper models, less effort, or deterministic alternatives

_Dated 2026-04-24. Mirror of `~/.claude/plans/please-see-recent-changes-clever-journal.md` kept in-repo for durable history and PR review._

## Context

The user wants to cut Claude token spend on this machine without hurting quality, using evidence from past conversations. Two things are already true and must shape the plan:

1. **Some routing exists, but only for Team-App-launched Claude.** `src/mcp/claude_cli_wrapper.py:29-46,213-334` self-executes a route decision: `SAFE_CHEAP_PATTERNS` (commit / summarize / diff / status / rewrite) → appends `--model haiku --effort low`; `CHEAP_CANDIDATE_PATTERNS` (go on / continue / verify / check) → cheap-candidate class; `DEEP_PATTERNS` → keeps default. The wrapper is invoked by the Team App (`src/team_app/agent_process.cpp`, `launch_profile_utils.cpp`), **not** by a bare-shell `claude` call. This means today's savings only apply to Team-App sessions; interactive terminal sessions still use the global `effortLevel: "xhigh"` from `C:/Users/Oleh/.claude/settings.json:358`.
2. **UserPromptSubmit hooks are advisory.** `cognitive_pulse_hook.py`, `claude_route_hint_hook.py`, and `skill_route_hint_hook.py` write sidecar hints under `~/.claude/wizard_sidecars/route_hints/`, but in a terminal session the running Claude only *sees* the advice — it is not forced to downshift. In Team-App sessions the wrapper reads the sidecar and actually applies `--model`/`--effort`.

The user's follow-up message adds an explicit requirement: *also consider Skills / scripts / hooks as alternatives to model-downshift* — i.e. some repetitive tasks are better **replaced by deterministic code or a Skill invocation** than forwarded to a cheaper model.

Prior art worth reading before implementing (found under `docs/research/`, dated 2026-04-23):
- `codex_claude_token_saving_rollout_2026_04_23.md`
- `claude_improvement_plan_2026_04_23.md`
- `ai_wrapper_vs_binary_improvements_2026_04_23.md`
- `claude_runtime_reverse_engineering_2026_04_23.md`

The executor **must skim these first** and either extend or explicitly supersede them — do not silently re-derive.

The transcript archive is well-shaped for this work: `C:/Users/Oleh/.claude/projects/**/*.jsonl`, ~1,982 files, ~28.8 MB, with per-turn `usage.{input_tokens, output_tokens, cache_read_input_tokens, cache_creation_input_tokens}` on every assistant message plus verbatim user text. No network needed.

Intended outcome: a committed stats doc that ranks repetitive tasks by total token spend, a per-task intervention table (cheaper model / lower effort / Skill / script / hook / cache), and a staged rollout that first exercises the `ai_wrappers/claude_cli_wrapper_copy.py` parity-tested copy before touching the production wrapper or the system-wide settings.

---

## Approach (recommended)

### Phase A — Build the evidence base (new script)

Write `scripts/analyze_claude_transcripts.py` (new file). Purpose: walk the local archive, cluster tasks, aggregate tokens, emit a ranked report.

- Input: `C:/Users/Oleh/.claude/projects/**/*.jsonl`
- For each `assistant` line, extract `(timestamp, model, usage.*, prior user prompt text, tool names used in content[].tool_use, session_id, project_dir)`.
- Cluster user prompts by a cheap, deterministic signal first (normalized lowercase + regex family match against the patterns already in `src/mcp/task_family_store.py` + `claude_cli_wrapper.py:29-46`). Fall back to bag-of-words Jaccard ≥0.6 for leftovers. **Do not** call an embedding model — that defeats the purpose.
- Output: `docs/research/claude_repetitive_tasks_stats_2026_04_24.md` with columns: `family | example_prompts (3) | turns | sessions | total_input_tokens | total_output_tokens | total_cache_read | uncached_input | current_model_distribution | % of all spend`.
- Reuse `scripts/benchmark_codex_token_usage.py:parse_jsonl_events()` and `normalize_token_usage()` for the per-turn field-alias handling — do not rewrite that logic.
- Sanity check: sum should roughly match a separate `jq` aggregate over the same files; print both in the report footer.

Sort two ways in the output: (1) by total tokens spent on the family, (2) by turn count. Top-N = whatever covers ~70% of total spend or top 15, whichever is smaller — avoid a long tail of one-off clusters.

### Phase B — Define the intervention taxonomy

For each top family, propose the cheapest viable intervention from this ordered ladder (cheapest first — the user's follow-up made this explicit):

1. **Deterministic script / hook** — task has no real LLM content. E.g. "generate commit message from diff" → a script that runs `git diff --stat` + template + last-N commit style heuristic, skipping Claude entirely. Landing point: a new structural PreToolUse hook or a Skill that shells out. The existing `bash_chain_hook.py` (`src/mcp/bash_chain_hook.py`) is the precedent — it predictively chains `git status` → `git diff --stat` and injects the result into additionalContext, saving a Claude turn.
2. **Skill invocation** — task is well-bounded and has a stable recipe. Write/extend a Skill under `.claude/skills/` (or a plugin) so Claude invokes it in one tool-use turn instead of reasoning freeform. Candidates: `summarize-diff`, `explain-build-error`, `commit-message`, `status-report`, `test-failure-triage`.
3. **Cached/precomputed reuse** — recurring read-only lookups. The `pretool_cache_hook.py` already exists; identify families where cache hit rate is low today and widen the matcher or warm the cache on session start.
4. **Cheaper model** (`--model haiku` or `--model sonnet`) — task still needs free-form language but is well within Haiku's ceiling (commit messages, classification, short summaries).
5. **Lower effort** (`--effort low`) — same model, less reasoning. Best for formatting/transformation tasks where thinking tokens are wasted.
6. **No change** — family is already on the right tier; moving it would hurt quality.

For each candidate family, fill an explicit row: `family | intervention | where it attaches (file:line) | est. tokens saved per turn | risk | how we'd detect regression`.

### Phase C — A/B measurement methodology

Before touching the production wrapper, every proposed intervention must be measured:

- Extend `scripts/benchmark_codex_token_usage.py` to accept a `--provider claude` switch, or write a sibling `benchmark_claude_token_usage.py` that reuses its JSONL-parsing and compare logic. The Claude CLI already emits stream-json usage; the existing compare report template works.
- Fixed workload: `prompts/token_benchmark_claude_repetitive.md` (new) — one scripted prompt per top family, each designed to be quality-checkable by a deterministic assertion (e.g. "does the commit message mention the changed file?", "does the summary preserve the error code?"). If we can't write the assertion, the family is not safe to auto-downshift.
- For each intervention, record 3 runs at baseline, 3 at candidate. Compare `total_observed_tokens` and an assertion-pass count. Save under `artifacts/token_benchmarks/claude_*.json`.
- Verdict per family: **ship**, **hold**, or **revert**. Only `ship` verdicts feed Phase D.

### Phase C-Fast — Fast Lane for obvious wins

User intent (confirmed mid-plan): if Phase A reveals very-valuable wins — e.g. a family that accounts for >15% of total spend and already has a trivially safe mapping (`--model haiku` or a Skill that exists today) — those ship early, *before* the full 3+3 A/B cycle. Criteria for the Fast Lane:

- Family is **already handled correctly in principle** by the existing `SAFE_CHEAP_PATTERNS` in `src/mcp/claude_cli_wrapper.py:29-33`, but today's spend on it in bare-shell sessions proves the wrapper isn't in the path.
- OR the family has a deterministic replacement that cannot regress output shape (e.g. "paste git status" → `bash_chain_hook.py` pre-chain already covers this; just need to extend the matcher).
- AND projected savings on historical tokens exceed one full Opus session's worth of tokens per week.

Fast-Lane items skip Phase C's 3+3 benchmark and go straight into Phase D Stage 1 under the same env-var gate. They still get a spot-check (1 baseline + 1 candidate run with the fixed prompt) and a manual eyeball of output quality before promotion, but the full assertion battery is deferred to a post-ship audit. Everything else flows through standard Phase C.

### Phase D — Staged rollout on a fresh, clean wrapper copy

**Correction on previous framing.** A direct `diff` between `src/mcp/claude_cli_wrapper.py` and `ai_wrappers/claude_cli_wrapper_copy.py` (both 554 lines) shows they are **effectively identical** except for (a) line-ending noise (CRLF vs LF) and (b) `_REPO_ROOT = _HERE.parents[1]` vs `parents[2]` for the relocated path. There is no custom behavior in the copy to harvest — the "parity-laden" framing was overstated. What *is* valuable to borrow from the `_copy.py` ecosystem is listed below. Start from a cleaner canary that borrows those items rather than re-deriving them.

#### What to borrow from the existing copy ecosystem (tested, reusable)

- **`ai_wrappers/test_claude_cli_wrapper_copy_parity.py` (111 lines)** — the curated prompt set with known-correct routing decisions. Use as the **seed** for `test_claude_cli_wrapper_v2.py`: keep the same prompt corpus as regression rows, add new rows for Fast-Lane + Phase B `ship` families. Estimated reuse: ~60 lines of prompt fixtures and the run-harness boilerplate.
- **`_register_managed_session()` (lines ~50-78 of production wrapper)** — proven in every daily Team-App session; don't touch it in v2.
- **`resolve_real_claude_executable()`** — `shutil.which` + self-path exclusion + `WIZARD_CLAUDE_REAL_EXE` override. This is exactly the kill-switch mechanism Phase E2 needs; reuse verbatim.
- **`_extract_prompt()` / `_has_option()` / `_parse_args()`** — argv-handling helpers, production-proven.
- **Import-path adjustment** (`parents[1]` + `sys.path.insert`) — the one line that lets the wrapper live under `ai_wrappers/` and still import `claude_route_hints`, `skill_route_hints`, `managed_terminal`. Copy it.
- **Gemini helper bookkeeping (`_gemini_helper_enabled`, `_gemini_health`)** — proven but possibly dormant. Decision for v2: keep intact behind the existing env gate; don't remove unless the stats doc shows it's unreachable.

#### Why start fresh anyway

1. **Clear diff history.** First commit of v2 = identity copy of production; second commit = only the V2 behavior change. Reviewers and `analyze_git_diff` can see exactly what new routing was introduced. Layering on `_copy.py` would mix in CRLF noise and the path shim into the behavior diff.
2. **No parity obligation.** `test_claude_cli_wrapper_copy_parity.py` pins the copy to production; that's useful for the existing canary and should stay. But V2 is *allowed* to diverge — pinning it to production would defeat the purpose.
3. **Fast-Lane shipping.** A clean v2 file lets us promote Fast-Lane changes to production (Phase E1) by a literal file swap, no merge-across-forks ambiguity.

1. **Create `ai_wrappers/claude_cli_wrapper_v2.py`** as a fresh copy of the production `src/mcp/claude_cli_wrapper.py` with no historical deltas — then apply V2 changes on top. Commit the identity copy in one commit so the diff between v1 and v2 is only the intended behavior change.
2. **Keep `claude_cli_wrapper_copy.py` as-is** (the existing parity canary) — it continues to guard that production behavior hasn't drifted. Do not repurpose it.
3. **Write `ai_wrappers/test_claude_cli_wrapper_v2.py`** — a fresh test that pins V2's new routing decisions (Fast-Lane + Phase B `ship` verdicts). No parity assertion against v1; v2 is allowed to diverge.
4. **Gate behind env var.** All V2 routing behavior fires only when `WIZARD_CLAUDE_ROUTE_V2=1`. Default off.
5. **Route Team App to v2 under the gate.** Single env-var branch in `src/team_app/agent_process.cpp` / `launch_profile_utils.cpp`: when `WIZARD_CLAUDE_ROUTE_V2=1`, launch `ai_wrappers/claude_cli_wrapper_v2.py` instead of the production wrapper. Production path untouched.
6. **Run a burn-in.** Use the Team App in normal daily work with the gate on for ~3 sessions. Capture the per-session JSONL, re-run `analyze_claude_transcripts.py` over just those sessions, verify projected savings actually materialize and no regression hooks fire (test_guard_hook, premature_stop_hook, caveat_hedge_hook).
7. **Ship Fast-Lane items system-wide sooner.** For the subset that survives the 3-session burn-in cleanly, jump into Phase E2 Stage 1 (PowerShell `$PROFILE` function) even while the rest of the V2 cohort continues A/B testing. The env-var gate keeps non-Fast-Lane V2 behavior dormant on bare-shell until it's promoted.

### Phase E — System-wide rollout (required after Phase D verdict)

User intent (confirmed mid-plan): once Phase D burn-in is clean, the routing becomes **system-wide**, not just Team-App-scoped. Ship these in order, each revertible on its own:

- **E1 — In-wrapper promotion.** Promote the changes from `ai_wrappers/claude_cli_wrapper_copy.py` back into `src/mcp/claude_cli_wrapper.py`. Keep the `WIZARD_CLAUDE_ROUTE_V2` gate default-on but honor `=0` as a kill-switch. Update `src/mcp/test_claude_cli_wrapper.py`.
- **E2 — Intercept bare-shell `claude` invocations (required).** Today a user typing `claude` in a terminal bypasses the wrapper. Ship in two stages, not parallel:
  - **Stage 1 — PowerShell `$PROFILE` function** named `claude` that forwards to `py -3.14 src/mcp/claude_cli_wrapper.py`. Add to `$PROFILE.CurrentUserAllHosts` (and the VS Code terminal profile if it uses a separate one). Trivial to revert (`Remove-Item function:claude`). Soak for ≥2 full work days of normal usage with no regressions.
  - **Stage 2 — `claude.cmd` shim in `C:\Users\Oleh\bin\`** (already on PATH per the environment block) that calls the wrapper for every invocation regardless of shell (cmd.exe, git-bash, npm scripts, external tools that shell out to `claude`). The shim preserves the real binary as `claude.exe.real` / via `WIZARD_CLAUDE_REAL_EXE` so a one-env-var flip restores raw `claude.exe`.
  - Both stages honor `WIZARD_CLAUDE_ROUTE_V2=0` as the master kill-switch.
  - Before Stage 2: confirm no tool on this machine depends on an exact `claude --version` exit path by greeping scripts for `claude --version`, `claude -p`, `claude mcp`. The existing permission entries in `settings.json:95` (`claude -p --help`) must still work through the shim.
- **E3 — Structural UserPromptSubmit hook.** Convert a select subset of `claude_route_hint_hook.py` / `skill_route_hint_hook.py` from advisory → self-executing so that, for families flagged `ship` in the stats doc, the hook **blocks and rewrites the prompt** (or returns the full answer via `hookSpecificOutput` when a Skill or script can handle it end-to-end). This is the CLAUDE.md "structural over advisory" lesson from 2026-04-17 applied here, and it's the only mechanism that catches prompts in non-Team-App sessions where the wrapper can rewrite invocation flags but can't rewrite the prompt itself.

Ordering rule: E1 ships first (already running in Team App, now pinned as default). Only after E1 is clean for 24h does Stage 1 of E2 ship. Only after Stage 1 is clean for 2 work days does Stage 2 of E2 ship. E3 can ship in parallel with E2 Stage 1 since it operates on a different layer (hook, not shell resolution).

### Phase F — Commit, push, monitor

- Commit the stats doc (Phase A) and the benchmark harness extension (Phase C) first, independently. They are read-only instrumentation — safe to ship before any routing change.
- Commit the wrapper copy changes (Phase D) in a second PR-equivalent commit, gated by env var, with the parity test updated.
- Commit the production promotion (Phase E) last, after the burn-in evidence is in the commit message.
- After each push: run `mcp__wizard__analyze_git_diff` (required by `commit_guard_hook.py`) and `mcp__wizard__smart_test` (required by `test_guard_hook.py` for Python changes).
- Schedule a 2-week follow-up agent (via `/schedule`) to re-run `analyze_claude_transcripts.py` and confirm the projected savings held in real usage.

---

## Critical files to modify

- **New**: `scripts/analyze_claude_transcripts.py` — Phase A analyzer.
- **New**: `docs/research/claude_repetitive_tasks_stats_2026_04_24.md` — Phase A output (the stats doc the user asked for).
- **New**: `prompts/token_benchmark_claude_repetitive.md` — Phase C fixed workload.
- **New**: `scripts/benchmark_claude_token_usage.py` (or `--provider claude` branch in the Codex script) — Phase C harness.
- **New (canary)**: `ai_wrappers/claude_cli_wrapper_v2.py` — clean copy of the production wrapper plus Phase D V2 routing changes. First commit = identity copy (same 554 lines, LF line endings, `parents[1]` path shim), second commit = V2 behavior on top. Do not edit `claude_cli_wrapper_copy.py`.
- **New (test)**: `ai_wrappers/test_claude_cli_wrapper_v2.py` — seeded from `test_claude_cli_wrapper_copy_parity.py` prompt corpus (reuse ~60 lines of fixtures/harness), extended with Fast-Lane + Phase B rows. Pins V2 routing decisions; no parity assertion against v1.
- **Modify (Team App env-var branch)**: `src/team_app/agent_process.cpp`, `src/team_app/launch_profile_utils.cpp` — honor `WIZARD_CLAUDE_ROUTE_V2`.
- **Promote (Phase E only)**: `src/mcp/claude_cli_wrapper.py` + `src/mcp/test_claude_cli_wrapper.py`.
- **New (Phase E2)**: `C:\Users\Oleh\bin\claude.cmd` (shim) + a PowerShell `$PROFILE` snippet committed under `ai_wrappers/shortcuts/claude_profile.ps1` for easy re-install.
- **Maybe-modify**: `src/mcp/cognitive_pulse_hook.py` / `src/mcp/claude_route_hint_hook.py` / `src/mcp/skill_route_hint_hook.py` — convert a select subset of advisory outputs into structural hookSpecificOutput that short-circuits the turn for `ship`-verdict families.
- **Maybe-modify**: `src/mcp/bash_chain_hook.py` — extend the predictive-chain recipe set for commit-flow and test-triage families if the stats doc shows they dominate.

## Reusable existing code (do not rewrite)

- `scripts/benchmark_codex_token_usage.py` — `parse_jsonl_events`, `normalize_token_usage`, `classify_policy_interference`, `compare` subcommand.
- `src/mcp/task_family_store.py` — `classify_prompt`, synonym groups, shallow/deep intent lists. The analyzer and the V2 router must share this file.
- `src/mcp/claude_route_hints.py` — sidecar read/write helpers (TTL, validity check).
- `src/mcp/skill_route_hints.py` — Skill-hint sidecar helpers.
- `src/mcp/claude_cli_wrapper.py:213-334` — the existing `classify_route` + `_has_option` + `--model`/`--effort` append logic. Wrap or extend; don't re-derive.
- `ai_wrappers/test_claude_cli_wrapper_copy_parity.py` — existing parity harness.

## Verification plan (end-to-end)

1. **Phase A analyzer correctness.** Run it with `--limit 10` on a single known JSONL; sum the per-turn `input_tokens` manually via `jq` and confirm the analyzer's cluster totals equal the jq sum within rounding. Fail-fast if not.
2. **Phase C baseline vs candidate.** For each `ship` family, run 3+3 benchmark runs; assertion-pass rate must be ≥ baseline and `total_observed_tokens` must drop by ≥20% to earn a `ship` verdict.
3. **Phase D canary run.** With `WIZARD_CLAUDE_ROUTE_V2=1`, open a Team App Claude session, issue one prompt from each of the top 5 families plus one deliberately deep prompt from the `DEEP_PATTERNS` set, and verify via the session JSONL that: safe-cheap families got `--model haiku --effort low`, deep prompt got the default model, and no prompt was misrouted. Check with `jq '.message.model' …jsonl | sort -u`.
4. **Phase D regression gates.** After the canary session, run `smart_test` on the wrapper tests (`ai_wrappers/test_claude_cli_wrapper_copy_parity.py`, `src/mcp/test_claude_cli_wrapper.py`) and confirm no new Stop-hook warnings appeared.
5. **Phase E global smoke.** After promoting to production and adding the shim, run `claude -p --help` via bare shell and confirm the wrapper log shows it handled the call; then run a one-line `claude -p "summarize git status"` and confirm Haiku was selected.
6. **Reversibility check.** Before shipping each Phase E stage, confirm `WIZARD_CLAUDE_ROUTE_V2=0` cleanly falls back to the pre-change behavior by running the same canary prompts with the var flipped.

## Risks & guardrails

- **Quality regression on misclassified prompts** — the biggest risk. Mitigated by per-family assertions in Phase C and the `DEEP_PATTERNS` allowlist already in the wrapper.
- **Cache-hit illusion** — families with high `cache_read_input_tokens` look expensive but are mostly free; the analyzer must report uncached vs cached separately so we don't optimize a family that's already near-free.
- **Bare-shell PATH shim breaks Claude for everyone** — Phase E2 Stage 2 only after Stage 1 has soaked. Keep the old `claude.exe` resolvable as `claude.exe.real` or via `WIZARD_CLAUDE_REAL_EXE` so the shim can be bypassed in one env-var tweak.
- **Hook budget exhaustion** — adding more UserPromptSubmit work risks timeout. Current budget is 8s (cognitive_pulse) + 5s + 5s = 18s of hooks per prompt; any new structural hook must declare a ≤2s timeout and fail-open.
- **Don't re-derive what the 2026-04-23 research docs already concluded.** Executor must read those four docs first and only add deltas.

## Out of scope for this plan

- Changing Codex routing (separate wrapper, separate doc). The analyzer can optionally also produce a Codex table, but interventions for Codex belong in a different plan file.
- Changing `effortLevel: "xhigh"` in global settings. That is a blunt lever; we want per-task routing instead.
- Any change to the MCP server's model-selection for sub-agents — agents like Explore/Plan use their own model config.

---

## Phase G — Testing and rollout of Phase B interventions (Skills / scripts / hooks)

_Added 2026-04-25. Runs after Phases A–F (model/effort routing) finishes burn-in and the token-savings numbers stabilize._

Phases A–F only cover the **model-downshift** lever. Phase B's taxonomy identified four interventions that are strictly better than model-downshift because they replace Claude turns with deterministic code — zero tokens, faster, reproducible. This phase tests and rolls them out.

Why deferred until now: each intervention requires a per-intervention A/B plus a quality gate that wasn't feasible to wire up in parallel with the routing rollout. By running them after routing stabilizes, we also get a cleaner signal on whether the intervention displaces real tokens vs savings that were already captured by model-downshift.

### Candidates in priority order

Pulled from `docs/research/claude_repetitive_tasks_stats_2026_04_24.md` § Phase B — Intervention taxonomy. Ordered by concentrated savings × reversibility:

1. **Commit-message generator script (`scripts/generate_commit_msg.py` + PreToolUse:Bash hook).** Today `commit_message` family is 5.3% of observed spend (1.93 M tokens, 4,544 turns). For ~80% of diffs (small, single-concern, one file family), a deterministic script using `git diff --stat` + `git log -5 --format=%s` + a verb-mapping table produces a conventional-commit message without Claude. Claude intervenes only when the script returns a low-confidence result.
2. **Team-App orchestration template replacement (`src/team_app/team_prompt_builder.cpp`).** Orchestrator prompts are 21.4% of spend. Many of the micro-prompts (`<<leader-note-*:BEGIN/END>>` wrappers, `WORKER_COUNT: <N>` status reports, plan-gate acknowledgments) are pure template work done by Claude. Move the template work into the C++ prompt builder so Claude only sees content that actually needs reasoning.
3. **Test/build error summarizer hook (`src/mcp/error_recall_hook.py` extension).** Today the hook recalls past errors but still hands the raw output to Claude. Extend it to run `parse_build_errors` + a deterministic summary template and inject the structured summary via `hookSpecificOutput`, so Claude consumes a short structured card instead of raw build logs.
4. **New `/summarize-diff` and `/test-failure-triage` Skills under `.claude/skills/`.** Two bounded Skills that force a compact deterministic format for two common free-form requests, cutting output tokens by 40–60% in spot-checks.

### Rollout methodology (same rigor as Phases C–E)

For each candidate:

- **G.1 — Implementation behind a feature flag.** New env var `WIZARD_TOKEN_G_<NAME>=1` per candidate. Default off. Code lands but dormant.
- **G.2 — Assertion-driven A/B.** Extend `scripts/benchmark_claude_token_usage.py` with assertion rows per candidate. Minimum gates:
  - `commit_message`: "generated message mentions the changed file or module", "verb is one of {add,fix,refactor,docs,test,chore,feat}".
  - `orchestration_template`: "emitted `WORKER_COUNT:` line", "markers correctly matched/closed".
  - `error_summarizer`: "mentions the first error code from the input", "word count ≤ 150".
  - `summarize-diff` / `test-failure-triage`: "preserves file names from the input", "doesn't hallucinate a file that wasn't in the diff".
  Quality gate: assertion-pass rate ≥ baseline. Token gate: drop ≥ 30% (stricter than Phase C because these are deterministic replacements).
- **G.3 — Gated rollout identical to Phase D.** Activate in Team App first (3-session burn-in with the specific env var on), then PowerShell profile (2 work days), then system-wide. Each candidate ships independently — no coupling.
- **G.4 — Measurement stays hot.** Re-run `analyze_claude_transcripts.py` weekly for 4 weeks. Watch:
  - Total-observed drops per family vs predicted.
  - Any new `<synthetic>` or `unclassified` spike (would indicate the hook is mangling prompts).
  - Assertion-pass rate stays at gate.
- **G.5 — Per-candidate rollback entry in `docs/ROLLBACK_CLAUDE_ROUTE_V2.md`.** Each `WIZARD_TOKEN_G_<NAME>=0` gets its own L1 row. Full git revert per candidate remains the L4 fallback.

### Exit criteria for Phase G

Phase G is done when:

- At least 2 of the 4 candidates are shipped default-on with a measured 30%+ token reduction on their family in production for ≥ 2 weeks of real use.
- No candidate has produced a regression severe enough to warrant kill-switch activation more than once.
- Total-observed tokens in the daily re-run of `analyze_claude_transcripts.py` show a sustained drop of ≥ 15% vs pre-Phase-A baseline (combining A–F and G effects).

### Known risks for Phase G

- **Skill discovery gap.** New Skills only fire when Claude chooses to invoke them. If the routing hint hook doesn't strongly suggest the Skill for matching families, adoption is patchy. Mitigation: structural promotion per the CLAUDE.md "structural over advisory" lesson — the hook writes the Skill invocation directly for `ship`-verdict families.
- **Template replacement drift.** Team-App template work moved to C++ will drift from what Claude would have produced. The Team App must emit the *same* wrapper tokens the rest of the pipeline consumes; the parity test `src/team_app/test_team_app.py` must gain template-string assertions before any template-path ships.
- **Deterministic-script false negatives.** Commit-msg script will sometimes produce a clearly wrong message (misclassified renames, binary-only diffs). Budget one "escape hatch": the script emits an explicit `LOW_CONFIDENCE` marker that the PreToolUse hook treats as a signal to hand control back to Claude.

### Estimated impact (conservative)

If all four candidates ship cleanly, combined with Phases A–F, the audit's 36.2 M observed-token baseline should drop by:

- **Phase D/E (model routing): 15–25%** — orchestration→Sonnet and continuation→Haiku, weighted by how often the wrapper actually fires.
- **Phase G (deterministic replacement): additional 10–18%** — commit-msg script + template replacement alone are 1.9M + 7.8M × template-fraction.
- **Combined target: 30–40% reduction** vs pre-2026-04-24 spend, with no quality regression.

These are directional; the weekly re-run of the analyzer provides the real numbers.
