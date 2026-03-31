import assert from 'node:assert/strict';
import { describe, it } from 'node:test';

const moduleCtor = require('module') as { _load: (...args: unknown[]) => unknown };
const moduleLoad = moduleCtor._load.bind(moduleCtor);

// html-utils.ts does require('vscode') inside resolveStyleUris, so we need a mock
moduleCtor._load = function patchedLoad(request: unknown, parent: unknown, isMain: unknown) {
    if (request === 'vscode') {
        return {
            Uri: {
                joinPath: (...args: unknown[]) => ({
                    toString: () => args.join('/'),
                }),
            },
        };
    }
    return moduleLoad(request, parent, isMain);
};

// Clear caches so the patched loader is used
for (const key of Object.keys(require.cache)) {
    if (key.includes('automation-panel-render') || key.includes('html-utils')) {
        delete require.cache[key];
    }
}

const { renderAutomationPanel } = require('../src/automation-panel-render') as typeof import('../src/automation-panel-render');
type AutomationPanelState = import('../src/automation-panel-render').AutomationPanelState;

// Restore after import
moduleCtor._load = moduleLoad;

function makeState(overrides: Partial<AutomationPanelState> = {}): AutomationPanelState {
    return {
        generatedAt: '2026-03-29 12:00',
        teamCount: 0,
        workerCount: 0,
        fenrusAvailable: false,
        recoveryEnabled: false,
        overlayEnabled: false,
        hintsVisible: false,
        extensionVersion: '3.0.0',
        lastMessage: 'Ready.',
        teams: [],
        ...overrides,
    };
}

describe('automation-panel-render', () => {
    describe('escapeHtml in team cards', () => {
        it('escapes XSS in team name and task', () => {
            const html = renderAutomationPanel(makeState({
                teams: [{
                    id: '<script>alert(1)</script>',
                    name: 'Team <b>XSS</b>',
                    task: 'Fix "injection" & \'more\'',
                    status: 'active',
                    memberCount: 1,
                    workerCount: 1,
                    fenrusAttached: false,
                }],
            }));
            // No raw HTML tags from team data
            assert.ok(!html.includes('<b>XSS</b>'));
            assert.match(html, /Team &lt;b&gt;XSS&lt;\/b&gt;/);
            assert.match(html, /&amp;/); // & is escaped
            assert.match(html, /&#39;/); // ' is escaped
            assert.match(html, /&lt;script&gt;/); // < in id is escaped
        });
    });

    describe('empty state', () => {
        it('shows empty state message when no teams', () => {
            const html = renderAutomationPanel(makeState());
            assert.match(html, /data-testid="automation-empty-state"/);
            assert.match(html, /No teams yet/);
        });
    });

    describe('stats rendering', () => {
        it('renders correct stat values', () => {
            const html = renderAutomationPanel(makeState({
                teamCount: 3,
                workerCount: 7,
                fenrusAvailable: true,
                recoveryEnabled: true,
            }));
            assert.match(html, /<strong>3<\/strong>Active Teams/);
            assert.match(html, /<strong>7<\/strong>Tracked Workers/);
            assert.match(html, /<strong>Yes<\/strong>Fenrus CLI/);
            assert.match(html, /<strong>On<\/strong>Recovery/);
        });

        it('renders No/Off for disabled features', () => {
            const html = renderAutomationPanel(makeState());
            assert.match(html, /<strong>No<\/strong>Fenrus CLI/);
            assert.match(html, /<strong>Off<\/strong>Recovery/);
        });
    });

    describe('hints-hidden body class', () => {
        it('uses hints-hidden class when hints are off', () => {
            const html = renderAutomationPanel(makeState({ hintsVisible: false }));
            assert.match(html, /<body class="hints-hidden">/);
        });
    });

    describe('last action message', () => {
        it('renders custom last message', () => {
            const html = renderAutomationPanel(makeState({ lastMessage: 'Custom action done.' }));
            assert.match(html, /Custom action done\./);
        });

        it('uses default message when lastMessage is empty', () => {
            const html = renderAutomationPanel(makeState({ lastMessage: '' }));
            assert.match(html, /Ready\. Use the docked automation view/);
        });
    });

    describe('external CSS support', () => {
        it('renders link tags when styleUris provided', () => {
            const html = renderAutomationPanel(makeState(), {
                sharedCss: 'https://example.com/shared.css',
                panelCss: 'https://example.com/panel.css',
            });
            assert.match(html, /href="https:\/\/example\.com\/shared\.css"/);
            assert.match(html, /href="https:\/\/example\.com\/panel\.css"/);
            // Should not have inline <style> block
            assert.ok(!html.includes('--wz-bg:'));
        });
    });

    describe('multiple team cards', () => {
        it('renders team cards with correct slot indices', () => {
            const html = renderAutomationPanel(makeState({
                teams: [
                    { id: 't1', name: 'Alpha', task: 'task-a', status: 'active', memberCount: 2, workerCount: 1, fenrusAttached: false },
                    { id: 't2', name: 'Beta', task: 'task-b', status: 'forming', memberCount: 1, workerCount: 1, fenrusAttached: true },
                ],
            }));
            assert.match(html, /data-team-slot="0"/);
            assert.match(html, /data-team-slot="1"/);
            assert.match(html, /Alpha/);
            assert.match(html, /Beta/);
        });
    });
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
