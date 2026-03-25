# Wizard Erasmus

Secure AI-powered desktop automation assistant for coding tasks.

## Build

```bash
cmake --preset default   # or: cmake -B build -S .
cmake --build build
```

## Test

```bash
ctest --test-dir build --output-on-failure
```

## Architecture

- **C++23** core with vcpkg dependencies
- Security Governor validates ALL tool calls before execution
- Claude API integration with tool use (function calling)
- Desktop automation via Python DAB subprocess
- MagicHat Protocol (MHP) for secure remote communication

## Key Principles

- Security-first: hard blocks are compiled in, cannot be overridden
- Every action goes through the Security Governor
- Audit log records all actions (allowed and denied)
- No access to mail, social messages, passwords, or purchase flows
