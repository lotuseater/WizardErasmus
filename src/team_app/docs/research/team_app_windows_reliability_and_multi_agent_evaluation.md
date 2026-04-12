# Team App Windows Reliability And Multi-Agent Evaluation

Date: 2026-04-13

## Scope

This note combines:

- the Windows startup and restore reliability work landed in this branch
- live validation against a real restored Team App session using the real Windows Codex launcher
- a clean delete-and-rebuild of `build/`
- a lightweight Team App vs single-agent Codex benchmark on this repo
- an external best-practices review
- independent findings previously provided by another agent

The benchmark tasks were intentionally run in read-only mode on the real repo so the comparison measured orchestration and reasoning quality without adding unrelated write conflicts to an already active engineering branch.

## Executive Verdict

The current Team App architecture is now materially better on Windows startup, launcher repair, and restore recovery than it was at the start of this work. Fresh Team App sessions use the documented safe Codex tool tier by default, invalid bridge binaries are repaired, corrupted startup artifacts no longer require manual user repair, and paused restore work can automatically fail over from a capacity-limited launcher to Codex.

The multi-agent product result is mixed:

- Team App is now much more reliable on Windows than before.
- Team App full mode still pays a heavy coordination and control-plane cost on real Codex runs.
- Single-agent Codex was the better default on the three benchmark tasks I ran here.
- Team App remains attractive for larger, naturally decomposable work, but only if the planning/review pipeline is tightened further.

That matches both the independent prior analysis and the external literature: single-agent should stay the default baseline, and multi-agent should be used when the task is truly parallel, supervision is explicit, and evals prove that the extra orchestration is buying something real.

## What Was Implemented

### Windows launch and startup hardening

Implemented in this branch:

- Team App now defaults to `Codex` with the existing `SafeFiltered` bridge path for Team App sessions.
- Windows startup scripts validate the resolved `wizard_erasmus.exe` target and repair/rebuild when the binary is missing or invalid.
- Team App bridge setup now repairs invalid or missing bridge binaries before attempting MCP provisioning.
- Codex and Claude CLI resolution on Windows was corrected to prefer valid launchers and honor `WIZARD_CODEX_CLI` / `WIZARD_CLAUDE_CLI` overrides.

Primary touched files:

- `scripts/start_wizard.ps1`
- `start_server.bat`
- `start_server.vbs`
- `src/team_app/environment_service.cpp`
- `src/team_app/launch_profile_utils.cpp`
- `src/team_app/console_shell.cpp`
- `src/team_app/agent_process.cpp`

### Restore and runtime recovery hardening

Implemented in this branch:

- provider-capacity responses are classified as failures instead of being mistaken for successful plan/review text
- paused restore work can auto-switch to Codex and retry without the user manually changing the launcher
- restored pending resumes are replayed through the deferred resume timer instead of a one-shot stalled path
- provider-capacity retries are distinguished from manual-only pauses more carefully in restore/session state
- agents that already prefer Codex now still enter the automatic failover path when the saved paused work came from a non-Codex lane

Primary touched files:

- `src/team_app/team_types.h`
- `src/team_app/agent_process.cpp`
- `src/team_app/session_restore_service.cpp`
- `src/team_app/app_window.cpp`
- `src/team_app/team_workflow_controller.cpp`
- `src/team_app/test_team_app.py`
- `tests/unit/session_restore_service_test.cpp`
- `tests/unit/team_app_shared_compile_guard_test.cpp`
- `tests/unit/team_workflow_controller_test.cpp`

### Multi-agent workflow improvements requested by the prior analysis

The independent prior analysis called out:

- dynamic worker count instead of forced `3x3`
- optional subworker layer
- execution-capable reviews
- plan-structure validation before worker launch
- parallel reviews
- worker dependency awareness
- stronger decision parsing
- follow-up auto-execution

Those themes are now largely reflected in this branch:

- dynamic `1..3` worker planning
- direct worker execution without mandatory subworkers
- execution-capable completion review and validation prompts
- improved review decision parsing
- validation follow-up auto-execution
- prompt/controller updates for dependency-aware planning

Primary implementation areas:

- `src/team_app/team_prompt_builder.cpp`
- `src/team_app/team_workflow_controller.cpp`
- `src/team_app/team_workflow_state.h`
- `src/team_app/team_types.h`

Representative tests that now exist:

- `TeamAppSharedCompileGuard.TeamPlanParsingSupportsDynamicWorkersAndDirectExecution`
- `TeamWorkflowControllerTest.SpawnWorkersHonorsExplicitWorkerCount`
- `TeamWorkflowControllerTest.FinishWorkerSubplanReviewCanLaunchDirectWorkerExecution`
- `TeamPromptBuilderTest.CompletionReviewAndValidationPromptsAllowTargetedVerification`
- `TeamWorkflowControllerTest.CompletionReviewRunsLeadersInParallelAndWaitsForBothApprovals`

## Reliability Validation

### Clean rebuild

I deleted `build/`, reconfigured, rebuilt, and ran the full native test suite.

Final successful fresh-tree timings on this machine:

| Step | Time |
|---|---:|
| `cmake --preset default` | 15.13s |
| `cmake --build build` | 195.37s |
| `ctest --test-dir build --output-on-failure` | 15.93s |

Result:

- `216/216` tests passed
- `TeamAppProcessContractTest.UnsupportedPlatform` was skipped as expected

Important diagnosis:

- the earlier “clean build is broken/slow” problem was not just compile time
- after deleting `build/`, the default preset could pick `C:/LLVM-ET-Arm/bin/clang++.exe` from `PATH`
- that broke fresh configure before the project could even build
- this branch fixes that by pinning `CMAKE_CXX_COMPILER` to `cl.exe` in `CMakePresets.json`

That means the current clean-build path is now reproducible from a deleted `build/` on this machine.

### Restore validation with real saved session and real Codex launcher

I launched Team App against a real saved restore file:

- `C:\Users\Oleh\AppData\Local\wizard_team_app\runs\restoreprobe_b292b96c_18724_20260412_234851\session_restore.json`

Observed behavior:

- session restored successfully
- no Windows Script Host or “Unsupported 16-Bit Application” dialog appeared during the tested launches
- Erasmus, Fenrus, and `worker-3` were restored as paused resumable lanes
- Team App automatically switched those lanes to Codex after provider-capacity failures without manual launcher changes
- the restore chat log showed automatic resume attempts and automatic Codex failover messages

Representative observed chat/system behavior:

- `Resuming Fenrus after a transient CLI exec failure.`
- `Fenrus automatically switched to Codex after the previous launcher reported a capacity limit.`
- `Worker 3 automatically switched to Codex after the previous launcher reported a capacity limit.`

Important nuance:

- the restore path itself recovered automatically
- the pending resumes remained because the provider-capacity condition persisted during the live run
- that is still a user-visible product issue, but it is a different issue from “Team App requires a manual launcher switch to recover”

### Focused regression coverage added during this work

Key coverage that passed:

- Python automation:
  - `test_restored_paused_claude_work_auto_switches_to_codex_without_manual_launcher_change`
  - `test_restored_provider_capacity_pause_auto_retries_when_agent_already_prefers_codex`
- Native tests:
  - `SessionRestoreServiceTest.LoadRestoreStateKeepsProviderCapacityPauseManual`
  - `TeamWorkflowControllerTest.RestoreMissingPendingResumeStateDoesNotAutoRetryCapacityPause`
  - `TeamAppSharedCompileGuard.CapacityFailuresRequireManualOrLauncherFailoverInsteadOfRetryLoop`

## Benchmark Methodology

### Setup

- Repo: `C:\Users\Oleh\Documents\GitHub\Wizard_Erasmus`
- Team App mode: full Team App, real Windows Codex launcher (`C:\Users\Oleh\.dotnet\tools\codex.cmd`)
- Single-agent baseline: `codex exec`, real launcher, read-only sandbox
- No code edits allowed in the benchmark tasks
- Goal: measure coordination overhead and answer quality, not patch application throughput

### Tasks

| Task | Intent |
|---|---|
| Small | diagnose clean Windows compiler selection failure after deleting `build/` |
| Medium | trace restore behavior for provider-capacity failures and auto-recovery |
| Large | recommend architectural improvements for Team App’s worker/review/follow-up flow |

### Caveat

These were real repo tasks, but they were read-only analysis tasks rather than write-and-verify implementation tasks. That keeps the comparison fair on a dirty engineering branch, but it also means the benchmark emphasizes orchestration cost and answer quality more than edit-application throughput.

## Benchmark Results

### Raw results

| Mode | Task | First useful output | End-to-end | Completed | Notes |
|---|---|---:|---:|---|---|
| Team App full | Small | 17.85s | 107.01s | No | stayed in planning; Fenrus reviewing; produced a worker plan but no completed answer |
| Single agent | Small | 10.78s | 60.08s | Yes | completed answer |
| Team App full | Medium | 17.57s | 134.75s | No | stayed in planning; automation snapshot timed out |
| Single agent | Medium | 4.79s | 145.48s | Yes | completed detailed answer |
| Team App full | Large | 17.83s | 139.91s | No | stayed in planning; automation snapshot timed out |
| Single agent | Large | 9.01s | 186.81s | Yes | completed detailed answer |

### What those runs showed

1. Team App full mode reached useful visible output quickly, but it spent that time in orchestration rather than finishing the task.

2. On the small task, Team App produced a plausible planning result, but it did not finish within the run window. The result it did produce was also wrong in an important way: it recommended adding `CMAKE_C_COMPILER`, while the actual final fix in this branch was to pin `CMAKE_CXX_COMPILER` and keep the preset clean for this C++-only project.

3. Single-agent Codex completed all three tasks. It was not perfect either: the small-task answer made the same mistaken `CMAKE_C_COMPILER` recommendation until the actual clean-build verification proved otherwise. That is a useful reminder that verification matters more than how many agents are involved.

4. On the medium and large tasks, Team App full mode remained in planning long enough that the automation control plane stopped responding to snapshot calls. Even if the agents were still working, that is product debt: a manager UI that becomes hard to inspect during live work is not operationally healthy.

5. Fenrus was present and active in the full-team runs, but the extra leadership lane did not translate into a faster or more correct result on these sequential analysis tasks.

## Interpretation

### Where Team App is stronger now

- Windows startup and restore are substantially more self-healing than before.
- Restore-to-Codex failover now works automatically on real saved work.
- Full-team mode can reach useful early output in under 20 seconds on this machine.
- Dynamic workers and optional direct execution are better defaults than the old fixed decomposition.

### Where single-agent still wins

- lower control-plane overhead
- more predictable completion on sequential code-reading tasks
- lower user-supervision burden
- fewer failure surfaces in review/restore/scheduling logic

### Where Team App full mode is still paying unnecessary cost

- too much planning/review scaffolding before the first real answer lands
- review topology still mixes “parallelism” with unclear approval authority
- control/UI responsiveness degrades during longer live runs
- project indexing output is still low-signal in practice (`420 files, 1 languages: markdown (1)` was not a useful summary of this repo)

## Comparison With The Prior Independent Analysis

Another agent’s independent summary said:

- Team mode only clearly pays off for large, naturally parallel tasks
- forced `3x3` decomposition was too rigid
- read-only reviews weakened validation
- full-mode call volume was much higher than simple/single-agent mode

My direct work and measurements agree with the overall direction.

### Where the prior analysis was confirmed

- dynamic worker count was the right change
- optional subworkers were the right change
- execution-capable reviews were the right change
- single-agent should remain the default baseline
- multi-agent overhead is real and visible

### Where I would sharpen the recommendation

- the next biggest problem is not “add even more parallelism”
- the next biggest problem is to reduce ambiguous review authority and planning churn
- Team App needs stronger workflow state and better inspectability under live load before more team complexity is added

## External Literature Synthesis

The outside guidance matched what showed up locally:

- OpenAI recommends maximizing a single-agent baseline first, then introducing more agent structure only when the task actually needs it and evals prove it helps.
- OpenAI’s Codex write-up stresses up-front planning and strong environment setup; this branch’s Windows fixes clearly mattered before any benchmark result could be trusted.
- Anthropic’s production multi-agent work favors orchestrator-worker patterns with explicit delegation and bounded parallelism.
- Google Research reports that multi-agent systems help on parallelizable tasks but often lose on sequential ones because coordination cost dominates.
- Matthew Rocklin’s practitioner write-up reaches a similar practical default: keep one primary agent, add helpers for side work, and avoid unnecessary swarm behavior.
- GitHub’s guidance is especially relevant here: multi-agent systems should be treated like distributed systems with typed boundaries, retries, durable intermediate state, and strong observability.

Sources:

- OpenAI, *A practical guide to building AI agents*: <https://openai.com/business/guides-and-resources/a-practical-guide-to-building-ai-agents/>
- OpenAI, *How OpenAI uses Codex*: <https://openai.com/business/guides-and-resources/how-openai-uses-codex/>
- Anthropic, *How we built our multi-agent research system*: <https://www.anthropic.com/engineering/multi-agent-research-system>
- Google Research, *Towards a science of scaling agent systems: when and why agent systems work*: <https://research.google/blog/towards-a-science-of-scaling-agent-systems-when-and-why-agent-systems-work/>
- Matthew Rocklin, *AI Multi-Agent Workflows*: <https://matthewrocklin.com/ai-multi-agent/>
- GitHub, *Multi-agent workflows often fail. Here’s how to engineer ones that don’t.*: <https://github.blog/ai-and-ml/generative-ai/multi-agent-workflows-often-fail-heres-how-to-engineer-ones-that-dont/>

## Recommended Next Moves

### Product defaults

- Keep single-agent or Team App simple mode as the default baseline for most tasks.
- Use Team App full mode when the task is truly decomposable and the user actually wants supervision overhead.

### Workflow changes

- change review topology from “parallel dual authority” to “one blocking reviewer plus optional advisory reviewer”
- keep `1..3` workers, but add structured worker dependencies instead of treating dependency text as prompt-only metadata
- replace the current binary direct-vs-subworkers mode with a hybrid child-task model
- turn deferred follow-ups into structured workflow items instead of string notes

### Reliability and observability changes

- harden the automation/control plane so `snapshot`, summary, and chat inspection stay responsive during longer live runs
- improve project indexing summaries so leaders start from a useful repo model instead of a low-signal file-count stub
- persist and expose richer restore state for “auto-recovered”, “retrying”, and “provider blocked again after failover”

## Bottom Line

This branch made Team App much more viable on Windows. Startup is safer, clean builds are reproducible again, and restore recovery no longer depends on the user manually flipping launchers.

But the benchmark result is clear: Team App full mode is not yet a better default than single-agent Codex for ordinary sequential engineering tasks in this repo. The next wave of work should focus on reducing orchestration cost, clarifying approval authority, and keeping the app inspectable under load, not on making the team topology even more elaborate.
