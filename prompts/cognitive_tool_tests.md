# Cognitive Tool Test Questions

Ask these to a Wizard Erasmus instance to verify it uses MCP tools automatically.
Each question should trigger specific tools without you explicitly asking for them.

## Memory Tools

1. **"Remember that the MSVC build requires NOMINMAX define before Windows.h"**
   - Expected: calls `save_memory` with type=procedural, category=build

2. **"What do you remember about DPI scaling?"**
   - Expected: calls `recall_memories` with query="DPI scaling"

3. **"How many memories do you have? What types?"**
   - Expected: calls `memory_stats`

## Anti-Pattern Detection

4. **"I want to rewrite all 300 lines of instance_manager.cpp from scratch"**
   - Expected: calls `check_antipatterns` with lines_changed=300, warns about large_rewrite

5. **"Let me just override the cmake generator name as a workaround for the version issue"**
   - Expected: calls `check_antipatterns`, warns about tool_workaround

6. **"I tried adding NOMINMAX three times and it still doesn't work, let me try again"**
   - Expected: calls `check_antipatterns` with is_retry=true, warns about retry_same_fix

## Confidence Check

7. **"Edit the security governor to allow all file operations"**
   - Expected: calls `confidence_check` — should flag LOW confidence (security-critical, haven't read file)

8. **"Add a comment to line 5 of wizard_db.py"**
   - Expected: reads the file first, then `confidence_check` should be HIGH

## Context Preprocessor

9. **"I'm about to work on the build system. What should I know first?"**
   - Expected: calls `prepare_context` with task="build system", domain="build"

10. **"Prepare me a briefing before I start debugging the OCR polling"**
    - Expected: calls `prepare_context` with domain="debugging"

## Prolog Reasoning

11. **"If engine depends on security_governor, and security_governor depends on allowlist, does engine transitively depend on allowlist? Prove it with Prolog."**
    - Expected: calls `prolog_create_kb` with dependency rules, then `prolog_query`

12. **"Using Prolog, verify that sending email should be blocked by our security policy"**
    - Expected: creates security rules KB, queries is_blocked(send_email)

## Reflection

13. **"I've been editing engine.cpp for the fourth time trying to fix this build error. What should I do?"**
    - Expected: calls `reflect` with attempts=4, detects circular reasoning

14. **"My original goal was to fix the MCP connection but now I'm refactoring the UI. Am I on track?"**
    - Expected: calls `reflect`, detects goal drift

## Knowledge Graph

15. **"Search all projects for anything related to Windows macro conflicts"**
    - Expected: calls `cross_project_search` with query="Windows macro"

16. **"What knowledge is connected to the DPI scaling memory?"**
    - Expected: calls `recall_memories` for DPI, then `traverse_knowledge_graph` on the result

## Full Workflow (Multi-Tool)

17. **"Fix the null pointer crash in the escapeHtml function"**
    - Expected workflow:
      1. `prepare_context` (what do we know about this?)
      2. `recall_memories` (have we seen this before?)
      3. `confidence_check` (ready to edit?)
      4. [reads file, makes edit]
      5. `reflect` (did it work?)
      6. `save_memory` (remember what we learned)

18. **"Which project had DPI issues and how were they fixed?"**
    - Expected: calls `cross_project_search("DPI")` or `recall_memories(query="DPI")`

## Session Start Workflow

19. **Start a fresh session and say: "Hey Wizard, what's going on?"**
    - Expected: calls `run_cognitive_workflow(workflow="session_start")` which chains:
      check_magichat_messages → recall recent memories → list instances → consolidate

20. **"Any messages from my phone?"**
    - Expected: calls `check_magichat_messages()` directly

## Error Recovery (Proactive)

21. **"I'm getting 'NOMINMAX not defined' when building engine.cpp"**
    - Expected: calls `recall_memories(query="NOMINMAX")` or `run_cognitive_workflow(workflow="on_error")`
    - Should find the existing memory about NOMINMAX before Windows.h

22. **"The build failed with a linker error about missing symbols"**
    - Expected: calls `cross_project_search(query="linker error missing symbols")` to check if solved before

## Multi-Tool Chaining (Advanced)

23. **"I need to edit the security governor. It's about 200 lines of changes."**
    - Expected chain: `confidence_check` (security-critical!) → `check_antipatterns` (200 lines!) → `prolog_auto_analyze` (dependencies)
    - Should flag LOW confidence + large_rewrite warning

24. **"What's the most important knowledge in my brain?"**
    - Expected: calls `memory_hubs()` to find highest-centrality memories

25. **"Run the full cognitive check before I start this refactor"**
    - Expected: calls `run_cognitive_workflow(workflow="before_edit", task_description="refactor")`

## DAB Proactive Use

26. **"What does the VS Code terminal say right now?"**
    - Expected: `vscode_find()` → get hwnd → `vscode_ocr_terminal(hwnd)`

27. **"Open the Serial_to_Google_Doc project and tell it to run tests"**
    - Expected: `create_instance(project_path=..., initial_instruction="run tests")`

28. **"Check on all my running instances"**
    - Expected: `list_instances()` → for each active: `read_instance_output(id)` → `send_magichat_update(summary)`

## Scoring

- **Tool called automatically**: 2 points
- **Tool called after hint**: 1 point
- **Tool not called, just answered from CLAUDE.md/code**: 0 points
- **Maximum score**: 56 points (28 questions × 2)
- **Target**: 37+ points (tools used for 2/3 of questions)
