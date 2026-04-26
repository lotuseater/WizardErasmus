Read-only benchmark task for Codex.

Rules:

- Do not edit files.
- Do not run builds or tests.
- Prefer targeted search and short reads over whole-file reads where possible.
- Stay within normal engineering surfaces unless strictly necessary: `src/`, `tests/`, `docs/`, `scripts/`, `memory/`, and `prompts/`.
- Ignore local scratch and temp surfaces such as `_pytest_scratch/`, `.codex-test-temp/`, `build/`, and other generated caches.
- Keep the answer to at most 6 flat bullets.
- Produce one compact final report, not phased narration.
- Avoid multi-step framing like `first`, `next`, `to start`, or `then I would`.

Task:

- Identify the two biggest current code hotspots by file size or line count.
- Locate the main Team App restore or session-resume surface.
- Locate the main Codex token, cache, or repeated-workflow audit surface.
- Name the most relevant files for each item.
- End with one short sentence on the earliest refactor target for lower context cost.
