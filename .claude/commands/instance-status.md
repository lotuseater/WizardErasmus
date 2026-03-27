# Instance Status — All Running Claude Code Instances

Quick summary of all Claude Code instances managed by Wizard Erasmus.

## Steps

1. **List all instances**: Use `list_instances` to get all tracked instances
   - Show: ID, project path, status (running/stopped/error), creation time

2. **For each running instance**:
   - Use `read_instance_output` to get the last output (tail ~50 lines)
   - Determine current activity:
     - Idle (waiting for input)
     - Working (actively generating output)
     - Error (last output contains error/traceback)
     - Completed (task finished, waiting for next instruction)
   - Extract the last meaningful action or status message

3. **System resource check**:
   - Use `tasklist` to find all `claude` processes
   - Report memory usage per instance if available

4. **Present summary table**:

   ```
   ID | Project          | Status  | Last Activity        | Age
   ---|------------------|---------|----------------------|--------
   1  | Serial_to_GDoc   | Working | Migrating parser.cpp | 12m
   2  | MagicHat         | Idle    | Build complete       | 1h 5m
   3  | openclaw         | Error   | npm install failed   | 23m
   ```

5. **Actionable recommendations**:
   - Instances idle > 30 min: suggest stopping or sending new work
   - Instances in error: show the error and suggest fix
   - Instances working > 1 hour: suggest checking progress

6. **MagicHat update** (optional): If the user has MagicHat connected, send a concise status summary via `send_magichat_update`
