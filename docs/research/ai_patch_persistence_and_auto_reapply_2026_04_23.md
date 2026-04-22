# AI Patch Persistence And Auto-Reapply Policy — 2026-04-23

## Goal

Make any future Codex, Claude, or Gemini runtime patch reproducible,
version-aware, diffable, and easy to reapply after upstream updates.

The main rule is simple:

- never rely on opaque one-off binary or bundle edits
- every patch must be recreated from a stored recipe

## Required Patch Pack Contents

Every runtime patch must have a repo-owned patch pack containing:

- `README.md`
- `manifest.json`
- `artifact_hashes.json`
- deterministic apply script
- deterministic verify script
- human-readable patch notes

`manifest.json` must include:

- tool name
- upstream artifact path pattern
- upstream version
- upstream file size
- upstream SHA-256
- patched SHA-256
- patch intent
- patch anchors or target regions

## Diff Recording Policy

### Native binaries

Record:

- upstream and patched SHA-256
- strings diff or anchor diff around changed regions
- human-readable patch notes
- deterministic apply script
- deterministic verify script

If a raw byte diff is saved, treat it as supporting evidence, not the primary
replay mechanism.

### Bundled JS runtimes

Record:

- upstream and patched hashes
- textual or snippet-level pre/post diffs
- anchor-based rewrite script
- verify script

Prefer source-like textual diffs over opaque binary blobs whenever practical.

### Wrapper-only changes

Use normal git diffs and do not create a special patch pack unless the wrapper
also manages versioned external runtime artifacts.

## Auto-Reapply Workflow

### Common flow

1. Detect upstream version change
2. Hash the new upstream artifact
3. Match it against known manifests or compatible patch selectors
4. Rebuild a patched copy from the clean upstream artifact
5. Run verification script
6. Run smoke tests
7. Repoint launcher only after verification succeeds

### Codex

- watch the VS Code extension versioned binary path
- regenerate patched copies into versioned directories
- keep launcher target swap separate from patch generation

### Claude

- watch both standalone and extension-bundled Claude versions
- prefer wrapper-only continuity where possible
- if native fallback patches exist, rebuild them per version before activation

### Gemini

- watch npm package version for `@google/gemini-cli`
- prefer wrapper and config continuity first
- for bundle patches, use anchor-based rewrite scripts and version-aware checks

## Activation And Rollback

- launchers should point at stable wrapper or shim paths, not directly at
  ephemeral patched artifacts
- launcher retargeting must happen only after:
  - hash verification
  - patch verification
  - smoke verification
- keep rollback simple:
  - restore prior launcher target
  - preserve previous patched artifact until the new one is proven

## Minimum Verification Requirements

Every patch pack must verify:

- upstream hash matches expected input or compatible selector
- patched output hash matches expected result
- patched behavior is detectable by a deterministic probe
- launcher can still invoke the patched runtime successfully

## Assumptions

- future runtime patching is expected to continue across upstream updates
- reproducibility matters more than manual speed
- no patch should depend on memory of what was hex-edited by hand
