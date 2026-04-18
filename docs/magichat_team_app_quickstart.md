# MagicHat ↔ Team App Quickstart

End-to-end walkthrough for running Wizard_Erasmus Team App on Windows and
controlling it from the MagicHat Android app.

## Prerequisites

- **Repos side by side**:
  ```
  C:\Users\You\Documents\GitHub\Wizard_Erasmus\
  C:\Users\You\Documents\GitHub\MagicHat\
  ```
- **Node.js 20+** on PATH (verified with `node --version`).
- **JDK 17** for the Android build (Temurin 17 recommended). JDK 25 on this
  machine is fine for the host; the Android build script will locate JDK 17
  itself via `Find-Jdk17`.
- **Android SDK** for APK build + optional emulator run.
- **Built Team App binary**:
  ```
  cd Wizard_Erasmus
  cmake --preset default
  cmake --build build --target wizard_team_app
  ```
  Produces `Wizard_Erasmus\build\wizard_team_app.exe`.

## 1. Start the MagicHat host (points at Team App)

From the Wizard_Erasmus repo root:

```cmd
scripts\launch_magichat_host.bat
```

Expected output:

```
[launcher] MAGICHAT_PORT          = 18765
[launcher] MAGICHAT_TEAM_APP_CMD  = ...\build\wizard_team_app.exe
[launcher] Starting MagicHat host (Ctrl+C to stop)...
MagicHat host listening on http://0.0.0.0:18765
Pairing code: 123456 (expires at 2026-04-17T...)
```

The pairing code is visible on startup and rotates every 5 min. To print the
current code without restarting the host:

```cmd
node C:\Users\You\Documents\GitHub\MagicHat\scripts\print_pairing_code.js
```

## 2. Start the Team App

```cmd
cd Wizard_Erasmus\build
wizard_team_app.exe
```

The app writes a beacon to
`%TEMP%\wizard_team_app\active_instances.json`. The MagicHat host polls this
file to discover live instances.

## 3. Verify the host can see the Team App

```cmd
curl http://127.0.0.1:18765/healthz
```

Successful output (truncated):

```json
{
  "status": "ok",
  "team_app_reachable": true,
  "team_app_fresh": true,
  "instances_total": 1,
  "instances_fresh": 1,
  "instances": [
    { "id": "team_app_...", "pid": 12345, "heartbeat_ts": ..., "age_ms": 821 }
  ]
}
```

If `team_app_reachable: false`, check:
- `team_app_reason: "no_beacon_entries"` — Team App hasn't launched yet or the
  beacon wasn't written. Launch the app; the beacon appears a second or two
  after the automation controller boots.
- `team_app_reason: "beacon_stale_over_30s"` — Team App crashed or is hung.
  Restart it.

## 4. Build the Android APK

On Windows, from the MagicHat repo root:

```powershell
pwsh scripts\mobile-validation\android_build.ps1
```

Builds `mobile\android\app\build\outputs\apk\debug\app-debug.apk`.

## 5. Install and pair on a device or emulator

### Physical device (same Wi-Fi)

```cmd
adb install -r C:\path\to\app-debug.apk
```

Open the app, enter your PC's LAN IP + port 18765, then enter the pairing code
from step 1.

### Emulator (`Medium_Phone_API_36.1` assumed)

```cmd
emulator -avd Medium_Phone_API_36.1
adb install -r C:\path\to\app-debug.apk
```

Host URL on emulator: `http://10.0.2.2:18765` (the magic address that maps to
the dev machine's localhost).

## 6. Exercise the flow

Once paired, the app should:
1. List Team App instances in the home view.
2. Let you submit a prompt — Team App's console shows the command; events
   stream back via SSE.
3. Let you answer trust prompts from the phone.

## Troubleshooting

| Symptom | Likely cause | Fix |
|---|---|---|
| `npm install` fails in launcher | MagicHat host deps missing | `cd MagicHat\host && npm install` manually |
| `/healthz` returns `no_beacon_entries` | Team App not writing beacon | Ensure the exe was launched and check `%TEMP%\wizard_team_app\active_instances.json` |
| Android app pairing 401 | Stale pairing code | `node MagicHat\scripts\print_pairing_code.js` for fresh code |
| APK build says JDK 17 missing | JDK not in a standard path | Install Temurin 17 or `$env:JAVA_HOME = "C:\path\to\jdk17"` before script run |
| Emulator can't reach host | Wrong host | Use `10.0.2.2`, not `localhost` |

## Architecture summary

```
Android (Kotlin/Compose)
   │  HTTP + SSE, port 18765 by default
   ▼
MagicHat host/ (Node 20+)
   │  file IPC (cmd.json / resp.jsonl / events.jsonl / active_instances.json)
   ▼
Wizard_Erasmus Team App (C++ Qt/Win32)
```

Contract versions and schemas live at
`Wizard_Erasmus\src\team_app\docs\automation_contract_v1.json`.

## Tests

- Host end-to-end: `cd MagicHat\host && npm test`. The
  `teamapp-integration.test.js` suite proves beacon + file-IPC contract works
  against a fake Team App responder.
- Team App automation contract: `tests\unit\team_app_automation_controller_test.cpp`.
