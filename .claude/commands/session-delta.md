# Session Delta -- Where We Left Off

Load a compact session context instead of re-exploring the codebase. Saves 10-20KB tokens per session start by replacing Glob/Read exploration chains with a pre-computed delta.

## Steps

1. **Recent commits**: Run `git log --oneline -15` to see what changed recently
2. **File-level diff**: Run `git diff --stat HEAD~5` to identify which files were modified
3. **Uncommitted state**: Run `git status` to show any work in progress
4. **Memory scan**: Call `recall_memories(query="recent work session context")` to pull relevant episodic memories
5. **Active tasks**: Check for any open TODOs or in-progress items from prior sessions
6. **Produce summary**: Write a 200-word max "where we left off" briefing covering:
   - What was accomplished in the last 1-3 sessions
   - What files are currently modified or staged
   - Any unresolved issues or next steps from memory
   - Active branches and their purpose

## Key Rules
- Do NOT re-read files that haven't changed since last session
- Do NOT run Glob exploration if git log/status covers the picture
- Keep the summary under 200 words -- this is a boot loader, not a report
- If `recall_memories` returns stale results (>7 days), note that and rely on git history instead
