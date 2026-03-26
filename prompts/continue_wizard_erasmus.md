# Prompt: Continue Wizard Erasmus Development

Please reread the conversation history and continue working on **Wizard Erasmus** — a secure AI-powered desktop automation assistant for coding tasks.

## Repos you need to know about

1. **Wizard Erasmus** (main): `C:\Users\Oleh\Documents\GitHub\Wizard_Erasmus`
   - C++23 engine with CMake/vcpkg, Win32 dark-themed GUI, Claude CLI integration
   - Security Governor with compiled hard blocks (mail, social, purchases, passwords)
   - 46 tests, all passing. Build: `scripts\build.ps1` or PowerShell DevShell + `cmake --build build`

2. **MagicHat** (companion messenger): `C:\Users\Oleh\Documents\GitHub\MagicHat`
   - C++ core (protocol, libsodium crypto, SQLite message store)
   - Android app (Kotlin + Jetpack Compose), build succeeds

3. **Desktop Automation Bridge (DAB)**: `C:\Users\Oleh\Documents\GitHub\desktop-automation-bridge\dab.py`
   - Python Win32 UI automation (SendInput, PostMessage, screenshots)
   - Embedded copy at `Wizard_Erasmus/src/automation/python/dab.py`
   - Use DAB to interact with VS Code, Android Studio, any Windows app
   - Usage: `python dab.py <command> [args]` — all output is JSON

## Current state

- GUI works: dark theme, chat with Claude via CLI subprocess (`claude -p --output-format json --model sonnet`)
- Enter key sends messages, casting animation shows during thinking, responses display
- No API key needed — uses existing Claude Code subscription
- Visual identity: Quest for Glory's Wizard Erasmus and rat Fenrus (purple/cyan/yellow palette)
- MagicHat Android: BUILD SUCCESSFUL, ready for device testing

## What to work on next

1. **Polish the desktop GUI**: Better tab labels (show full "Chat"/"Tools"/"Audit"), improve word wrap for long responses, add markdown rendering, add conversation history persistence
2. **Tools tab**: Show real-time tool execution log (which tools Claude calls, verdicts from Security Governor)
3. **Audit tab**: Display the audit log entries with color-coded verdicts
4. **Desktop automation through GUI**: Test the full workflow — user asks wizard to take a screenshot, wizard does it via DAB, shows the result
5. **Improve the wizard ASCII art**: Make it look more like QFG Erasmus (see screenshots/reference/)
6. **MCP Server mode**: Expose Wizard Erasmus tools as an MCP server so Claude Code can use them
7. **Add system tray icon**: Minimize to tray, auto-start capability

## Build instructions

```powershell
# In PowerShell:
Import-Module "C:\Program Files\Microsoft Visual Studio\18\Community\Common7\Tools\Microsoft.VisualStudio.DevShell.dll"
Enter-VsDevShell -VsInstallPath "C:\Program Files\Microsoft Visual Studio\18\Community" -Arch amd64 -SkipAutomaticLocation
cmake --build build
ctest --test-dir build --output-on-failure
```

## Key files

- `src/gui/gui_main.cpp` — Win32 GUI (chat, wizard animation, input handling)
- `src/core/engine.cpp` — Main orchestration + Claude CLI subprocess
- `src/ai/claude_client.cpp` — Claude CLI and API integration
- `src/security/governor.cpp` — Security Governor (central gatekeeper)
- `src/security/hard_blocks.cpp` — Compiled deny rules
- `config/default.yaml` — Configuration
- `CLAUDE.md`, `AGENTS.md` — Project instructions

## Important rules

- **NEVER send keystrokes to your own VS Code window** — it will interrupt your own execution
- Use DAB for all UI automation (don't tell the user to do it manually)
- Security Governor must check ALL tool calls — never bypass it
- All 46 tests must keep passing after changes
