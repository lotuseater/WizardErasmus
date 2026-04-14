# Automation v1 implementation deltas (Subworker 2)

## Schema delta status
- No contract schema delta is required from Subworker 2 runtime implementation.
- `automation_contract_v1.json` was not edited.

## Runtime notes (non-schema)
- `launch_instance` supports `restore_path` and startup handoff flags (`startup_task`, `startup_follow_up`, `startup_follow_up_agent`) either at top level or under `args` object. It also accepts those as CLI-style entries in an `args` array.
- `automation_prefix` in `launch_instance` is acknowledged in the runtime response and is **planned for implementation** (see `worker_2_improvement_proposals.md`).
- Targeted cross-instance operations (`close_instance`, `submit_initial_prompt`, `submit_follow_up`, `restore_session`) resolve targets via active beacon data and include local-instance fallback registration to keep behavior stable when a local beacon entry has not appeared yet.

## Startup/runtime handoff entrypoint
- Added startup argument handling in `main.cpp` for:
  - `--startup-task`
  - `--startup-follow-up`
  - `--startup-follow-up-agent`
- `AppWindow` now processes these startup requests after initialization and after async restore completion.
