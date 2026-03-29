# Wizard Erasmus Stage P1: Belief State and Dependency Tracking

Date: 2026-03-29

## Goal

Implement the first follow-up stage from `research/multi_agent_teamwork_plugin_research.md`:

- belief cards for active workers
- explicit dependency tracking
- waiting-on state visible in the plugin
- reassignments and status/completion updates that can reference dependencies explicitly

## What Was Implemented

### Backend storage

Added persistent coordination state in `src/mcp/wizard_db.py`:

- `team_members` now stores:
  - `waiting_on_type`
  - `waiting_on_target`
  - `dependency_note`
- new `team_beliefs` table:
  - one belief card per worker per team
  - summary, current focus, believed state, blocker, next step, confidence, source, updated time
- new `team_dependencies` table:
  - explicit dependency edges
  - source worker, target worker if applicable, dependency type, label, blocking flag, status, source, updated time

Added DB helpers:

- `set_team_belief`
- `list_team_beliefs`
- `replace_team_dependencies`
- `set_team_dependency`
- `list_team_dependencies`
- `prune_team_coordination`

Belief and dependency data are now included in:

- `get_team`
- `get_team_tree`
- `get_team_for_instance`
- `build_resume_packet`

### MCP coordination tools

Added or extended coordination behavior in `src/mcp/wizard_mcp_server.py`:

- `sync_team_coordination`
  - derives belief cards from current worker state
  - derives dependency edges from member waiting state
  - preserves manual dependency overrides instead of duplicating them
- `update_team_belief`
  - manual belief-card override
- `set_team_dependency`
  - explicit dependency declaration
- `team_status`
  - now returns beliefs and dependencies
- `update_team_member_status`
  - now accepts dependency metadata and explicit belief-related fields
  - review/done updates always record an explicit dependency note, even if the note is just that no unresolved dependencies were declared
- `reassign_team_member`
  - now accepts dependency metadata so a handoff can declare what the worker is waiting on

Recovery flows now preserve waiting/dependency metadata across restart and replacement.

### VS Code plugin

Extended the extension under `extensions/vscode-wizard-erasmus/`:

- `wizard-service.ts`
  - syncs coordination state before snapshot reads
  - exposes `updateBeliefCard`
  - exposes `setWorkerDependency`
  - passes dependency metadata through `reassignWorker`
- `team-model.ts`
  - models belief cards and dependency edges
  - adds critical-path summarization
- `team-tree-view.ts`
  - shows belief cards as member child nodes
  - shows dependency edges as member child nodes
  - includes waiting-on state in member descriptions
  - shows a critical-path summary in team tooltips when dependency chains exist
- `extension.ts`
  - new commands:
    - `Update Belief Card`
    - `Set Dependency`
  - reassignment flow can now capture dependency type, target, and note
- `package.json`
  - registered the new commands in the tree context menu

## Resulting Behavior

After a refresh, every active worker can now have:

- a belief card summarizing what the overseer believes about that worker
- a waiting-on marker on the member record
- one or more dependency edges in the team graph

In the tree view:

- member rows can show `waiting on ...`
- expanding a member can show:
  - a belief-card node
  - dependency nodes
- team tooltips can show a derived critical path when dependencies form a chain

In MCP/backend workflows:

- reassignments can carry dependency context
- review/done transitions can carry dependency notes
- resume packets now include belief/dependency context

## Verification

Ran:

- `npm run compile`
- `npm test`
- `python -m pytest src\\mcp\\test_wizard_db.py src\\mcp\\test_mcp_server.py -q`

Results:

- extension compile passed
- 19 extension tests passed
- 49 focused Python tests passed

## Known Limits

This is intentionally P1, not the full research roadmap.

Still limited:

- automatic belief cards are heuristic, not model-generated
- the dependency model currently centers on one primary waiting state per worker plus optional manual edges
- there is no selective-notification routing yet
- there is no typed hierarchical memory yet
- there is no GUI rollback/checkpoint layer yet

## Recommended Next Stage

The next stage should be the `P2` work from the research memo:

- hierarchical memory layers
- context conflict repair
- selective communication policies
- communication budgets

That stage now has a solid base because belief state and explicit dependencies are no longer implicit or hidden in free-text progress strings.
