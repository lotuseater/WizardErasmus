# Memory Refresh — Restate Critical Context

Re-read all relevant memories and restate critical constraints to combat context rot.

This addresses **Anti-Patterns #3 (Re-Research), #6 (Middle-of-Context Reliance), and #8 (Context Rot Blindness)**.

## Steps

1. **Read the memory index**: Read `MEMORY.md` from the current project's memory directory

2. **Load all memory files**: For each entry in the index, read the full memory file and classify:
   - **CRITICAL** (must restate now): feedback memories, known bugs, active project constraints
   - **RELEVANT** (good to have): project context, tool philosophy, user preferences
   - **STALE** (check freshness): anything older than 1 month per the decay schedule

3. **Check memory freshness** against the decay rules:
   - Today: full relevance (1.0)
   - This week: high (0.9)
   - This month: medium (0.7)
   - Older than 1 month: verify against current code (0.4)
   - Older than 3 months: likely stale (0.2)

4. **Cross-project check**: If the current task relates to patterns from other projects, load those memories too:
   - Build issues -> Serial_to_Google_Doc, MagicHat
   - DPI/display -> desktop-automation-bridge
   - Security -> OpenClaw
   - Automation -> DAB known issues

5. **Restate critical constraints** in a concise block:
   ```
   ACTIVE CONSTRAINTS:
   - [constraint 1 from memory]
   - [constraint 2 from memory]
   - [known bugs relevant to current work]

   USER PREFERENCES:
   - [preference 1]
   - [preference 2]

   STALE MEMORIES (verify before using):
   - [memory X] — last confirmed [date]
   ```

6. **Verify stale memories**: For any memory flagged as stale, check if the referenced files/functions still exist

7. **Update or remove** any memories found to be incorrect or outdated

8. **Re-read the original user request** from the current conversation to prevent goal drift
