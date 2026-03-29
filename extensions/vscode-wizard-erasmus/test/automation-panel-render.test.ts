import assert from 'node:assert/strict';
import { describe, it } from 'node:test';

import { renderAutomationPanel } from '../src/automation-panel-render';

describe('automation-panel-render', () => {
    it('renders stable toolbar labels, overlay hooks, and the version badge', () => {
        const html = renderAutomationPanel({
            generatedAt: '2026-03-29 12:00',
            teamCount: 1,
            workerCount: 2,
            fenrusAvailable: true,
            recoveryEnabled: true,
            overlayEnabled: true,
            hintsVisible: false,
            extensionVersion: '3.0.0',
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
        assert.match(html, /\[5\] Toggle Hints/);
        assert.match(html, /Hotkeys map to the same actions/);
        assert.match(html, /automation-demo/);
        assert.match(html, /Bootstrap Team/);
        assert.match(html, /data-testid="seed-demo-team"/);
        assert.match(html, /data-testid="automation-overlay"/);
        assert.match(html, /v3\.0\.0 \| overlay on \| hints off/);
        assert.match(html, /data-hotspot-label="Seed Demo Team"/);
    });

    it('renders hint mode as visible and keeps stable action blocks', () => {
        const html = renderAutomationPanel({
            generatedAt: '2026-03-29 12:00',
            teamCount: 0,
            workerCount: 0,
            fenrusAvailable: false,
            recoveryEnabled: false,
            overlayEnabled: true,
            hintsVisible: true,
            extensionVersion: '3.0.0',
            lastMessage: 'Ready.',
            teams: [],
        });

        assert.match(html, /<body class="hints-visible">/);
        assert.match(html, /data-testid="automation-empty-state"/);
        assert.match(html, /data-testid="create-real-team"/);
        assert.match(html, /data-hotspot-label="Create Real Team"/);
        assert.match(html, /postAction\(\{ action: 'toggleHints', visible: !hintsVisible \}\)/);
    });
});
