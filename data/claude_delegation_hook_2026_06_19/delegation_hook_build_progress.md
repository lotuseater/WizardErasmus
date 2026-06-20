# delegation_hook.py — Build Progress

## Status: COMPLETE

### What we know (from reading ground truth)

- `04_chosen_variants.md` §1: vB ("checklist") injection text is verbatim fixed. K=20000. HEADER defined in §2.
- `prompt_economy_hook.py`: read stdin entirely (drain), read state JSON (fail-open), emit HEADER + bullets, exit 0 always.
- Key difference for delegation_hook: must have a CODE-SIDE SIZE GATE — inject vB ONLY when prompt is non-trivial.

### Gate heuristic to implement

Primary: `len(prompt.strip()) >= min_prompt_chars` (default 280)
Secondary signals (strengthen the gate):
- presence of enumeration/bullets (lines starting with `-`, `*`, numbers)
- multiple "and"-separated clauses or multiple newlines (>= 2 non-empty lines)
- multiple file/path mentions (slashes or dots in multiple tokens)

Policy: inject ONLY if primary gate passes. Optionally secondary signals can lower the bar slightly.
Decision: keep it SIMPLE for v1 — primary gate is sufficient, secondary signals are logged but don't override.
Rationale: benchmark showed regression was on very short prompts (~1.2k chars); 280-char gate is the clean cut.

### Files to write

1. `delegation_hook.py` — the candidate hook
2. `delegation_hook.README.md` — wiring snippet + caveat
3. (this file — already written)

### Remaining steps

1. Write delegation_hook.py ← NEXT
2. Write delegation_hook.README.md
3. Run py_compile check
4. Run two smoke tests (short trivial / long multi-part)
5. Report results

### Gotchas

- State file DEFAULT path = output dir (NOT ~/.claude) — this is a candidate, not live
- K must be formatted into the injection text from the state file, not hardcoded
- vB text verbatim from §1 of 04_chosen_variants.md (with {k} substituted)
- HEADER from §2 of 04_chosen_variants.md (delegation-economy header, not prompt-economy header)
