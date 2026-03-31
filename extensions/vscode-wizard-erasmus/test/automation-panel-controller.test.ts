import assert from 'node:assert/strict';
import { afterEach, describe, it } from 'node:test';

const Module = require('node:module') as {
    _load: (request: string, parent: NodeModule | null, isMain: boolean) => unknown;
};

interface MockWebview {
    html: string;
    options: Record<string, unknown>;
    onDidReceiveMessage: (listener: (message: unknown) => void) => { dispose(): void };
}

interface MockWebviewView {
    webview: MockWebview;
    visible: boolean;
    onDidDispose: (listener: () => void) => { dispose(): void };
    onDidChangeVisibility: (listener: () => void) => { dispose(): void };
    show: (preserveFocus?: boolean) => void;
}

interface MockVscodeModule {
    commands: {
        executeCommand: (command: string) => Promise<void>;
    };
    window: {
        showErrorMessage: (message: string) => Promise<void>;
    };
}

type ModuleWithLoad = typeof Module & {
    _load: (request: string, parent: NodeModule | null, isMain: boolean) => unknown;
};

const moduleCtor = Module as ModuleWithLoad;
const moduleLoad = moduleCtor._load.bind(Module);

afterEach(() => {
    moduleCtor._load = moduleLoad;
    const resolved = require.resolve('../src/automation-panel');
    delete require.cache[resolved];
});

function loadAutomationController(mockVscode: MockVscodeModule) {
    moduleCtor._load = function patchedLoad(request: string, parent: NodeModule | null, isMain: boolean) {
        if (request === 'vscode') {
            return mockVscode;
        }
        return moduleLoad(request, parent, isMain);
    };

    return require('../src/automation-panel') as typeof import('../src/automation-panel');
}

function createSnapshot(hintsVisible = false) {
    return {
        generatedAt: Date.now(),
        teams: [{
            id: 'team-1',
            name: 'automation-demo',
            task: 'Seeded UI smoke flow',
            status: 'active',
            depth: 0,
            parent_team_id: null,
            members: [{
                instance_id: 'worker-1',
                project_name: 'worker-1',
                role: 'worker',
                status: 'working',
            }],
            context: [],
            sub_teams: [],
        }],
        instances: [],
        soloInstances: [],
        events: [],
        alerts: [],
        runtime: {
            fenrusEnabled: true,
            fenrusAvailable: true,
            fenrusLaunchCommand: 'codex',
            recoveryEnabled: true,
            recoveryMode: 'autonomous',
        },
        stats: {
            rootTeams: 1,
            totalTeams: 1,
            totalMembers: 1,
            staleWorkers: 0,
            stuckWorkers: 0,
            soloInstances: 0,
            fenrusPresent: true,
        },
        hintsVisible,
    };
}

describe('automation-panel-controller', () => {
    it('reveals the docked automation view instead of creating a floating panel', async () => {
        const commands: string[] = [];
        const mockVscode: MockVscodeModule = {
            commands: {
                executeCommand: async (command: string) => {
                    commands.push(command);
                },
            },
            window: {
                showErrorMessage: async () => undefined,
            },
        };
        const {
            AutomationPanelController,
            AUTOMATION_VIEW_FOCUS_COMMAND,
            WIZARD_CONTAINER_COMMAND,
        } = loadAutomationController(mockVscode);
        const treeProvider = {
            getSnapshot: async () => createSnapshot(false),
            refresh: async () => undefined,
        };
        const service = {
            getRuntimeConfig: () => ({
                fenrus: { projectName: 'Fenrus' },
                automation: { overlayEnabled: true, hintsVisible: false, statusBarEnabled: true },
            }),
            getExtensionVersion: () => '3.0.0',
        };
        let messageListener: ((message: unknown) => void) | undefined;
        let showCalls = 0;
        const webview: MockWebview = {
            html: '',
            options: {},
            onDidReceiveMessage: (listener) => {
                messageListener = listener;
                return { dispose() {} };
            },
        };
        const view: MockWebviewView = {
            webview,
            visible: true,
            onDidDispose: () => ({ dispose() {} }),
            onDidChangeVisibility: () => ({ dispose() {} }),
            show: () => {
                showCalls += 1;
            },
        };

        const controller = new AutomationPanelController(service as never, treeProvider as never);
        await controller.resolveWebviewView(view as never);
        await controller.open();

        assert.deepEqual(commands, [WIZARD_CONTAINER_COMMAND, AUTOMATION_VIEW_FOCUS_COMMAND]);
        assert.equal(showCalls, 1);
        assert.ok(messageListener);
        assert.match(webview.html, /Wizard Erasmus Automation/);
    });

    it('handles refresh without a resolved view (no-op)', async () => {
        const mockVscode: MockVscodeModule = {
            commands: { executeCommand: async () => undefined },
            window: { showErrorMessage: async () => undefined },
        };
        const { AutomationPanelController } = loadAutomationController(mockVscode);
        const service = {
            getRuntimeConfig: () => ({
                fenrus: { projectName: 'Fenrus' },
                automation: { overlayEnabled: false, hintsVisible: false, statusBarEnabled: false },
            }),
            getExtensionVersion: () => '3.0.0',
        };
        const treeProvider = {
            getSnapshot: async () => createSnapshot(false),
            refresh: async () => undefined,
        };
        const controller = new AutomationPanelController(service as never, treeProvider as never);
        // refresh without resolveWebviewView should not throw
        await controller.refresh();
        controller.dispose();
    });

    it('handles message with unknown action gracefully', async () => {
        const errors: string[] = [];
        const mockVscode: MockVscodeModule = {
            commands: { executeCommand: async () => undefined },
            window: { showErrorMessage: async (msg: string) => { errors.push(msg); } },
        };
        const { AutomationPanelController } = loadAutomationController(mockVscode);
        let messageListener: ((message: unknown) => void) | undefined;
        const webview: MockWebview = {
            html: '',
            options: {},
            onDidReceiveMessage: (listener) => {
                messageListener = listener;
                return { dispose() {} };
            },
        };
        const view: MockWebviewView = {
            webview,
            visible: true,
            onDidDispose: () => ({ dispose() {} }),
            onDidChangeVisibility: () => ({ dispose() {} }),
            show: () => undefined,
        };
        const treeProvider = {
            getSnapshot: async () => createSnapshot(false),
            refresh: async () => undefined,
        };
        const service = {
            getRuntimeConfig: () => ({
                fenrus: { projectName: 'Fenrus' },
                automation: { overlayEnabled: false, hintsVisible: false, statusBarEnabled: false },
            }),
            getExtensionVersion: () => '3.0.0',
        };
        const controller = new AutomationPanelController(service as never, treeProvider as never);
        await controller.resolveWebviewView(view as never);
        assert.ok(messageListener);
        // Send unknown action — should update lastMessage but not throw
        messageListener!({ action: 'nonExistentAction' });
        // Wait for async handling
        await new Promise<void>((resolve) => setImmediate(resolve));
        assert.match(webview.html, /Unknown panel action: nonExistentAction/);
    });

    it('handles createRealTeam with missing name/task', async () => {
        const mockVscode: MockVscodeModule = {
            commands: { executeCommand: async () => undefined },
            window: { showErrorMessage: async () => undefined },
        };
        const { AutomationPanelController } = loadAutomationController(mockVscode);
        let messageListener: ((message: unknown) => void) | undefined;
        const webview: MockWebview = {
            html: '',
            options: {},
            onDidReceiveMessage: (listener) => {
                messageListener = listener;
                return { dispose() {} };
            },
        };
        const view: MockWebviewView = {
            webview,
            visible: true,
            onDidDispose: () => ({ dispose() {} }),
            onDidChangeVisibility: () => ({ dispose() {} }),
            show: () => undefined,
        };
        const treeProvider = {
            getSnapshot: async () => createSnapshot(false),
            refresh: async () => undefined,
        };
        const service = {
            getRuntimeConfig: () => ({
                fenrus: { projectName: 'Fenrus' },
                automation: { overlayEnabled: false, hintsVisible: false, statusBarEnabled: false },
            }),
            getExtensionVersion: () => '3.0.0',
        };
        const controller = new AutomationPanelController(service as never, treeProvider as never);
        await controller.resolveWebviewView(view as never);
        messageListener!({ action: 'createRealTeam', name: '', task: '' });
        await new Promise<void>((resolve) => setImmediate(resolve));
        assert.match(webview.html, /Team name and task are required/);
    });

    it('toggles hints and refreshes the rendered docked view state', async () => {
        const mockVscode: MockVscodeModule = {
            commands: {
                executeCommand: async () => undefined,
            },
            window: {
                showErrorMessage: async () => undefined,
            },
        };
        const { AutomationPanelController } = loadAutomationController(mockVscode);
        let hintsVisible = false;
        const treeProvider = {
            getSnapshot: async () => createSnapshot(hintsVisible),
            refresh: async () => undefined,
        };
        const service = {
            getRuntimeConfig: () => ({
                fenrus: { projectName: 'Fenrus' },
                automation: { overlayEnabled: true, hintsVisible, statusBarEnabled: true },
            }),
            getExtensionVersion: () => '3.0.0',
            setAutomationHintsVisible: async (visible: boolean) => {
                hintsVisible = visible;
            },
            toggleAutomationHintsVisible: async () => {
                hintsVisible = !hintsVisible;
                return hintsVisible;
            },
            seedAutomationDemoTeam: async () => ({
                teamId: 'team-1',
                name: 'automation-demo',
                workerCount: 2,
                fenrusInstanceId: 'fenrus-1',
                workerInstanceIds: ['worker-1', 'worker-2'],
            }),
        };
        const webview: MockWebview = {
            html: '',
            options: {},
            onDidReceiveMessage: () => ({ dispose() {} }),
        };
        const view: MockWebviewView = {
            webview,
            visible: true,
            onDidDispose: () => ({ dispose() {} }),
            onDidChangeVisibility: () => ({ dispose() {} }),
            show: () => undefined,
        };

        const controller = new AutomationPanelController(service as never, treeProvider as never);
        await controller.resolveWebviewView(view as never);
        await controller.toggleHints(true);
        assert.equal(hintsVisible, true);
        assert.match(webview.html, /hints on/);

        await controller.seedDemoTeam();
        assert.match(webview.html, /Seeded demo team &quot;automation-demo&quot; with 2 workers\./);
    });
});
