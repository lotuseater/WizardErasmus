import assert from 'node:assert/strict';
import { describe, it } from 'node:test';

const moduleCtor = require('module') as { _load: (...args: unknown[]) => unknown };
const moduleLoad = moduleCtor._load.bind(moduleCtor);

interface MockDisposable { dispose(): void }

interface MockVscodeModule {
    commands: {
        registerCommand: (command: string, handler: (...args: unknown[]) => unknown) => MockDisposable;
    };
    window: {
        createTreeView: (viewId: string, options: Record<string, unknown>) => MockDisposable;
        showErrorMessage: (message: string) => Promise<void>;
        showInformationMessage: (message: string) => Promise<void>;
    };
    workspace: {
        onDidChangeConfiguration: (listener: (event: { affectsConfiguration: (section: string) => boolean }) => void) => MockDisposable;
        workspaceFolders: unknown[];
    };
}

async function flushAsync(rounds = 3): Promise<void> {
    for (let index = 0; index < rounds; index += 1) {
        await new Promise<void>((resolve) => setImmediate(resolve));
    }
}

function loadExtensionWithMocks() {
    const commandHandlers = new Map<string, (...args: unknown[]) => unknown>();
    const configurationListeners: Array<(event: { affectsConfiguration: (section: string) => boolean }) => void> = [];
    const infoMessages: string[] = [];
    const errorMessages: string[] = [];
    const treeViews: Array<{ viewId: string; options: Record<string, unknown> }> = [];

    class FakeWizardService {
        static instances: FakeWizardService[] = [];

        clearRuntimeCachesCalls = 0;
        terminalManager = {
            createWizardTerminal() { return { show() {}, sendText() {} }; },
            createFenrusTerminal() { return { show() {}, sendText() {} }; },
            createWorkerTerminal() { return { show() {}, sendText() {} }; },
            focusTerminal() { return false; },
            hasTerminal() { return false; },
            resolveAgentId() { return 'mock'; },
            dispose() {},
        };

        constructor(private readonly context: { extension: { packageJSON: { version?: string } } }) {
            FakeWizardService.instances.push(this);
        }

        clearRuntimeCaches(): void {
            this.clearRuntimeCachesCalls += 1;
        }

        getRuntimeConfig() {
            return {
                projectRoot: 'C:/wizard',
                mcpDir: 'C:/wizard/src/mcp',
                pythonPath: 'python',
                refreshIntervalMs: 15000,
                fenrus: { enabled: true, projectName: 'Fenrus', launchCommand: 'codex', role: 'reviewer', maxRounds: 2, maxBulletsPerTurn: 3, autoProvisionOnTeamCreate: true },
                team: { autoLaunchWorkersOnCreate: true, workerLaunchCommand: 'claude', notifyFenrusOnBootstrap: true },
                recovery: { enabled: true, mode: 'autonomous', staleMinutes: 8, noProgressRefreshes: 4, notificationTimeoutMs: 90000, autoReplaceAfterFailedRestart: true },
                automation: { overlayEnabled: false, hintsVisible: false, statusBarEnabled: false },
                claude: { enabled: false, logsPath: '' },
            };
        }
    }

    class FakeTeamTreeProvider {
        static instances: FakeTeamTreeProvider[] = [];

        refreshCalls = 0;
        resetRefreshLoopCalls = 0;

        constructor(private readonly service: FakeWizardService) {
            FakeTeamTreeProvider.instances.push(this);
        }

        dispose(): void {}

        resetRefreshLoop(): void {
            this.resetRefreshLoopCalls += 1;
        }

        async refresh(): Promise<void> {
            this.refreshCalls += 1;
        }

        getTeams() { return []; }
    }

    const noopDisposable: MockDisposable = { dispose() {} };
    const mockVscode: MockVscodeModule = {
        commands: {
            registerCommand: (command: string, handler: (...args: unknown[]) => unknown) => {
                commandHandlers.set(command, handler);
                return noopDisposable;
            },
        },
        window: {
            createTreeView: (viewId: string, options: Record<string, unknown>) => {
                treeViews.push({ viewId, options });
                return noopDisposable;
            },
            showErrorMessage: async (message: string) => {
                errorMessages.push(message);
            },
            showInformationMessage: async (message: string) => {
                infoMessages.push(message);
            },
        },
        workspace: {
            onDidChangeConfiguration: (listener) => {
                configurationListeners.push(listener);
                return noopDisposable;
            },
            workspaceFolders: [],
        },
    };

    moduleCtor._load = function patchedLoad(request: unknown, parent: unknown, isMain: unknown) {
        if (request === 'vscode') {
            return mockVscode;
        }
        if (request === './wizard-service') {
            return { WizardService: FakeWizardService };
        }
        if (request === './team-tree-view') {
            return {
                TeamTreeProvider: FakeTeamTreeProvider,
                promptCreateTeam: async () => undefined,
            };
        }
        if (request === './claude-conversation-insights') {
            return { buildClaudeInsightsMarkdown: () => '' };
        }
        return moduleLoad(request, parent, isMain);
    };

    // Clear cached modules so our monkey-patched _load takes effect
    for (const key of Object.keys(require.cache)) {
        if (key.includes('extension.js') || key.includes('wizard-service.js') || key.includes('team-tree-view.js') || key.includes('claude-conversation')) {
            delete require.cache[key];
        }
    }
    const extension = require('../src/extension') as typeof import('../src/extension');

    return {
        extension,
        commandHandlers,
        configurationListeners,
        infoMessages,
        errorMessages,
        treeViews,
        get service() {
            assert.equal(FakeWizardService.instances.length, 1, 'Expected one WizardService instance.');
            return FakeWizardService.instances[0];
        },
        get treeProvider() {
            assert.equal(FakeTeamTreeProvider.instances.length, 1, 'Expected one TeamTreeProvider instance.');
            return FakeTeamTreeProvider.instances[0];
        },
    };
}

describe('extension integration', () => {
    it('registers tree view and core commands on activation', async () => {
        const harness = loadExtensionWithMocks();
        const context = {
            extensionPath: 'C:/wizard/extensions/vscode-wizard-erasmus',
            extension: { packageJSON: { version: '3.1.0' } },
            subscriptions: [] as unknown[],
        };

        harness.extension.activate(context as never);

        // Tree view created
        assert.equal(harness.treeViews.length, 1);
        assert.equal(harness.treeViews[0].viewId, 'wizard-erasmus.teams');

        // Core commands registered
        assert.ok(harness.commandHandlers.has('wizard-erasmus.createTeam'));
        assert.ok(harness.commandHandlers.has('wizard-erasmus.refreshTeams'));
        assert.ok(harness.commandHandlers.has('wizard-erasmus.focusAgent'));
        assert.ok(harness.commandHandlers.has('wizard-erasmus.sendReminder'));
        assert.ok(harness.commandHandlers.has('wizard-erasmus.restartWorker'));

        // No errors
        assert.deepEqual(harness.errorMessages, []);
    });

    it('refreshes tree when wizard settings change', async () => {
        const harness = loadExtensionWithMocks();
        const context = {
            extensionPath: 'C:/wizard/extensions/vscode-wizard-erasmus',
            extension: { packageJSON: { version: '3.1.0' } },
            subscriptions: [] as unknown[],
        };

        harness.extension.activate(context as never);
        assert.equal(harness.configurationListeners.length, 1);

        harness.configurationListeners[0]({
            affectsConfiguration: (section: string) => section === 'wizard-erasmus',
        });
        await flushAsync();

        assert.equal(harness.service.clearRuntimeCachesCalls, 1);
        assert.equal(harness.treeProvider.resetRefreshLoopCalls, 1);
    });
});
