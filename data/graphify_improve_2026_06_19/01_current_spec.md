# 01 — Current Graphify Scout Hook: Precise Scoring Spec + Failure Modes

**Slice U1** • 2026-06-19 • Source of truth read in full:
- `src/mcp/hooks/graphify_scout_hook.py` (1684 lines)
- `src/mcp/wizard_db_graph.py` (304 lines)

> **Key structural finding up front:** `wizard_db_graph.py` is a **memory-graph** module
> (`structured_memory` / `memory_edges` SQLite tables — semantic memory nodes + Hebbian/spreading
> edges). It has **ZERO involvement** in the scout hook — the hook never imports it. The "code graph"
> the brief points at (centrality / co-edit edges a v2 could exploit) is the on-disk
> `src/team_app/graphify-out/graph.json` + `GRAPH_REPORT.md`, NOT this module. So today's ranker uses
> **no graph signal whatsoever**: it is a pure static term-overlap + IDF + mtime + manual-boost scorer
> over a file inventory.

---

## 0. Entry point & dispatch (`main`, L1662)

1. `WIZARD_GRAPHIFY_SCOUT=0` → exit 0 (disabled).
2. Read stdin JSON (`_read_input`, L358) — empty/invalid → `{}`.
3. Branch on event:
   - `hook_event_name == "PreToolUse"` **OR** payload contains `tool_name` → `_handle_pretooluse` (the
     PreToolUse entry-point hint lane).
   - else → `_handle_user_prompt_submit` (the scout-pack lane — the one the precision metric scores).
4. Top-level `try/except` → any uncaught exception ⇒ `sys.exit(0)` (**fail-open**, no output).

stdout/stdin are reconfigured to UTF-8 with `errors="replace"` (L60-67) — without this, Windows cp1251
`print()` of an em-dash raises and the bare-except silently emits nothing (historical bug, commit eb5f0cd).

---

## 1. UserPromptSubmit lane — control flow (`_handle_user_prompt_submit`, L1588)

Ordered gates (first match wins):

1. `prompt` empty **or** `_has_existing_pack(prompt)` (prompt already contains `<context_pack` or
   `scout_evidence:`, case-insensitive) → exit 0. Prevents re-packing a prompt that already carries a pack.
2. `not _should_render(prompt)` → delegate to `_maybe_emit_anaphora` (the follow-up/anaphora lane) and exit.
3. `root = Path(cwd)`; if not a dir → exit 0.
4. **deadline** = `time.monotonic() + 1.5s` (`MAX_TOTAL_RUNTIME_SECONDS`).
5. **Exact-path short-circuit** (`_resolve_explicit_paths`): if the prompt literally names file(s) that
   exist on disk → render an `EXACT_MATCH` pack (≤3 paths), persist, exit. Bypasses all scoring.
6. Build boosts = `_DEFAULT_OPERATIONAL_BOOSTS` + `_load_extra_boosts(root)`.
7. `budget = _resolve_path_budget()`.
8. `paths = _select_paths(root, prompt, budget, deadline, boosts)` — **the core ranker**.
9. **Transcript anaphora prepend** (`_recent_session_reads`): tail the session JSONL, prepend up to 2
   files the model recently Read/Edit/Write'd, cap to `budget`. (No-op on `claude -p` runs — no transcript.)
10. **Baseline fallback**: if `paths` still empty → `_baseline_fallback_paths` (≤4 existing entry-points).
    If even that is empty → exit 0. `fallback_mode=True`.
11. Render `SCOUT_HINT` pack, dedup-gate, write to stdout, `_record_emission`, `_persist_predicted_paths`.

### 1a. The render-gate `_should_render` (L516) — when the hook fires at all
Returns True iff **all**:
- prompt non-empty, AND
- `len(_prompt_terms(prompt)) >= 2` (≥2 distinct non-stopword alphanumeric tokens, len≥3), AND
- `_is_taskish(prompt)` OR `_is_explicit_repo_routing(prompt)` OR `_has_path_extension(prompt)` OR
  `_has_directory_path(prompt)`.

`_is_taskish` (L376) = any verb-trigger word-boundary match **OR** any phrase-trigger substring **OR**
`_is_generic_exploration_query`. The trigger vocabularies are **hard-coded literal lists**:
- `_VERB_TRIGGERS` (L147, ~95 words): edit/inquiry verbs + a few "repo-work" nouns
  (`implement, fix, refactor, test, build, compile, explain, find, hook, codebase, repo, project, …`).
  Matched on `\b…\b` word boundaries (case-insensitive) — so `test` does NOT match `contest`.
- `_PHRASE_TRIGGERS` (L227, ~35 phrases): `"where is"`, `"how does"`, `"which files"`, `"context pack"`,
  `"look at"`, … — plain case-insensitive substring.
- `_GENERIC_EXPLORATION_PHRASES` (L392): `"give me a tour"`, `"entry point"`, `"map this repo"`, … .

`_has_path_extension` (L454) = regex `_PATH_EXT_RE` finds a `.py/.cpp/.rs/.ts/.md/.toml/.json/…` token.
`_has_directory_path` (L458) = regex `_PATH_SEP_RE` finds a `a/b` style two-segment slashed path.

> **Consequence:** a perfectly clear task whose wording happens to avoid every literal trigger word/phrase
> and names no file/dir (e.g. *"the donut keeps clipping through the table on respawn"*) is judged
> **not task-ish** and the hook stays silent (then only anaphora can fire). The fire-decision is
> **keyword-gated, not intent-gated**.

### 1b. Tokenization `_prompt_terms` (L368)
- Regex `_TOKEN_RE = [A-Za-z0-9_]{3,}` → tokens of ≥3 chars (so 1–2 char tokens like `id`, `os`, `db` are
  invisible to the prompt side).
- Lowercased.
- Drop any token in `_PROMPT_STOPWORDS` (L314, ~170 words: articles, pronouns, aux verbs, quantifiers,
  AND generic verbs like `use/used/make/made/get/got/take/want/tell/say`).
- Returns a **set** → duplicate prompt terms collapse to one (no prompt-side term frequency).

---

## 2. The core ranker `_select_paths` (L844)

### Step A — inventory + IDF (cached, prompt-agnostic)
`_project_inventory(root, deadline)` (L730):
- `_inventory_signature` (L639): cheap fingerprint = for each non-generated top-level entry,
  `name:int(mtime):int(size)`, joined by `|`. Invalidates on a new top-level dir or a touched key file.
- Cache file: `~/.claude/cache/graphify_scout/<sha1(root)[:16]>.json` (`_inventory_cache_path`, L634).
  Valid iff `root` matches, `signature` matches, and `now - written_at <= 300s` (TTL, `INVENTORY_CACHE_TTL_SECONDS`).
  Disabled by `WIZARD_GRAPHIFY_SCOUT_DISABLE_CACHE=1`.
- On miss → `_walk_inventory_uncached` (L602):
  - `os.walk(root, followlinks=False)`, **pruning** dir names in `_GENERATED_DIR_NAMES` (L79: `.git`,
    `node_modules`, `target`, `build`, `dist`, `out`, `venv`, `graphify-out`, `logs`, `coverage`, … ) and
    any dir starting `cmake-build`.
  - Keep only files whose suffix ∈ `_CANDIDATE_SUFFIXES` (L119: `.rs .ps1 .psm1 .psd1 .c .cc .cpp .cxx .h
    .hpp .hh .hxx .py .ts .tsx .js .bat .cmd .toml .md .json`).
    **Note the gaps:** `.go .java .rb .sh .yaml/.yml .txt .sql .jsx .mjs .css .html` are **NOT** candidate
    suffixes — files of those types never enter the inventory and can never be predicted.
  - Drop `_is_low_value_path_static` (L536): `docs/_generated*`, `*/_generated_*`, `*/pytest-tempfiles/*`,
    `*/.codex-test-temp/*`, `*/current_scout_cache/*`, `*/op-compare-*`.
  - Hard bounds: `MAX_FILES_WALKED = 12_000`; the whole walk also stops at the 1.5s deadline.
- IDF table `_build_path_idf` (L581):
  - For every inventory path, tokenize via `_path_components` (L575): split on `[/\._\-]+`, lowercase,
    keep components with len≥3.
  - `df[token]` = # of paths containing that component; `idf = min(log((N+1)/(df+1)) + 1, 4.0)`
    (`_IDF_CAP = 4.0`, L572).
  - Cached alongside inventory; if an old cache lacks the IDF column it is recomputed on load.

### Step B — first pass: path-name score + operational boost (over the FULL inventory)
For each `rel` in inventory (skipping `_is_low_value_path_for_prompt` — the prompt-dependent `reports/`
rule, L549: a `reports/…` path is dropped unless its lowercased rel appears literally in the prompt):

`score = _path_prompt_score(rel, terms, idf) + _operational_boost(prompt_lower, rel, boosts)`

- **`_path_prompt_score` (L748):**
  - `components = _path_components(rel)` (same split/len≥3 as IDF).
  - `weight = Σ over terms: idf.get(term, 1.0)` **but only for terms that are an EXACT component match**
    (`term in components`). OOV terms (not in IDF table) score weight 1.0 each.
  - return `int(min(weight, 24.0) * 25)`.
  - **Matching granularity = whole path component, NOT substring.** So prompt token `repo` credits a path
    only if some component is exactly `repo`; it will NOT match a component `report` or `repository`.
    Per-hit nominal value ≈ **25 × idf** (idf∈[~1,4] ⇒ ~25 to ~100 per component hit), capped at 24
    weight (≈600 raw).
- **`_operational_boost` (L800):** for each boost tuple `(prompt_needles, path_needles, value)`, if **any**
  prompt-needle is a substring of `prompt_lower` AND **any** path-needle is a substring of `path_lower`,
  add `value`. Boosts **stack** additively.
  - Built-in `_DEFAULT_OPERATIONAL_BOOSTS` (L263):
    - `("context pack","context-pack") × ("context_pack",) → 400`
    - `("first moves","first_moves") × ("first_moves",) → 250`
    - `("hook",) × ("/hooks/","_hook.py","_hook.ps1") → 350`
  - Plus repo/user boosts from `_load_extra_boosts` (L995), first file that parses wins, search order:
    `$WIZARD_GRAPHIFY_SCOUT_BOOSTS` → `<cwd>/.graphify-scout.json` → `~/.claude/graphify_scout_boosts.json`.
    Each entry needs non-empty `prompt[]`, `path[]`, and `score>0`.

These `(score, rel)` pairs are collected, then `scored.sort(key=(-score, rel))` and the **top
`MAX_CONTENT_SCORE_FILES = 256`** form the *content window*. (Files with path-score 0 can still be in the
window and can still surface via content match — they're just at the back of the sort.)

### Step C — second pass: content scan + mtime, over the ≤256-file window
For each `(score, rel)` in the window (short-circuiting to leave score unchanged once the 1.5s deadline
passes):

- `base = score + _content_score(root/rel, terms, idf)`.
  - **`_content_score` (L777):** read up to `MAX_READ_BYTES = 32_000` bytes; decode utf-8/replace;
    lowercase; if suffix ∈ `_COMMENT_STRIP_SUFFIXES` (L345: source-code suffixes) strip comments/docstrings
    via `_COMMENT_STRIP_RE` (L338, regex: `#…`, `//…`, `/*…*/`, `"""…"""`, `'''…'''`). Prose formats
    (`.md .json .toml .yaml .txt`) are left intact.
  - `weight = Σ over terms: idf.get(term,1.0)` for each term that is a **substring of the (comment-stripped)
    text** (`term in text` — substring, NOT word-boundary; so content matches are looser than path matches).
  - return `int(min(weight,24.0) * 18)`. Per-hit ≈ **18 × idf**, capped at 24 weight (≈432 raw).
- `adjust = _mtime_adjust(full, now) if base > 0 else 0` (`_mtime_adjust`, L829):
  - age `< 7 days` → `+50` (`_MTIME_RECENT_BOOST`).
  - age `> 180 days` → `-75` (`_MTIME_STALE_PENALTY`).
  - else `0`. (One `stat()` per windowed file.) **Only applied to files that already have base>0** — mtime
    never lifts a zero-overlap file over the floor on freshness alone.
- `enriched.append((base + adjust, rel))`.

### Step D — sort, floor, truncate
- `enriched.sort(key=(-score, rel))`.
- `result = [rel for score,rel in enriched if score >= MIN_EMIT_SCORE][: max(1, budget)]`.
  - **`MIN_EMIT_SCORE = 50`** (L72). Practical reading of the floor: ~2 path-component hits, OR ~3 content
    hits, OR 1 path hit + 1 content hit, OR 1 path-hit-on-a-recent-file (25·idf + 50 mtime). A single
    weak coincidental content hit (~18) does **not** clear it.

### Step E — generic-exploration top-up (`_is_generic_exploration_query` true only)
If the prompt matched a `_GENERIC_EXPLORATION_PHRASE`:
- `eps = _entry_point_paths(root, budget)` (`_ENTRY_POINT_CANDIDATES`, L276: `CLAUDE.md, AGENTS.md,
  README*, docs/*architecture*, pyproject.toml, package.json, Cargo.toml, CMakeLists.txt, go.mod, Makefile,
  src/main.*, src/lib.rs, src/index.*, main.*` — first that exist on disk).
- Reserve `reserved = min(len(eps), max(1, min(3, budget-1)))` slots (`_ENTRY_POINT_RESERVED_SLOTS = 3`).
- Final = `term_matches[: budget - len(chosen_eps)] + chosen_eps` (term-matches first, entry-points
  appended, de-duplicated). On a budget-8 prompt this yields ≤5 term-matched + 3 canonical first-reads.

---

## 3. Budget, rendering, persistence, logging

- **Budget** `_resolve_path_budget` (L980): `WIZARD_GRAPHIFY_SCOUT_BUDGET` int, clamped to
  `[MIN_PATH_BUDGET=4, MAX_PATH_BUDGET=64]`, default `DEFAULT_PATH_BUDGET=8`. (The brief's "emit top-8".)
- **Render** `_render_pack` (L925): two shapes.
  - default `SCOUT_HINT` block (`variant="graphify_scout_pack"`): a PRE-FLIGHT header + `cwd` +
    `CANDIDATE_PATHS (gate-enforced — your first Read must hit one of these to lift the smart-tool gate)`
    + the `- path` list + USAGE ("pick the ONE most relevant … do NOT pre-emptively read all") + IF-NONE-FIT
    advisory ("say so … the list comes from a static term-matching heuristic and can miss the right file").
  - `exact` `EXACT_MATCH` block — used by the exact-path short-circuit only.
- **Dedup** `_dedup_should_emit` (L1374): delegates to `hook_output_dedup.should_emit(slot, content)`;
  slot folds in `sha1(prompt)[:8]` so identical packs for *different* prompts each emit, but a re-fire of
  the *same* prompt with the *same* pack is silenced (paths still persisted). Fails **open** if the helper
  module is missing.
- **Persist** `_persist_predicted_paths` (L1394): writes `state["predicted_paths"] = {ts, paths:
  _absolutize_paths(cwd, paths)}` into session_state (via `hook_utils.load/save_session_state`) and resets
  `state["graphify_path_consumed"] = 0`. `_absolutize_paths` (L1353) makes them absolute (caps at 8) so the
  gate's equality check against absolute Read targets works. Fail-open.
- **Emissions log (GOLD)** `_record_emission` (L1082): appends one JSONL row
  `{ts, cwd, prompt_sha8 (sha256[:8]), mode, n, paths}` to
  `~/.claude/cache/graphify_scout/emissions.log` (override `WIZARD_GRAPHIFY_SCOUT_LOG_PATH`); single-step
  rotation at `_EMISSIONS_LOG_MAX_BYTES = 256*1024` → `.1`. `mode ∈ {exact, shortlist, fallback, anaphora}`.

---

## 4. The gate (why a wrong prediction is *costly*, not just unhelpful)

The emitted `CANDIDATE_PATHS` are stored as `predicted_paths` in session_state and the **separate**
smart-tool gate hook enforces them: the orchestrator's first `Read` must hit one of the predicted
(absolute) paths to set `graphify_path_consumed` and lift a gate that otherwise denies/penalizes
`Read/Glob/Grep`. `_persist_predicted_paths` resets `graphify_path_consumed=0` on every fresh fire so the
gate re-engages. Net effect: **if the right file is NOT in the top-k, the agent is pushed to first open a
wrong listed file (a wasted read) just to unlock its tools** — the precision miss is actively taxed, not
merely a missed hint. (The pack copy tries to soften this with "IF NONE FIT: say so", but the *gate
mechanism itself* still keys on the listed paths.)

---

## 5. The PreToolUse lane (secondary — not scored by the precision metric, but part of the system)

`_handle_pretooluse` (L1220): on `Glob/Grep/Agent/Task` it injects an `additionalContext` hint listing the
repo's canonical `_entry_point_paths`. Quota (`_preuse_should_emit`, L1149): **Agent/Task always emit**;
**Glob/Grep cap at 3 per (cwd, rolling 1h)** (`_PREUSE_GLOB_GREP_QUOTA=3`, `_PREUSE_TTL_SECONDS=3600`).
Content-deduped per `tool_name` slot (`_dedup_should_emit`). Fail-open. This lane is **purely structural
entry-points** — it does not look at the prompt terms at all.

---

## 6. The anaphora / follow-up lane (`_maybe_emit_anaphora`, L1486)

Fires only when `_should_render` is **False**. Requires: prompt len ≥2, no existing pack, and an
`_ANAPHORA_MARKER_RE` (L1470) hit (pronouns/demonstratives `it/this/that/there`, continuation words
`go/now/next/then/continue/please/ok`, follow-up verbs `commit/push/rebuild/test/run/build/fix`,
conjunctions `and/plus/or/so`). It then re-surfaces the prior `predicted_paths` from session_state if they
are `< 10 min` old (`_ANAPHORA_MAX_AGE_SECONDS`). Bare snake_case identifiers are deliberately **not**
anaphoric (a name, not a reference). Renders an `anaphora`-mode pack; the gate stays engaged across the
follow-up turn.

---

## 7. Compact weight/threshold table (the numbers a v2 must beat / preserve)

| Knob | Value | Where |
|---|---|---|
| Prompt token regex | `[A-Za-z0-9_]{3,}` (≥3 chars) | L303 |
| Stopwords | ~170 words incl. generic verbs | L314 |
| Path-name hit | `25 × idf(term)`, Σ capped at `24` weight | L774 |
| Content hit | `18 × idf(term)`, Σ capped at `24` weight | L797 |
| IDF | `min(log((N+1)/(df+1))+1, 4.0)` per whole component | L597, cap L572 |
| mtime recent (<7d) | `+50` (only if base>0) | L815/L837 |
| mtime stale (>180d) | `-75` (only if base>0) | L816/L839 |
| Default op-boosts | context_pack 400 / first_moves 250 / hook 350 | L263 |
| Emit floor `MIN_EMIT_SCORE` | `50` | L72 |
| Budget (top-k) | default `8`, clamp `[4,64]` | L69-71, L980 |
| Content window | top `256` by path-score | L73 |
| Content read cap | `32_000` bytes/file | L74 |
| Files walked cap | `12_000` | L75 |
| Runtime deadline | `1.5 s` | L76 |
| Inventory cache TTL | `300 s` | L77 |
| Exact-path max | `3` | L472 |
| Transcript anaphora prepend | last `2` reads | L1256 |
| Candidate suffixes | 22 exts (NO .go/.java/.rb/.sh/.yaml/.txt/.sql/.css/.html) | L119 |

---

## 8. TOP CONCRETE FAILURE MODES (where literal term-overlap mispredicts)

Ordered by expected impact on precision@8 / hit@8 for real DonutGame + Wizard_Erasmus dev tasks.

### F1 — Tooling / recipe / workflow intent → no literal term match (HIGH)
*"build the release"*, *"deploy to staging"*, *"run the schema migration"*, *"bump the version and tag"*.
The relevant targets are `justfile`/`Justfile` recipes, `scripts/*.ps1`, `*/bin/*`, `Makefile`,
`package.json` scripts, `Cargo.toml`/`pyproject.toml`. The literal matcher only credits a file whose
**path component** equals a prompt term; "build"/"deploy"/"release"/"schema" rarely appear as path
components of the actual tool file. **Worse:** `justfile`/`Makefile`/`*.sh`/`*.yaml` are mostly **outside
`_CANDIDATE_SUFFIXES`**, so several real tool surfaces aren't even in the inventory. The brief explicitly
calls this out as a v2 target (semantic/intent routing).

### F2 — Semantic intent / behavioral bug description → silent or noisy (HIGH)
*"the donut clips through the table when it respawns"*, *"score resets to zero after a power-up"*. No verb
trigger may fire (so the hook may not even render), and none of the salient nouns ("clip", "respawn",
"power-up") match the actual code files (which are named `physics.ts`, `collision.rs`, `spawn_manager.py`,
`scoring.ts`). The ranker has **no symbol/intent map** from behavior-words to the files that implement
them — it only does literal token overlap. Result: miss, or a list dominated by whatever file happens to
mention the word in a comment/string.

### F3 — Synonyms / morphology / abbreviations not unified (HIGH)
Component matching is **exact** after a len≥3 split. So:
- `auth` (prompt) ✗ `authentication.py` (component `authentication`); `config` ✗ `configuration`;
  `repo` ✗ `repository`; `init` ✗ `initialize`; `btn` ✗ `button`; `img` ✗ `image`; `db` (len 2!) is
  invisible on the prompt side entirely.
- Plural/singular and verb tense: `tests` vs `test`, `scoring` vs `score`, `collisions` vs `collision`.
There is **no stemming, no synonym table, no fuzzy/substring match on the path side** (substring only
exists on the *content* side, which is coarser and capped at 32 KB). The IDF that would most reward these
rare, discriminative tokens never gets a chance to fire because the exact-match gate rejects them first.

### F4 — The gate taxes every miss (HIGH severity multiplier)
Because of §4, any time F1/F2/F3 push the true file out of the top-k, the agent must open a *wrong* listed
file to unlock Read/Glob/Grep — converting a "missed hint" into a "forced wasteful read + a detour".
Low-precision predictions are therefore *worse than no hook*. A v2 must either raise precision sharply or
soften the gate (advisory-on-low-confidence; lift on ANY relevant read).

### F5 — Content scan is shallow + comment-stripped → deep/large files under-credited (MED)
Only the **first 32 KB** of each windowed file is scanned, and comments/docstrings are stripped from source
files. A term that lives past 32 KB, or only in a docstring/comment (e.g. a TODO that literally names the
bug), scores 0 on content. Large generated-but-tracked files (e.g. `graph.json`) get only their head
scanned. Combined with the 256-file content window, a relevant file whose *path* didn't rank in the top 256
is never content-scored at all.

### F6 — Pure keyword fire-gate ⇒ clear tasks get no pack (MED)
`_should_render` requires a literal trigger word/phrase or a path/extension token. A natural,
trigger-free task ("the table mesh is floating above the floor") yields **no pack** (only anaphora can
later fire). The decision to help is keyword-driven, not intent-driven — so the most colloquial bug reports
(common in game dev) are exactly the ones that get no shortlist.

### F7 — Common-token saturation despite IDF (MED)
IDF is **capped at 4.0** and applies per whole component. In a repo where a token like `hook`, `test`,
`scout`, or `game` is a component of dozens of paths, every one of them gets the (now low-IDF) credit, and
with the `hook→/hooks/` op-boost (+350) a generic "fix the hook" prompt can flood the top-8 with hook
files regardless of *which* hook. The cap prevents a rare token from dominating, but also flattens the very
signal that should disambiguate; there is no penalty for a term matching *too many* files in one prompt.

### F8 — Inventory blind spots by suffix + pruned dirs (MED)
Files whose suffix ∉ the 22 `_CANDIDATE_SUFFIXES` (`.go .java .rb .sh .yaml/.yml .txt .sql .jsx .mjs .css
.html .svg .glsl …`) are invisible — a web/game repo with `.css`/`.html`/`.glsl`/shader assets or a Go/Ruby
service simply can't surface those files. Likewise `build/`, `dist/`, `out/` are pruned — fine normally,
but a repo that keeps source under a dir literally named `build/` (or game assets under `out/`) loses them.

### F9 — No graph / co-edit / centrality signal at all (MED — the biggest *untapped* lever)
Despite `graphify-out/graph.json` (centrality, import edges, co-change) existing in the repo, the ranker
uses **none of it**. Two files that are imported together, or historically co-edited, or central hubs, get
no boost. When the prompt term matches a leaf helper but the agent actually needs the central module that
*uses* it (or vice-versa), the ranker can't bridge that — it has no edges. (And `wizard_db_graph.py`, the
only graph code nearby, is the *memory* graph, irrelevant here.)

### F10 — Mtime recency can mis-rank within a tie-band (LOW–MED)
`+50` for <7d / `-75` for >180d is a flat step, large relative to a single content hit (~18–72). A
recently-touched but only-tangentially-relevant file (e.g. a test you just edited) can leapfrog a stale but
*correct* core file once both clear the floor. Conversely a stable, rarely-edited core file (often exactly
the right answer for a "why does X work this way" question) eats a `-75` penalty for being old.

### F11 — Set-based prompt terms lose emphasis/repetition (LOW)
`_prompt_terms` returns a **set**, so a prompt that repeats "collision collision collision detection" gives
`collision` no more weight than a one-off mention. There is no prompt-side TF; emphasis the user signals by
repetition is discarded.

### F12 — Exact-path short-circuit is greedy/narrow (LOW)
`_resolve_explicit_paths` matches by basename across the tree and returns the **first** hit (max 3). In a
repo with several `mod.rs`/`index.ts`/`utils.py`, naming one ambiguously can surface the wrong directory's
copy, and because it short-circuits, the richer term+content scoring never runs to disambiguate.

---

## 9. One-line summary for downstream slices
Today = **fail-open static ranker**: keyword fire-gate → exact-path short-circuit → (cached inventory of 22
suffixes) → exact-component path score `25·idf` + capped IDF(4.0) + substring content score `18·idf` over a
≤256 window of the first 32 KB (comment-stripped) + flat mtime `±50/-75` + additive manual op-boosts →
floor 50 → top-8. **No symbols, no intent map, no synonyms/stemming, no graph/co-edit/centrality.** The
gate makes every top-k miss a *forced wasted read*. The highest-leverage v2 wins are intent→tool-surface
routing (F1/F2), synonym/stem unification so IDF can actually fire on rare tokens (F3), graph signals
(F9), and gate softening (F4).
