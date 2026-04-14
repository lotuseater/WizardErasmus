# Worker 2 Improvement Proposals: Verification, Automation & Context

## 1. Execution-Capable Subplan Reviews
**Objective**: Allow Fenrus to verify file assumptions and project structure during the subplan review phase, before workers begin implementation.

### Proposed Changes:
- **`src/team_app/team_prompt_builder.cpp`**: 
    - Modify `buildWorkerSubplanReviewPrompt` to include `targetedVerificationReviewRules()`.
    - Update the prompt instructions to explicitly encourage Fenrus to use `ls`, `grep`, or `read_file` to verify the existence of files or symbols mentioned in the subworker assignments.
- **Rationale**: Currently, Fenrus reviews plans based on his internal model and previous reconnaissance. Allowing execution during subplan review prevents "hallucinated" plans that depend on non-existent files, reducing wasted worker turns.

---

## 2. Automated Follow-up Lifecycle
**Objective**: Systematize the discovery and execution of next steps identified during final validation.

### Proposed Solution:
- **Extended Protocol**: Support three modes for `FOLLOW_UP` in Fenrus's validation verdict:
    1. `FOLLOW_UP: NONE` (Default)
    2. `FOLLOW_UP | START | <task>`: Automatically triggers a new run with the specified task in the same session.
    3. `FOLLOW_UP | DEFER | <task>`: Appends the task to `TEAM_PLAN.md` under a "Deferred Follow-up" section for future runs.
- **Implementation Logic**:
    - Update `parseValidationFollowUpTask` and `parseFollowUpDecision` in `src/team_app/team_types.h` to handle these pipe-delimited formats.
    - Enhance `AppWindow::onValidationDone` to branch based on the mode:
        - `START`: Call `startAutomaticFollowUpTask` (existing but needs to handle the new format).
        - `DEFER`: Append to `wf_.deferred_follow_up_notes` (logic already exists but can be improved to update `TEAM_PLAN.md` directly).
- **Automation**: Introduce a `TeamWorkflowController` method to automatically transition the state for `START` follow-ups without manual user intervention.

---

## 3. Shared Blackboard Context (System Facts)
**Objective**: Eliminate redundant reconnaissance (e.g., finding build directories or tool paths) across the 14-agent hierarchy.

### Proposed Mechanism:
- **Blackboard Store**: Repurpose or extend `wf.erana_advice_by_scope` into a more general `wf.shared_system_facts`.
- **Fact Discovery**: When an agent discovers a critical path (e.g., "Found active venv at .venv/"), they can output a special tag: `SYSTEM_FACT: <fact_description>`.
- **Context Injection**:
    - `TeamWorkflowController` parses these tags and stores them in `wf.shared_system_facts`.
    - `TeamPromptBuilder::buildProjectAndEnvironmentContext` is updated to include these facts in every subsequent agent prompt.
- **Benefits**: Significant token savings and increased "team intelligence" as workers benefit from each other's discoveries.

---

## 4. Integration Testing Phase
**Objective**: Provide a final, high-confidence verification step where a dedicated worker runs the full project test suite after all parallel worker edits are merged.

### Proposed Workflow:
- **New Phase**: Add `Phase::Integration` to the workflow (between Synthesis and Validation).
- **The Integration Worker**:
    - Triggered if the task involves multi-file edits or if Erasmus's plan explicitly requests an integration check.
    - Erasmus designates one worker (or a new `integration-worker`) to perform this role.
- **Implementation**:
    - Modify `src/team_app/team_workflow_controller.cpp` to transition to `Phase::Integration` after all primary workers are `APPROVE`d but before final synthesis.
    - The prompt for this phase provides the merged results of all workers and asks the Integration Worker to run the full test suite and report any regressions.
- **Dependency**: Worker 1 alignment (for workflow transition).

---

## 5. Automation Prefix Support
**Objective**: Address the implementation gap where `automation_prefix` in `launch_instance` is acknowledged but not applied.

### Proposed Changes:
- **`src/team_app/agent_process.cpp`**: Update the process launch logic to prepend the `automation_prefix` to the command or apply it to the environment if it's meant to be a CLI-level prefix.
- **`src/team_app/automation_controller.cpp`**: Ensure the prefix is correctly passed through the MCP bridge to the underlying `launch_instance` call.
- **Rationale**: This allows for better isolation and tagging of automated runs when multiple instances are active.
