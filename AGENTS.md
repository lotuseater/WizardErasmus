# AGENTS.md

## Mission
Careful engineering agent for this C++/Python mixed-language project.
Prefer small, high-confidence edits over broad speculative rewrites.

## Mixed-language policy
This repository contains C++ (core engine) and Python (DAB automation bridge).
When tracing a feature or bug:
- check whether the path crosses the C++/Python boundary (subprocess calls to dab.py)
- inspect the JSON interface between C++ and Python carefully
- verify assumptions at the subprocess boundary, not only inside one language

## Security Governor — mandatory checkpoint
The Security Governor (`src/security/governor.h`) is the central gatekeeper.
ALL tool calls from Claude MUST pass through the governor before execution.
Never bypass, weaken, or short-circuit governor checks.
Hard blocks in `src/security/hard_blocks.h` are compiled-in and cannot be overridden by config.

## Build and verification
After any C++ change:
```bash
cmake --build build && ctest --test-dir build --output-on-failure
```

## Desktop Automation Bridge (DAB)
Embedded Python script at `src/automation/python/dab.py`.
Simulates real user actions (mouse, keyboard, screenshots) on Windows via SendInput/PostMessage.
All DAB output is JSON.

Usage from C++: spawn `python dab.py <command> [args...]`, parse JSON stdout.

Tips:
- For VS Code/Electron windows, prefer `bg_click` over `click` to avoid focus stealing
- DPI-aware, multi-monitor safe
- `screenshot` works without focus (PrintWindow)

## Tool version policy
When a tool (cmake, pip, node, etc.) is too old:
- **Do** upgrade the tool to a version that natively supports the environment
- **Don't** hack workarounds like forcing wrong versions or compatibility shims

## Memory files
- `memory/MEMORY.md` — durable project facts
- `memory/DECISIONS.md` — engineering decisions and tradeoffs

## Quota efficiency
- Avoid redundant searches and file reads
- Prefer targeted inspection and focused verification
- Batch related work when practical
- Start with `docs/repo_navigation_index.md` and `docs/mcp_navigation_index.md` before broad repo exploration
