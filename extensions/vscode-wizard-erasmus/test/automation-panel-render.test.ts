import assert from 'node:assert/strict';
import { describe, it } from 'node:test';

import { renderAutomationPanel } from '../src/automation-panel-render';

describe('automation-panel-render', () => {
    it('renders stable toolbar labels and hotkeys', () => {
        const html = renderAutomationPanel({
            generatedAt: '2026-03-29 12:00',
            teamCount: 1,
            workerCount: 2,
            fenrusAvailable: true,
            recoveryEnabled: true,
            lastMessage: 'Seeded demo team "automation-demo".',
            teams: [{
                id: 'team-1',
                name: 'automation-demo',
                task: 'Seeded UI smoke flow',
                status: 'active',
                memberCount: 4,
                workerCount: 2,
                fenrusAttached: true,
            }],
        });

        assert.match(html, /\[1\] Seed Demo Team/);
        assert.match(html, /\[2\] Refresh/);
        assert.match(html, /\[3\] Run Health Check/);
        assert.match(html, /\[4\] Export Snapshot/);
        assert.match(html, /Hotkeys:/);
        assert.match(html, /automation-demo/);
        assert.match(html, /Bootstrap Team/);
    });
});
