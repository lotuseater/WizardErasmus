import assert from 'node:assert/strict';
import { describe, it } from 'node:test';

import {
    countAgentProgress,
    flattenAgentTree,
    isActiveAgentStatus,
    isBlockedAgentStatus,
    isCompletedAgentStatus,
} from '../src/team-app-shell-metrics';

describe('team-app shell metrics', () => {
    it('flattens nested agents in traversal order', () => {
        const agents = [
            {
                id: 'erasmus',
                title: 'Erasmus',
                status: 'running',
                statusReason: '',
                needsAttention: false,
                provider: 'codex',
                backend: 'pty',
                approvalState: '',
                protocolState: '',
                waitingForServer: false,
                serverWaitMs: 0,
                children: [
                    {
                        id: 'worker-1',
                        title: 'worker 1',
                        status: 'blocked',
                        statusReason: '',
                        needsAttention: true,
                        provider: 'codex',
                        backend: 'pty',
                        approvalState: '',
                        protocolState: '',
                        waitingForServer: false,
                        serverWaitMs: 0,
                        children: [],
                    },
                ],
            },
            {
                id: 'worker-2',
                title: 'worker 2',
                status: 'completed',
                statusReason: '',
                needsAttention: false,
                provider: 'codex',
                backend: 'pty',
                approvalState: '',
                protocolState: '',
                waitingForServer: false,
                serverWaitMs: 0,
                children: [],
            },
        ];

        assert.deepEqual(flattenAgentTree(agents as never).map((agent) => agent.id), [
            'erasmus',
            'worker-1',
            'worker-2',
        ]);
    });

    it('counts active, blocked, completed, waiting, and attention lanes consistently', () => {
        const agents = [
            {
                id: 'erasmus',
                title: 'Erasmus',
                status: 'assigned',
                statusReason: '',
                needsAttention: false,
                provider: 'codex',
                backend: 'pty',
                approvalState: '',
                protocolState: '',
                waitingForServer: false,
                serverWaitMs: 0,
                children: [],
            },
            {
                id: 'worker-1',
                title: 'worker 1',
                status: 'blocked',
                statusReason: '',
                needsAttention: true,
                provider: 'codex',
                backend: 'pty',
                approvalState: '',
                protocolState: '',
                waitingForServer: false,
                serverWaitMs: 0,
                children: [],
            },
            {
                id: 'worker-2',
                title: 'worker 2',
                status: 'reviewing',
                statusReason: '',
                needsAttention: false,
                provider: 'codex',
                backend: 'pty',
                approvalState: '',
                protocolState: '',
                waitingForServer: true,
                serverWaitMs: 2500,
                children: [],
            },
            {
                id: 'worker-3',
                title: 'worker 3',
                status: 'completed',
                statusReason: '',
                needsAttention: false,
                provider: 'codex',
                backend: 'pty',
                approvalState: '',
                protocolState: '',
                waitingForServer: false,
                serverWaitMs: 0,
                children: [],
            },
        ];

        assert.deepEqual(countAgentProgress(agents as never), {
            total: 4,
            attention: 1,
            active: 2,
            blocked: 1,
            completed: 1,
            waiting: 1,
        });
    });

    it('keeps status classification aligned across helper predicates', () => {
        assert.equal(isActiveAgentStatus('assigned'), true);
        assert.equal(isActiveAgentStatus('reviewing'), true);
        assert.equal(isBlockedAgentStatus('blocked'), true);
        assert.equal(isBlockedAgentStatus('paused'), true);
        assert.equal(isCompletedAgentStatus('completed'), true);
        assert.equal(isCompletedAgentStatus('finished'), true);
    });
});
