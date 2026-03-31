import assert from 'node:assert/strict';
import { describe, it } from 'node:test';

const moduleCtor = require('module') as { _load: (...args: unknown[]) => unknown };
const moduleLoad = moduleCtor._load.bind(moduleCtor);

function loadWithMockVscode() {
    moduleCtor._load = function patchedLoad(request: unknown, parent: unknown, isMain: unknown) {
        if (request === 'vscode') {
            return {
                window: {
                    onDidCloseTerminal: () => ({ dispose() {} }),
                    createTerminal: () => ({
                        sendText: () => {},
                        show: () => {},
                        exitStatus: undefined,
                    }),
                },
                ThemeIcon: class { constructor(public id: string) {} },
                ThemeColor: class { constructor(public id: string) {} },
            };
        }
        return moduleLoad(request, parent, isMain);
    };

    // Clear cached modules
    for (const key of Object.keys(require.cache)) {
        if (key.includes('agent-terminals') || key.includes('team-model')) {
            delete require.cache[key];
        }
    }

    return require('../src/agent-terminals') as typeof import('../src/agent-terminals');
}

describe('agent-terminals', () => {
    describe('banners', () => {
        it('WIZARD_BANNER contains wizard name', () => {
            const mod = loadWithMockVscode();
            assert.match(mod.WIZARD_BANNER, /WIZARD ERASMUS/);
            assert.match(mod.WIZARD_BANNER, /Lead Director/);
        });

        it('FENRUS_BANNER contains fenrus name', () => {
            const mod = loadWithMockVscode();
            assert.match(mod.FENRUS_BANNER, /F E N R U S/);
            assert.match(mod.FENRUS_BANNER, /Co-Director/);
        });

        it('workerBanner shows agent name and task', () => {
            const mod = loadWithMockVscode();
            const banner = mod.workerBanner('TestAgent', 'Fix the build');
            assert.match(banner, /TestAgent/);
            assert.match(banner, /Fix the build/);
        });

        it('workerBanner truncates long names', () => {
            const mod = loadWithMockVscode();
            const longName = 'A'.repeat(60);
            const banner = mod.workerBanner(longName, 'task');
            assert.match(banner, /\.\.\./, 'Should truncate with ellipsis');
            assert.ok(!banner.includes(longName), 'Full name should not appear');
        });
    });

    describe('buildLaunchWithPrompt', () => {
        it('returns bare CLI when no instruction', () => {
            const mod = loadWithMockVscode();
            assert.equal(mod.buildLaunchWithPrompt('claude'), 'claude');
        });

        it('wraps claude CLI with -p flag', () => {
            const mod = loadWithMockVscode();
            const cmd = mod.buildLaunchWithPrompt('claude', 'Fix the bug');
            assert.equal(cmd, 'claude -p "Fix the bug"');
        });

        it('wraps codex CLI as positional arg', () => {
            const mod = loadWithMockVscode();
            const cmd = mod.buildLaunchWithPrompt('codex', 'Review this');
            assert.equal(cmd, 'codex "Review this"');
        });

        it('escapes double quotes in instruction', () => {
            const mod = loadWithMockVscode();
            const cmd = mod.buildLaunchWithPrompt('claude', 'Fix "the" bug');
            assert.match(cmd, /Fix \\"the\\" bug/);
        });

        it('escapes backticks in instruction', () => {
            const mod = loadWithMockVscode();
            const cmd = mod.buildLaunchWithPrompt('claude', 'Use `grep`');
            assert.match(cmd, /Use \\`grep\\`/);
        });

        it('escapes dollar signs in instruction', () => {
            const mod = loadWithMockVscode();
            const cmd = mod.buildLaunchWithPrompt('claude', 'Check $HOME');
            assert.match(cmd, /Check \\\$HOME/);
        });

        it('collapses multi-line instruction to single line', () => {
            const mod = loadWithMockVscode();
            const cmd = mod.buildLaunchWithPrompt('claude', 'Line one\nLine two\nLine three');
            assert.ok(!cmd.includes('\n'), 'Should not contain newlines');
            assert.match(cmd, /Line one Line two Line three/);
        });

        it('truncates very long instructions', () => {
            const mod = loadWithMockVscode();
            const longInstruction = 'x'.repeat(4000);
            const cmd = mod.buildLaunchWithPrompt('claude', longInstruction);
            assert.ok(cmd.length < 4000, 'Command should be shorter than raw instruction');
            assert.match(cmd, /\.\.\."/);
        });
    });

    describe('AgentTerminalManager.resolveAgentId', () => {
        it('returns fenrus for fenrus agents', () => {
            const mod = loadWithMockVscode();
            const manager = new mod.AgentTerminalManager();
            const id = manager.resolveAgentId(
                { instance_id: 'inst-1', project_name: 'Fenrus', role: 'reviewer' },
                'Fenrus'
            );
            assert.equal(id, 'fenrus');
            manager.dispose();
        });

        it('returns wizard-erasmus for overseer agents', () => {
            const mod = loadWithMockVscode();
            const manager = new mod.AgentTerminalManager();
            const id = manager.resolveAgentId(
                { instance_id: 'inst-2', project_name: 'Wizard', role: 'overseer' },
                'Fenrus'
            );
            assert.equal(id, 'wizard-erasmus');
            manager.dispose();
        });

        it('returns agent id for regular workers', () => {
            const mod = loadWithMockVscode();
            const manager = new mod.AgentTerminalManager();
            const id = manager.resolveAgentId(
                { instance_id: 'worker-42', project_name: 'MyWorker', role: 'worker' },
                'Fenrus'
            );
            assert.equal(id, 'worker-42');
            manager.dispose();
        });
    });

    describe('buildLaunchWithPrompt edge cases', () => {
        it('handles empty instruction (just whitespace)', () => {
            const mod = loadWithMockVscode();
            // Empty string after trim should return bare CLI
            assert.equal(mod.buildLaunchWithPrompt('claude', ''), 'claude');
        });

        it('handles instruction with only special characters', () => {
            const mod = loadWithMockVscode();
            const cmd = mod.buildLaunchWithPrompt('claude', '""``$$');
            assert.match(cmd, /claude -p/);
            assert.ok(!cmd.includes('""'), 'Unescaped double quotes should not appear');
        });
    });
});

// Restore original module loader
moduleCtor._load = moduleLoad;
