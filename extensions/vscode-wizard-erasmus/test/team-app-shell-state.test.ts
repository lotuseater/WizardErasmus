import assert from 'node:assert/strict';
import { describe, it } from 'node:test';

import { disconnectedShellState, shellStateFromInspect } from '../src/team-app-shell-state';

describe('team-app shell state', () => {
    it('maps inspect payloads into Team App shell state', () => {
        const state = shellStateFromInspect(
            {
                repoRoot: '/repo',
                runtimeMode: 'standalone',
                runtimePath: '/repo/build-host/wizard_team_app',
                automationPrefix: '_test',
            },
            {
                snapshot: {
                    session_title: 'Session A',
                    phase: 'running',
                    team_mode: 'full',
                    prompt: 'Ship the feature',
                    selected_agent: 'worker-1',
                    selected_terminal_id: 'worker-1',
                    active_provider_by_agent: { erasmus: 'codex', 'worker-1': 'claude' },
                    session_backend_by_agent: { erasmus: 'pty', 'worker-1': 'stream_json' },
                    agent_status_by_agent: { erasmus: 'running', 'worker-1': 'reviewing' },
                    agent_status_reason_by_agent: { 'worker-1': 'waiting on review' },
                    agent_approval_state_by_agent: { 'worker-1': 'approved' },
                    agent_protocol_state_by_agent: { 'worker-1': 'response_in_progress' },
                    agent_waiting_for_server_by_agent: { 'worker-1': true },
                    agent_server_wait_ms_by_agent: { 'worker-1': 4200 },
                    tree_children_by_agent: { erasmus: ['worker-1'], 'worker-1': [] },
                    recent_restore_sessions: [
                        {
                            state_path: '/tmp/restore.json',
                            session_title: 'Restored Run',
                            phase: 'complete',
                            saved_at: 42,
                        },
                    ],
                },
                summary_text: '## Summary',
                terminals_by_agent: {
                    'worker-1': 'terminal output',
                },
                chat: [
                    { sender: 'Erasmus', text: 'Planning now.', plan_related: true },
                    { sender: 'Worker 1', text: 'Review is in progress.' },
                ],
            },
        );

        assert.equal(state.connected, true);
        assert.equal(state.sessionTitle, 'Session A');
        assert.equal(state.phase, 'running');
        assert.equal(state.selectedAgentId, 'worker-1');
        assert.equal(state.selectedTerminalAgentId, 'worker-1');
        assert.equal(state.terminalBody, 'terminal output');
        assert.match(state.terminalMeta, /claude/);
        assert.equal(state.chat.length, 2);
        assert.equal(state.agents.length, 1);
        assert.equal(state.agents[0].children[0].id, 'worker-1');
        assert.equal(state.recentRestoreSessions[0].statePath, '/tmp/restore.json');
    });

    it('builds a disconnected shell state with the runtime hint', () => {
        const state = disconnectedShellState('/repo', 'console', '/repo/build-host/wizard_team_app_console', 'Launch it');

        assert.equal(state.connected, false);
        assert.equal(state.repoRoot, '/repo');
        assert.equal(state.runtimeMode, 'console');
        assert.equal(state.runtimePath, '/repo/build-host/wizard_team_app_console');
        assert.match(state.statusLine, /Launch it/);
    });
});
