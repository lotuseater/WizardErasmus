---
name: large-file-slicing
description: Use when splitting, slicing, extracting, or refactoring large Python or C++ files, especially files over roughly 1500 lines or changes that move many functions/methods across files. Run the repo slicing planner first in reasonable cases, then use header/helper promotion and small verified extraction batches.
---

# Large File Slicing

Use the planner before choosing seams for large Python or C++ refactors:

```powershell
python tools/slicing_planner.py src/team_app/app_window.cpp --markdown-out docs/_generated_app_window_slicing.md
python tools/slicing_planner.py src/mcp/wizard_mcp_server.py --markdown-out docs/_generated_wizard_mcp_slicing.md
```

Workflow:

1. Run `tools/slicing_planner.py` on the large source file.
2. Read the ranked candidates and avoid blindly extracting hot-path or giant-component groups.
3. For C++ files with many anonymous-namespace helpers, prefer one atomic helper-promotion change:
   move pure helpers to `<base>_internal.h` as `inline`, include that header from slices, and delete duplicate per-TU helper copies in the same change.
4. Extract one cohesive family or a small batch of obvious families.
5. Add the new file to the build system.
6. Run the smallest relevant build/test lane before continuing.

Use `docs/team_app_mechanical_slicing.md` for the C++ header-promotion recipe and `docs/team_app_mechanical_slicing_planner.md` for the scoring strategy.
