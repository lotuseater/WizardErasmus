# Build Copy Policy

Date: 2026-04-03

## Authority

`src/team_app/docs` is the authoritative Team App documentation set.
`build/src/team_app/docs` is non-canonical unless a future code or runtime check proves that the app actively consumes that path.

Direct check in this pass:

- A targeted `rg` search across `*.cpp`, `*.h`, `*.py`, `CMakeLists.txt`, and `*.cmake` found no direct reference to `build/src/team_app/docs`.
- No rebuild was run, so the table below records the current build-copy state exactly as found on disk.
- No canonical mirrors were found in the current build tree: every build file with a same-relative-path source counterpart differed by SHA-256 hash from the source file.

## Action Rules

- `regenerate from source docs`: use when a build-copy file has a canonical source counterpart under `src/team_app/docs` and the build tree actually needs a refreshed mirror.
- `ignore`: use when a build-only file is non-canonical but this pass did not prove it is safe to delete.
- `prune`: use for scoped handoff leftovers or other build-only artifacts that should not be maintained in the build tree.

Do not edit files under `build/src/team_app/docs` directly. Update the canonical source doc under `src/team_app/docs` first, then regenerate the build copy only if a real build or packaging flow still requires it.

## Verified Build-Copy Dispositions

| Build-copy file | Classification | Canonical source or related source | Final disposition | Verified basis |
| --- | --- | --- | --- | --- |
| `plans/02-execution-boundary-plan.md` | `stale duplicate` | [plans/02-execution-boundary-plan.md](plans/02-execution-boundary-plan.md) | `regenerate from source docs` | Same relative path exists under `src/team_app/docs`, and the build/source files differ by SHA-256 hash. |
| `plans/02-mixed-language-boundary-plan.md` | `stale duplicate` | [plans/02-mixed-language-boundary-plan.md](plans/02-mixed-language-boundary-plan.md) | `regenerate from source docs` | Same relative path exists under `src/team_app/docs`, and the build/source files differ by SHA-256 hash. |
| `plans/02-mixed-language-boundary-plan.rt-agent-handoff.md` | `build-only artifact` | Related merged plan: [plans/02-mixed-language-boundary-plan.md](plans/02-mixed-language-boundary-plan.md) | `prune` | No same-path source peer exists under `src/team_app/docs`, and the build file is explicitly an `RT-AGENT` handoff artifact. |
| `research/02-execution-boundary-audit.md` | `stale duplicate` | [research/02-execution-boundary-audit.md](research/02-execution-boundary-audit.md) | `regenerate from source docs` | Same relative path exists under `src/team_app/docs`, and the build/source files differ by SHA-256 hash. |
| `research/02-mixed-language-boundary-audit.md` | `stale duplicate` | [research/02-mixed-language-boundary-audit.md](research/02-mixed-language-boundary-audit.md) | `regenerate from source docs` | Same relative path exists under `src/team_app/docs`, and the build/source files differ by SHA-256 hash. |
| `research/02-mixed-language-boundary-audit.rt-agent-handoff.md` | `build-only artifact` | Related merged audit: [research/02-mixed-language-boundary-audit.md](research/02-mixed-language-boundary-audit.md) | `prune` | No same-path source peer exists under `src/team_app/docs`, and the build file is explicitly an `RT-AGENT` handoff artifact. |
| `research/ui_system_and_maintainability_debt.md` | `build-only artifact` | Related canonical findings: [research/02-mixed-language-and-maintainability-findings.md](research/02-mixed-language-and-maintainability-findings.md) | `ignore` | No same-path source peer exists under `src/team_app/docs`. The build note is scoped and non-canonical, but this pass did not prove that every detail is already absorbed into the canonical source docs. |

## Current Verdict

Treat `src/team_app/docs` as the only review and edit target.
Treat `build/src/team_app/docs` as a non-canonical byproduct:

- regenerate same-path stale duplicates from source when a build flow needs them
- prune scoped handoff leftovers
- ignore non-canonical build-only notes unless and until a source-side doc pass explicitly absorbs or retires them
