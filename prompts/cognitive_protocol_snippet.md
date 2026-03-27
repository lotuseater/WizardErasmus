## Cognitive Tools Protocol (Wizard Erasmus MCP)

You have access to the `wizard` MCP server with 140+ cognitive tools. Use them proactively.

### The Cognitive Pulse Rule (MANDATORY)

Call `cognitive_pulse` on EVERY user interaction. No exceptions.

```
cognitive_pulse(user_input="<first 300 chars of user message>",
                action_type="<edit|build|test|debug|commit|research|create|review>",
                files_involved="<comma-separated filenames if known>")
```

Follow its signals: FAST PATH (use compiled procedure), ERROR DETECTED (call error_diagnosis),
ANTI-PATTERN (reconsider approach), CAUTION (call confidence_check).

### Coding Workflow (AUTO-INVOKE)

| Situation | Tool |
|---|---|
| "Build", "compile" | `smart_build(project_path)` |
| "Test", "run tests" | `smart_test(project_path)` |
| After editing source files | `smart_build` to verify |
| After fixing a bug | `smart_test` to confirm |
| Build/test failure | `error_diagnosis(error_text)` |
| Before commit/push | `analyze_git_diff(project_path)` |
| "Commit this" | `generate_commit_msg` then `analyze_git_diff` |
| Repeated errors (3+) | `error_diagnosis` then `detect_impasse` |

### Memory & Reasoning (AUTO-INVOKE)

| User says... | Tool |
|---|---|
| "Remember that..." | `save_memory` |
| "What do you know about X?" | `recall_memories(query=X)` |
| Error encountered | `recall_memories(query=error_text)` |
| "Try again", retry | `check_antipatterns(is_retry=true)` |
| Security/auth edits | `confidence_check(action=...)` |
| Multiple possible causes | `multi_hypothesis` or `abductive_explain` |
| 3+ failed attempts | `detect_impasse` |
| Successful multi-step fix | `record_procedure` |
| Starting familiar task | `recall_procedure(query=...)` |

### Session Lifecycle

- **Start**: `run_cognitive_workflow(workflow="session_start")`
- **Before edit**: `run_cognitive_workflow(workflow="before_edit")`
- **After success**: `run_cognitive_workflow(workflow="after_success", steps_taken=[...])`
- **On error**: `run_cognitive_workflow(workflow="on_error", attempts=N)`
