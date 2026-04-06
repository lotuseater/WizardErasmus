# Gemini launcher freeze diagnosis

Primary causes found in `gemini_headless.py`:

1. The wrapper sent the full prompt on stdin while also passing `-p -`.
   - Gemini CLI documents `--prompt/-p` as the prompt text itself, with stdin treated as optional extra context.
   - In practice this made the real CLI behave very differently from the fake test stub.

2. The wrapper forced `--approval-mode plan` for the main Gemini launcher.
   - Plan mode is read-only and can wait for approval before implementation.
   - That is a poor fit for the app's execution agents and can look like a freeze.

3. The wrapper used a hardcoded debug file path:
   - `C:\Users\Oleh\AppData\Local\Temp\gemini_debug.txt`
   - On other machines this can crash the wrapper immediately.

4. The wrapper only honored `WIZARD_TEAM_APP_GEMINI_CLI`, while other parts of the app use `WIZARD_TEAM_APP_GEMINI_COMMAND`.

## Patch applied

Updated `gemini_headless.py` to:

- send the prompt through stdin without abusing `-p -`
- default to `auto_edit` instead of `plan`
- allow override through `WIZARD_TEAM_APP_GEMINI_APPROVAL_MODE`
- honor both `WIZARD_TEAM_APP_GEMINI_CLI` and `WIZARD_TEAM_APP_GEMINI_COMMAND`
- make debug logging optional and safe via `WIZARD_TEAM_APP_GEMINI_DEBUG_LOG`
- fall back from JSON mode to text mode for older Gemini CLI builds
- return a more explicit timeout/auth hint instead of silently appearing stuck

## Secondary UI hitch worth fixing later

`probeNetworkAvailability()` is called synchronously on the UI thread during startup and on a timer. That can still cause short hitches even after the Gemini wrapper bug is fixed.
