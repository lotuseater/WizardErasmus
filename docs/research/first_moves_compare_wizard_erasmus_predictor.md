# first_moves predictor output — Wizard_Erasmus

Date: 2026-04-28
Prompt: "study the Wizard_Erasmus team_app + console_shell architecture — how does the team workflow controller, agent process, and console shell work together? What invariants and threading models matter?"
Method: `mcp__wizard__first_moves_predict(project_root="...Wizard_Erasmus", use_embedding=true)`

## Bundle returned

| # | Kind | Path | Confidence | Reason |
|---|---|---|---|---|
| 1 | read | `CLAUDE.md` | 0.99 | project baseline + local repo history weight 1.00 |
| 2 | read | `AGENTS.md` | 0.99 | project baseline + local repo history weight 1.00 |
| 3 | read | `README.md` | 0.64 | project baseline + local repo history weight 0.86 |
| 4 | read | `CMakeLists.txt` | 0.64 | project baseline + local repo history weight 0.86 |
| 5 | read | `src/team_app/app_window.cpp` | 0.59 | read in 25% of past sessions + local repo history 0.57 |

5 reads, intent=explore, confidence=0.99, no notes.

## Coverage analysis

The prompt explicitly names three subsystems:
- **team_app**
- **console_shell**
- **agent_process** (via "team workflow controller, agent process, and console shell")

The bundle hit one of three: `app_window.cpp` (which IS in team_app/). Missing:
- Anything from `console_shell/` (the prompt names it)
- `agent_process.cpp` / `.h` (the prompt names it)
- `team_workflow_controller.cpp` / `.h` (the prompt names it)
- Any tests that exercise the threading model

The four baseline reads (CLAUDE.md, AGENTS.md, README.md, CMakeLists.txt) are correct opening picks, but the prompt is specifically asking about THREE named subsystems and the predictor surfaced ONLY the entry point of one of them.

This is the same gap I documented in `first_moves_predictor_vs_direct_2026_04_28.md` — the predictor is rich on orientation, thin on implementation, and doesn't follow named-subsystem mentions in the prompt.

The session that produced this output was BEFORE my just-shipped subsystem-routing + lexical-grep layers landed. The next predictor invocation should do better. Verification follow-up: see `first_moves_compare_wizard_erasmus_direct.md`.
