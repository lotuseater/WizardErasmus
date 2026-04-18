# Worker 2: Portable Codex Hook And Skill Rollout

Date: 2026-04-17

## Scope and grounding

This memo stays intentionally smaller than the older cognitive-enhancement stack.
It is grounded only in:

- `conversation_cognitive_enhancement.md`
- `docs/team_app_windows_tools_and_hooks.md`
- `docs/cognos_borrow_codex_hooks_improvements.md`
- `docs/worker1_cognos_borrow_codex_blueprint.md`
- `docs/tool_and_hook_rollout.md`
- `config/tool_rollout/ladder.json`
- `src/mcp/hooks/*`
- `scripts/wizard_tool_rollout.py`
- `scripts/verify_build_tree.py`

The goal is the smallest portable rollout that can work outside this repo for Codex, while staying low-noise and advisory-by-default.

## Non-negotiable boundaries

1. Preserve governor invariants. Any Codex-wide rollout must not bypass or dilute `src/security/governor.h` / hard blocks.
2. Preserve the C++/Python boundary contract. Hooks may advise around DAB usage, but they must not weaken the `dab.py` JSON boundary or hide subprocess/schema failures.
3. Keep Prolog/ProbLog out of the default lane. They are justified only for explicit logic-heavy tasks where deterministic inference materially beats prompt-only reasoning.

## Recommended cross-project rollout tiers

### Tier 0: Default safe baseline

Use this everywhere first.

- Generated machine-local rollout config with explicit workspace roots.
- Quiet advisory output contract only:
  - silence on low-signal turns
  - short structured output on high-signal turns
  - no mandatory prompt block
- Cache and cache-hygiene hook patterns only when the host supports them:
  - pretool cache short-circuit
  - posttool cache population
  - edit-triggered invalidation
- Stale-build guard on verification/build-test flows only, not on ordinary chat.
- Optional read-mostly adapter tools if a project already has them, but Tier 0 does not assume any product-local bridge, GUI-automation stack, or repo-specific MCP surface.

Why this is the baseline:

- It is repo-agnostic.
- It stays within the small operational hook patterns already present in `src/mcp/hooks/`.
- It avoids coupling the default lane to project-specific binaries, bridge provisioning, or tool names.

Tier 0 portability contract:

- No required dependency on product-local binaries, branded bridge names, GUI-automation stacks, or repo-local MCP tool names.
- No required dependency on repo-local databases, repo-local memory schema, or project-specific rollout YAML shape.
- No branded tool-name references in the baseline prompt, hook payloads, canaries, or user-facing docs.
- Inputs are limited to:
  - Codex runtime
  - Python for local hook execution
  - explicit workspace-root allowlist
  - local cache storage
  - optional host-provided read-mostly adapter tools
- Output is limited to:
  - silent pass on low-signal turns
  - short structured advisory payloads on high-signal turns
  - fail-open cache behavior except for explicit workspace-root mismatch or stale-build guard failures

Tier 0 acceptance test:

1. Remove all project-local MCP servers and binaries from the target machine.
2. Provide only Codex, Python, local hook files, and explicit workspace roots.
3. Run the Tier 0 canaries in an unrelated repo.
4. Confirm:
   - no reference to project brands, product-local adapters, GUI-automation stacks, or repo-local tool names
   - low-signal prompts stay silent
   - build/test prompts still get stale-build protection
   - cache hooks still fail open on internal errors
   - no hook requires repo-local DB state or project-local rollout-pack artifacts

Current status:
This memo now defines a repo-agnostic Tier 0 contract, but the checked-in
rollout-pack generator path is still a project-local adapter implementation,
not the fully generic Tier 0 pack generator. Treat the generic Tier 0 as the
acceptance target and the current rollout script as one project-local adapter
that partially demonstrates it.

### Tier 1: Optional advisory hooks

Enable only after Tier 0 is stable in a project or machine pilot.

- Quiet `codex_preflight` wrapper path only when signal is non-trivial.
- Stale-build guard before build/test verification flows.
- Structured advisory outputs with fixed fields:
  - `severity`
  - `signal`
  - `actionable_items`
  - `evidence`
  - `suppressed`
- Optional command/tool catalog lookup for help text, canaries, and tool descriptions.
- Optional selective memory/context retrieval before edits, but only when the request clearly implies edit/debug/retry/build-failure context.

Policy:

- Advisory only by default.
- Suppress on greetings, trivial repo questions, and low-signal asks.
- Do not auto-run visual/DAB or process-execution hooks in this tier.

### Tier 2: Explicit opt-in heavy reasoning lane

This is not a default rollout. It requires explicit project opt-in and reviewer signoff.

- Project-local memory retrieval beyond the read-mostly baseline.
- Heavier pre-edit reasoning bundles.
- Project-local argumentation, hypothesis ranking, or formal reasoning aids.
- Prolog/ProbLog only for cases like:
  - rule satisfaction and contradiction checks
  - configuration/policy validation
  - deterministic dependency or prerequisite reasoning
  - bounded logic puzzles where the LLM is likely to hallucinate inference steps

Hard exclusion from this lane unless explicitly justified:

- always-on cognitive pulse blocks
- broad prompt-stack injection
- global visual verification hooks
- automatic session-stop/commit blockers
- repo-specific memory systems and large cross-project knowledge graphs

## Existing Wizard adapter profile, not the Codex-wide default

Wizard's current `SafeFiltered` bridge remains a useful example adapter profile,
but it is not the portable Tier 0 default and should not define the generic
Codex naming surface.

- Source of truth: `config/tool_rollout/ladder.json`
- Provisioning path: Team App / rollout-pack generated Wizard bridge
- Current read-mostly example tool set:
  - `kb_status`
  - `search_symbols`
  - `smart_context`
  - `recall_lessons`
  - `get_project_notes`
  - `recall_procedure`
  - `cognitive_pulse`
  - `prepare_context`
  - `error_diagnosis`
  - `tool_usage_stats`

How to talk about it in cross-project rollout:

- Describe the baseline as capabilities, not as the `SafeFiltered` brand.
- Say "read-mostly tool adapter" or "project adapter profile" outside Wizard.
- Keep the branded tool list only in Wizard-local docs, Team App settings, and rollout-pack implementation details.

Why it is demoted from Tier 0:

- It depends on Wizard-specific bridge provisioning documented in `docs/team_app_windows_tools_and_hooks.md`.
- It assumes a local Wizard binary and config path.
- It is a good adapter for Wizard-enabled machines, not a Codex-wide portable baseline.

## Portable hook and skill shortlist

### 1. Workspace-root pinning

Portable and should be default.

- Keep generated machine-local configs as the only supported path for cross-project rollout.
- Fail closed only on root mismatch, because wrong-root execution is a real safety failure.
- Reuse the existing rollout-pack pattern in `scripts/wizard_tool_rollout.py`.

Rationale:
Wrong workspace scope creates the highest-value failure mode: tools indexing or advising against the wrong repo.

### 2. Structured low-noise hook outputs

Portable and should be default for advisory hooks.

- Standardize hook output framing so it is predictable and suppressible.
- Keep payloads short and machine-readable first, prose second.
- Treat silence as the normal path for low-signal events.

Recommended output contract:

```json
{
  "severity": "info|warn|block",
  "signal": "none|low|medium|high",
  "actionable_items": ["..."],
  "evidence": ["..."],
  "suppressed": false
}
```

Rationale:
The current cache hooks succeed because they are small and fail-open. The large older hook stacks failed on noise, not on lack of ideas.

### 3. Stale-build guard

Portable and should be baseline for verification flows, not for every chat turn.

- Reuse `scripts/verify_build_tree.py`.
- Run it before rollout verification, build canaries, or automated build/test helper commands.
- Keep it outside the stale `build/` dependency by allowing explicit `--build-dir`.

Rationale:
This is a justified fail-closed check. A stale foreign build directory can produce false confidence and wrong follow-up actions.

### 4. Command/tool catalog generation

Portable and good Tier 1 advisory infrastructure.

- Borrow the Cognos command-catalog pattern, but keep it light.
- Use one generated source of truth for:
  - canaries
  - help text
  - capability summaries
  - policy/risk class
- Do not tie it to a giant cognitive framework.

Rationale:
This reduces drift between docs, rollout scripts, and the user-facing bridge surface.

### 5. Selective memory/context retrieval before edits

Portable only when narrowly scoped.

- Trigger only for edit/debug/retry/build-failure asks.
- Limit retrieval to a few ranked items with concrete evidence.
- Prefer procedural/project notes over large cross-project semantic recall.
- Keep it advisory unless the project has opted into a heavier reasoning lane.

Rationale:
The useful lesson from older conversations is relevance ranking, not large memory volume.

## Reuse from older conversations

### Still useful operational patterns

- Hooks beat prompt instructions for behavior that must happen consistently.
- Low-noise preflight is useful when it suppresses itself on low-signal turns.
- Selective context retrieval before edits/debugging is valuable.
- Shared cache with invalidation is portable and already implemented in a small, defensible way.
- Tiered rollout with canaries and rollback is the right operational model.
- Build-tree verification before tool rollouts is a strong portable safety check.

### Keep project-local

- Deep project memory graphs and cross-project knowledge linking.
- DAB visual verification and screen/OCR-driven post-tool checks.
- Team App reviewer traces and repo-specific workflow gates.
- Anything tied to Wizard-specific DB schema or Team App orchestration.
- Detailed cognitive routing tuned to Wizard tool names and local failure patterns.

### Too heavy for default Codex rollout

- Always-on cognitive pulse injection on every prompt.
- Global multi-hook bundles with response validation, stop guards, and commit guards.
- Large prompt-level cognitive protocols intended to compensate for hook gaps.
- Cross-project memory systems that write state automatically.
- Prolog/ProbLog as a general-purpose thinking layer.

Why not default:

- The older conversation shows useful ideas, but also repeated growth toward a large cognitive stack.
- That stack is not portable, not low-noise, and not justified for every Codex session.

## Prolog / ProbLog guidance

Prolog/ProbLog may benefit Codex, but only in bounded cases where symbolic inference is genuinely better than natural-language reasoning:

- explicit rule evaluation
- dependency/prerequisite closure
- policy or permission checks
- contradiction detection in structured facts
- alternative-hypothesis pruning when the hypothesis space is already formalized

Do not use Prolog/ProbLog by default for:

- ordinary coding
- repo navigation
- common debugging
- memory retrieval
- tool routing
- generic planning

Portable conclusion:
Treat Prolog/ProbLog as an explicit heavy-reasoning skill, not as a baseline hook.

## Verification plan without the stale `build/` tree

1. Hook regression tests
- Run the existing cache-hook test suite directly with Python.
- This validates the advisory, fail-open portable hook set without depending on CMake.

2. Stale-build guard tests
- Run `scripts/verify_build_tree.py` against:
  - a missing/non-build directory to confirm fail-closed behavior
  - a synthetic temporary build tree if needed to confirm pass behavior
- Do not trust the repo `build/` directory unless separately validated.

3. Rollout-script dry verification
- Use `scripts/wizard_tool_rollout.py print-canaries`.
- Use `create-pack` output inspection to verify workspace-root pinning and low-noise defaults.
- Avoid `verify-step` unless a clean build tree is provided explicitly.

4. Cross-project portability checks
- Confirm that portable hooks depend only on:
  - Python
  - machine-local config
  - explicit workspace roots
  - local cache storage
- Confirm they do not assume Wizard-specific DB state, DAB availability, or Team App.
- Confirm the canaries and documentation shown to the user do not mention Wizard-local tool names when running Tier 0 outside this repo.

5. Hard portability proof
- Run Tier 0 on a non-Wizard repo with no Wizard binary, no Wizard MCP server, and no `config/tool_rollout/ladder.json`.
- If any Tier 0 step still requires `kb_status`, `search_symbols`, `smart_context`, `recall_lessons`, or other Wizard adapter tools, Tier 0 has failed the portability bar and the implementation remains Tier 1+/adapter-only.

## Minimal implementation recommendation

If this is rolled out beyond Wizard, the smallest worthwhile package is:

1. Workspace-root-pinned generated rollout config.
2. Structured low-noise advisory hook contract.
3. Cache hooks with fail-open behavior where the host supports them.
4. Structured quiet preflight as an opt-in.
5. Stale-build guard for build/test verification paths.
6. Optional project adapter profile layered on top, such as Wizard `SafeFiltered`.

Portable naming rule:
When the target is Codex "everywhere," docs and prompts should name generic
hook/tool capabilities first and only mention Wizard-branded surfaces as one
implementation example.

Implementation consequence:
Until there is a generator path and canary set that satisfy the Tier 0 contract
without Wizard surfaces present, portability remains only partially achieved.

Everything else should require explicit project opt-in.
