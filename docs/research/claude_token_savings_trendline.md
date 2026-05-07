# Claude token-savings trendline

_Auto-appended by `ai_wrappers/shortcuts/run_weekly_analyzer.ps1` (Windows scheduled task, every Monday 08:00 Europe/Kiev). Each row is one weekly snapshot of the local transcript archive aggregate; compare across rows to see whether `WIZARD_CLAUDE_ROUTE_V2` and the Phase G gates are actually saving tokens._

| Date (local) | Stats doc | Total observed | Total input | Total output | Top 3 families |
|---|---|---:|---:|---:|---|
| 2026-04-25 04:48 | [claude_repetitive_tasks_stats_2026_04_25.md](claude_repetitive_tasks_stats_2026_04_25.md) | 36,511,684 | 3,287,422 | 33,224,262 | unclassified, team_app_orchestration, implement_write |
| 2026-04-25 05:23 | [claude_repetitive_tasks_stats_2026_04_25.md](claude_repetitive_tasks_stats_2026_04_25.md) | 36,871,829 | 3,297,773 | 33,574,056 | unclassified, team_app_orchestration, implement_write |
| **2026-04-25 05:24** | **— activation marker —** | **(baseline above)** | | | **Phase G gates flipped ON: WIZARD_TOKEN_G_{ERROR_TRIAGE,COMMIT_SCRIPT,SUMMARIZE_DIFF_SKILL,TEST_TRIAGE_SKILL,VERIFIED_COMMIT_SKILL} + WIZARD_TEAM_APP_FENRUS_BYPASS = 1 (persistent User env). Pre-existing WIZARD_CLAUDE_ROUTE_V2 stayed at 1.** |
| 2026-04-27 13:14 | [claude_repetitive_tasks_stats_2026_04_27.md](claude_repetitive_tasks_stats_2026_04_27.md) | 35,253,661 | 2,583,377 | 32,670,284 | unclassified, team_app_orchestration, implement_write |
| 2026-05-04 08:01 | [claude_repetitive_tasks_stats_2026_05_04.md](claude_repetitive_tasks_stats_2026_05_04.md) | 41,480,818 | 2,325,071 | 39,155,747 | unclassified, team_app_orchestration, continuation |
