# Shared Build Coordination

Use this when more than one local agent or terminal may be building the repo.

## Build activity check

Treat the build as active if either of these keeps changing across a short interval:

- `build/.ninja_log`
- `build/build.ninja`

Also treat the build as active if `cmake`, `ninja`, or `cl` processes are still running for this repo.

## When to reuse outputs

You may reuse an existing test binary only after the build is quiet and the artifact timestamps are fresh enough for the code you need to verify.

For Team App work, check at least:

- `build/wizard_tests.exe`
- the relevant object file if you know it
- `build/.ninja_log`

If `wizard_tests.exe` is older than the source change under investigation and `.ninja_log` is still moving, do not trust the binary yet.

## Safe behavior while another build is active

- Do not start another overlapping build.
- Do not kill other build processes unless you are certain they belong to your own aborted run.
- Prefer docs, clean test decomposition, or other non-overlapping source planning work meanwhile.
- Once the build settles, rerun the smallest relevant target before broader verification.

## Team App verification order

For current Team App refactor slices:

1. `cmake --build build --target wizard_tests --parallel 1`
2. focused unit lane for the touched subsystem
3. `ctest --test-dir build --output-on-failure`

This keeps stale binaries from masking restore or controller regressions.
