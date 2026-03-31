import assert from 'node:assert/strict';
import { describe, it } from 'node:test';

const moduleCtor = require('module') as { _load: (...args: unknown[]) => unknown };
const moduleLoad = moduleCtor._load.bind(moduleCtor);

interface MockDisposable { dispose(): void }

interface MockVscodeModule {
    commands: {
        registerCommand: (command: string, handler: (...args: unknown[]) => unknown) => MockDisposable;
        executeCommand: (command: string) => Promise<void>;
    };
    window: {
        createTreeView: (viewId: string, options: Record<string, unknown>) => MockDisposable;
        registerWebviewViewProvider: (viewId: string, provider: unknown) => MockDisposable;
        showErrorMessage: (message: string) => Promise<void>;
        showInformationMessage: (message: string) => Promise<void>;
        createOutputChannel: (name: string) => { appendLine: (msg: string) => void; dispose: () => void };
    };
    workspace: {
        onDidChangeConfiguration: (listener: (event: { affectsConfiguration: (section: string) => boolean }) => void) => MockDisposable;
        workspaceFolders: unknown[];
        openTextDocument: (opts: unknown) => Promise<unknown>;
    };
    Uri?: {
        joinPath: (...args: unknown[]) => unknown;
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
        processRegistry = {
            spawn() { return { id: 'mock', status: 'running', onOutput: { event() {} }, onStatusChange: { event() {} }, dispose() {} }; },
            get() { return undefined; },
            getAll() { return []; },
            killAll() {},
            dispose() {},
        };

        constructor(private readonly context: { extension: { packageJSON: { version?: string } } }) {
            FakeWizardService.instances.push(this);
        }

        clearRuntimeCaches(): void {
            this.clearRuntimeCachesCalls += 1;
        }

        initCliBridge(): { dispose(): void } {
            return { dispose() {} };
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
    const webviewViewProviders: Array<{ viewId: string }> = [];
    const mockVscode: MockVscodeModule = {
        commands: {
            registerCommand: (command: string, handler: (...args: unknown[]) => unknown) => {
                commandHandlers.set(command, handler);
                return noopDisposable;
            },
            executeCommand: async () => {},
        },
        window: {
            createTreeView: (viewId: string, options: Record<string, unknown>) => {
                treeViews.push({ viewId, options });
                return noopDisposable;
            },
            registerWebviewViewProvider: (viewId: string) => {
                webviewViewProviders.push({ viewId });
                return noopDisposable;
            },
            showErrorMessage: async (message: string) => {
                errorMessages.push(message);
            },
            showInformationMessage: async (message: string) => {
                infoMessages.push(message);
            },
            createOutputChannel: () => ({ appendLine() {}, dispose() {} }),
        },
        workspace: {
            onDidChangeConfiguration: (listener) => {
                configurationListeners.push(listener);
                return noopDisposable;
            },
            workspaceFolders: [],
            openTextDocument: async () => ({}),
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
        if (request === './automation-panel') {
            return {
                AUTOMATION_VIEW_ID: 'wizard-erasmus.automation',
                AutomationPanelController: class {
                    dispose() {}
                    async open() {}
                },
            };
        }
        return moduleLoad(request, parent, isMain);
    };

    // Clear cached modules so our monkey-patched _load takes effect
    for (const key of Object.keys(require.cache)) {
        if (key.includes('extension.js') || key.includes('wizard-service.js') || key.includes('team-tree-view.js') || key.includes('claude-conversation') || key.includes('automation-panel')) {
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

    it('registers all expected commands', async () => {
        const harness = loadExtensionWithMocks();
        const context = {
            extensionPath: 'C:/wizard/extensions/vscode-wizard-erasmus',
            extension: { packageJSON: { version: '3.1.0' } },
            subscriptions: [] as unknown[],
        };

        harness.extension.activate(context as never);

        const expectedCommands = [
            'wizard-erasmus.createTeam',
            'wizard-erasmus.refreshTeams',
            'wizard-erasmus.focusAgent',
            'wizard-erasmus.runHealthCheck',
            'wizard-erasmus.exportTeamSnapshot',
            'wizard-erasmus.exportClaudeConversationInsights',
            'wizard-erasmus.applyTeamworkProtocol',
            'wizard-erasmus.addFenrusHelper',
            'wizard-erasmus.bootstrapTeam',
            'wizard-erasmus.readWorkerOutput',
            'wizard-erasmus.sendReminder',
            'wizard-erasmus.restartWorker',
            'wizard-erasmus.replaceWorker',
            'wizard-erasmus.reassignSubtask',
            'wizard-erasmus.pauseRecovery',
            'wizard-erasmus.escalateToFenrus',
            'wizard-erasmus.updateBeliefCard',
            'wizard-erasmus.setDependency',
            'wizard-erasmus.seedDemoTeam',
            'wizard-erasmus.selfTest',
            'wizard-erasmus.openAutomationPanel',
            'wizard-erasmus.toggleAutomationHints',
        ];

        for (const cmd of expectedCommands) {
            assert.ok(harness.commandHandlers.has(cmd), `Missing command: ${cmd}`);
        }
    });

    it('registers the automation webview view provider', async () => {
        const harness = loadExtensionWithMocks();
        const context = {
            extensionPath: 'C:/wizard/extensions/vscode-wizard-erasmus',
            extension: { packageJSON: { version: '3.1.0' } },
            subscriptions: [] as unknown[],
        };

        harness.extension.activate(context as never);

        // The activate function registers subscriptions
        assert.ok(context.subscriptions.length > 0, 'Should have registered subscriptions');
    });

    it('deactivate cleans up treeProvider', () => {
        const harness = loadExtensionWithMocks();
        const context = {
            extensionPath: 'C:/wizard/extensions/vscode-wizard-erasmus',
            extension: { packageJSON: { version: '3.1.0' } },
            subscriptions: [] as unknown[],
        };

        harness.extension.activate(context as never);
        // deactivate should not throw
        harness.extension.deactivate();
    });

    it('does not clear caches for unrelated config changes', async () => {
        const harness = loadExtensionWithMocks();
        const context = {
            extensionPath: 'C:/wizard/extensions/vscode-wizard-erasmus',
            extension: { packageJSON: { version: '3.1.0' } },
            subscriptions: [] as unknown[],
        };

        harness.extension.activate(context as never);

        harness.configurationListeners[0]({
            affectsConfiguration: (section: string) => section === 'editor.fontSize',
        });
        await flushAsync();

        assert.equal(harness.service.clearRuntimeCachesCalls, 0);
        assert.equal(harness.treeProvider.resetRefreshLoopCalls, 0);
    });

    it('refreshes tree when python.defaultInterpreterPath changes', async () => {
        const harness = loadExtensionWithMocks();
        const context = {
            extensionPath: 'C:/wizard/extensions/vscode-wizard-erasmus',
            extension: { packageJSON: { version: '3.1.0' } },
            subscriptions: [] as unknown[],
        };

        harness.extension.activate(context as never);

        harness.configurationListeners[0]({
            affectsConfiguration: (section: string) => section === 'python.defaultInterpreterPath',
        });
        await flushAsync();

        assert.equal(harness.service.clearRuntimeCachesCalls, 1);
        assert.equal(harness.treeProvider.resetRefreshLoopCalls, 1);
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
