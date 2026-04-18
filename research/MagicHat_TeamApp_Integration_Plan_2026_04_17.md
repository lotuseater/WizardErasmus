# MagicHat ↔ Team App Integration Plan — 2026-04-17

## Problem

User needs MagicHat (Android) to control the Wizard_Erasmus Team App
end-to-end. Two surveys confirmed the architecture:

```
Android (Kotlin/Compose)
   │  HTTP + SSE (port 18765 default)
   ▼
MagicHat host/ (Node 20+)
   │  file IPC (cmd.json / resp.jsonl / events.jsonl / active_instances.json)
   ▼
Team App (Wizard_Erasmus C++)
```

Both ends of the file-IPC contract are implemented. What's missing is
**launch coordination, config, health verification, and a Windows dev path.**

## Current State (verified)

### Working
- Team App writes beacon to `%TEMP%/wizard_team_app/active_instances.json`
  (`src/team_app/automation_controller.cpp:204,575-615`).
- Team App reads commands from `{prefix}_cmd.json`, writes responses to
  `{prefix}_resp.jsonl`, events to `{prefix}_events.jsonl`
  (`automation_controller.cpp:681-707, 1030, 194-202`).
- All v1 contract commands supported: `submit_initial_prompt`,
  `submit_follow_up`, `answer_trust_prompt`, `close_instance`, `inspect`,
  `restore_session`, etc. (`automation_controller.cpp:743-1015`).
- MagicHat host discovers instances via beacon
  (`host/src/state/beaconStore.js`), forwards REST commands via
  `teamapp/ipcClient.js`.
- MagicHat Android app has full pairing / prompt / follow-up / SSE
  streaming UI (`mobile/android/app/src/main/.../ui/`).

### Gaps
1. **No Windows launcher** — all `scripts/mobile-validation/*.sh` are POSIX.
   Windows devs can't build the Android app from a helper script.
2. **No unified desktop launcher** — starting MagicHat host + Team App
   together requires two terminals and manual `MAGICHAT_TEAM_APP_CMD`.
3. **`GET /healthz` lies** — returns 200 even if Team App beacon is
   empty or stale (`host/src/app.js:221`).
4. **No smoke test proving Android → host → Team App round-trip** with a
   mock team-app writing to the beacon file.
5. **No pairing UX flow** — host generates a 6-digit code but no obvious
   place surfaces it on the desktop or explains how to get it.
6. **Beacon is written lazily** — Team App writes beacon only after
   the automation controller boots; if the user launches the app and
   starts MagicHat host before the beacon is live, the host returns
   empty lists.
7. **JDK version mismatch risk** — MagicHat Gradle targets JDK 17; this
   machine has JDK 25. Build may or may not work without `JAVA_HOME`
   override.
8. **Documentation split** — MagicHat README and Team App README each
   assume the other is self-evident. A single end-to-end quickstart is
   missing.

## Plan (prioritized)

**Phase 1 — unblock local end-to-end** (this session):

| # | Task | Effort | Files touched | Acceptance |
|---|------|--------|---------------|------------|
| 1 | Windows batch launcher that starts MagicHat host pointed at the Team App binary | 0.5h | new `scripts/launch_magichat_host.bat` in Wizard_Erasmus | running the `.bat` starts host, prints port + pairing code |
| 2 | Cross-platform Android build script for Windows | 0.5h | new `scripts/mobile-validation/android_build.ps1` in MagicHat | `pwsh android_build.ps1` builds debug APK |
| 3 | Extend `GET /healthz` to verify beacon freshness | 0.5h | `host/src/app.js` | returns `team_app_reachable: true/false` with reason |
| 4 | End-to-end smoke test: fake beacon + fake IPC responses, real host, Android unit-test-style HTTP client | 1h | new `host/src/__tests__/teamapp_integration.test.js` | green in CI |
| 5 | Expose pairing code via new admin endpoint / CLI readout | 0.5h | `host/src/app.js` (endpoint) + `scripts/print_pairing_code.js` | `node print_pairing_code.js` prints current code |
| 6 | Unified quickstart doc | 0.3h | new `docs/magichat_team_app_quickstart.md` (Wizard_Erasmus) | reads end-to-end |

**Phase 2 — Android emulator smoke** (this session):

| # | Task | Effort | Notes |
|---|------|--------|-------|
| 7 | Boot `Medium_Phone_API_36.1` AVD via `emulator -avd ...` | 0.2h | User's existing AVD |
| 8 | Install debug APK and verify it launches + binds pairing screen | 0.3h | `adb install` |
| 9 | Point app at host on `10.0.2.2:18765`; confirm `/healthz` loads in Android WebView-style diagnostic | 0.2h | Manual click-through |
| 10 | If live: list instances, send a prompt, observe SSE event | 0.5h | Requires Team App running |

Phase 2 tasks are verification-only and are gated on SDK/tooling being
fully available. If the emulator won't boot, Phase 1's smoke test
supplies the end-to-end coverage.

**Phase 3 — deferred / future**:

| # | Item | Why deferred |
|---|------|--------------|
| - | Noise Protocol for PSK auth (`src/server/auth.cpp:11`) | Phase 3 in existing roadmap; current dev uses PSK literal match |
| - | QR pairing code generation | Also Phase 3 roadmap |
| - | Certificate pinning for relay | Needs real cert from relay deployment |
| - | Relay end-to-end test | Relay is separate service; not blocking LAN |
| - | WebSocket (full duplex) | Current REST+SSE already covers primary flow |

## Test strategy

- **host unit tests** — add integration test that spawns a fake beacon
  writer + fake IPC responder, hits host REST, asserts correct
  behavior. Runs via existing `vitest` (no new framework).
- **Team App automation controller tests** — already exist
  (`tests/unit/team_app_automation_controller_test.cpp`). No changes
  needed — the contract they validate is the one host speaks.
- **Android unit tests** — unchanged; `MagicHatRepositoryRemoteClientSmokeTest`
  already covers the client side.
- **Android emulator** — manual Phase 2 verification. Script the AVD
  boot but don't wire into CI (cost prohibitive).

## Risk & rollback

All Phase 1 changes are additive (new files, one endpoint extension).
Rollback = delete new files + revert the single `host/src/app.js` edit.
No schema or protocol changes. No changes to the Team App.

## Definition of done

1. `launch_magichat_host.bat` starts host and prints pairing code. **DONE** —
   verified live: prints `Pairing code: 216361 (expires at ...)`.
2. `android_build.ps1` produces `app-debug.apk` on Windows. **BLOCKED** — script
   correctly detects missing JDK 17 and refuses to proceed. Gradle 8.7 rejects
   JDK 25 (this machine's only JDK). Install Temurin 17 to unblock.
3. `/healthz` reports beacon state. **DONE** — returns
   `team_app_reachable`, `team_app_fresh`, `instances_total`, `instances_fresh`,
   per-instance `age_ms`, and `team_app_reason` on failure.
4. `teamapp_integration.test.js` passes under `vitest`. **DONE** — 3/3 tests
   green, full host suite `27 passed` (one pre-existing unrelated `remote-relay`
   module-resolution failure, confirmed via `git stash`).
5. Quickstart doc walks a new user from zero to Android → Team App prompt
   submission. **DONE** — `docs/magichat_team_app_quickstart.md`.
6. (Stretch) Android emulator installs APK and reaches pairing screen.
   **BLOCKED** — depends on #2. AVD `Medium_Phone_API_36.1` boots; launcher +
   `/healthz` were verified instead as the live end-to-end proof.

## Phase 2 follow-up (when JDK 17 is installed)

```cmd
winget install EclipseAdoptium.Temurin.17.JDK
pwsh C:\Users\Oleh\Documents\GitHub\MagicHat\scripts\mobile-validation\android_build.ps1
emulator -avd Medium_Phone_API_36.1 &
adb install -r C:\Users\Oleh\Documents\GitHub\MagicHat\mobile\android\app\build\outputs\apk\debug\app-debug.apk
```

Point the app at `http://10.0.2.2:18765` and enter the pairing code from the
launcher.
