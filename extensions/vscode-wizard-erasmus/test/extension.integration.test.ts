import assert from 'node:assert/strict';
import { describe, it } from 'node:test';

const moduleCtor = require('module') as { _load: (...args: unknown[]) => unknown };
const moduleLoad = moduleCtor._load.bind(moduleCtor);

interface MockDisposable { dispose(): void }

async function flushAsync(rounds = 3): Promise<void> {
    for (let index = 0; index < rounds; index += 1) {
        await new Promise<void>((resolve) => setImmediate(resolve));
    }
}

function loadExtensionWithMocks() {
    const commandHandlers = new Map<string, (...args: unknown[]) => unknown>();
    const configurationListeners: Array<(event: { affectsConfiguration: (section: string) => boolean }) => void> = [];
    const configurationValues = new Map<string, unknown>([['refreshIntervalSeconds', 15]]);
    const infoMessages: string[] = [];
    const warningMessages: string[] = [];
    const errorMessages: string[] = [];
    const treeViews: Array<{ viewId: string; options: Record<string, unknown> }> = [];
    const webviewProviders: string[] = [];
    const openDocuments: unknown[] = [];
    const openedCommands: string[] = [];

    class FakeTeamAppClient {
        static instances: FakeTeamAppClient[] = [];
        stateOverrides: Record<string, unknown> = {};

        refreshCalls: Array<{ autoLaunch?: boolean }> = [];
        launchCalls = 0;
        launchInstanceCalls = 0;
        closeRuntimeCalls = 0;
        reconfigureCalls = 0;
        submitInitialPrompts: string[] = [];
        followUps: string[] = [];
        terminalInputs: Array<{ text: string; agentId?: string }> = [];
        modelOverrides: Array<{ model: string; agentId?: string }> = [];
        startupProfiles: Array<Record<string, unknown>> = [];
        terminalTraceValues: boolean[] = [];
        selectedTerminalAgents: string[] = [];
        openedAgentTerminals: string[] = [];
        restored: string[] = [];
        selectedAgents: string[] = [];
        attachedInstances: string[] = [];
        approvePendingTrustCalls = 0;
        requestProjectTrustCalls = 0;
        healthChecks = 0;
        exports = 0;
        runtimeActions: string[] = [];
        runtimeActionFailures = new Map<string, string>();
        private readonly listeners = new Set<() => void>();

        constructor(_context: unknown, _output: unknown) {
            FakeTeamAppClient.instances.push(this);
        }

        onDidChangeState(listener: () => void): MockDisposable {
            this.listeners.add(listener);
            return { dispose: () => this.listeners.delete(listener) };
        }

        dispose(): void {}

        getState() {
            const state = {
                connected: false,
                canLaunch: true,
                sessionTitle: 'Shell Session',
                phase: 'idle',
                agents: [],
                chat: [{ sender: 'Erasmus', text: 'Shell chat line' }],
                summaryText: 'Shell summary text',
                summaryDetail: '',
                terminalBody: 'Shell terminal output',
                terminalTitle: 'Terminal',
                terminalMeta: '',
                selectedAgentId: 'erasmus',
                selectedTerminalAgentId: 'erasmus',
                startupProfile: {
                    teamMode: 'simple',
                    launcherPreset: 'claude-code',
                    fenrusLauncherSelection: 'default',
                    fenrusLauncherFollowsSharedProfile: true,
                    dangerousMode: true,
                    command: 'claude',
                    model: 'best',
                    reasoningEffort: 'max',
                },
                selectedAgentDetails: {
                    agentId: 'erasmus',
                    title: 'Erasmus',
                },
                activeInstances: [],
                recentRestoreSessions: [],
                runtimeStatus: 'Disconnected',
                runtimeMode: 'console',
                runtimePath: '/tmp/wizard_team_app_console',
                repoRoot: '/tmp/Wizard_Erasmus',
                automationPrefix: '_test',
                teamMode: 'simple',
                terminalShowLowSignal: false,
                statusLine: 'idle',
                openIncidentCount: 0,
                pendingResumeCount: 0,
                pendingResumeAgents: [],
                mcpStatus: 'not_checked',
                mcpDetail: '',
                trustStatus: 'not_checked',
                pendingTrustProject: '',
                networkAvailable: true,
                networkProbeFailures: 0,
                stateAuditRunning: false,
                lastActivityEvent: '',
                lastActivityDetail: '',
                recentResultSummary: '',
                activeInstanceCount: 0,
            };
            return {
                ...state,
                ...this.stateOverrides,
            };
        }

        async refresh(options: { autoLaunch?: boolean } = {}) {
            this.refreshCalls.push(options);
            return this.getState();
        }

        async launchRuntime() {
            this.launchCalls += 1;
            return {};
        }

        async launchInstance() {
            this.launchInstanceCalls += 1;
            return {};
        }

        async submitInitialPrompt(prompt: string) {
            this.submitInitialPrompts.push(prompt);
            return this.getState();
        }

        async submitFollowUp(prompt: string) {
            this.followUps.push(prompt);
            return this.getState();
        }

        async sendTerminalText(text: string, agentId?: string) {
            this.terminalInputs.push({ text, agentId });
            return this.getState();
        }

        async setAgentModelOverride(model: string, agentId?: string) {
            this.modelOverrides.push({ model, agentId });
            return this.getState();
        }

        async setStartupProfile(update: Record<string, unknown>) {
            this.startupProfiles.push(update);
            return {
                ...this.getState(),
                startupProfile: {
                    ...this.getState().startupProfile,
                    ...update,
                },
                teamMode: typeof update.teamMode === 'string'
                    ? update.teamMode
                    : this.getState().teamMode,
            };
        }

        async setTerminalLowSignal(enabled: boolean) {
            this.terminalTraceValues.push(enabled);
            return {
                ...this.getState(),
                terminalShowLowSignal: enabled,
            };
        }

        async selectTerminalAgent(agentId: string) {
            this.selectedTerminalAgents.push(agentId);
            return {
                ...this.getState(),
                selectedAgentId: agentId,
                selectedTerminalAgentId: agentId,
            };
        }

        async openAgentTerminal(agentId?: string) {
            this.openedAgentTerminals.push(agentId || '');
            return {
                ...this.getState(),
                selectedAgentId: agentId || this.getState().selectedAgentId,
                selectedTerminalAgentId: agentId || this.getState().selectedTerminalAgentId,
            };
        }

        async inspectAgentTerminal() {
            return {
                open: true,
                visible: true,
                agentId: this.getState().selectedTerminalAgentId,
                title: 'Agent Terminal',
                mode: 'relay',
                canSendInput: true,
                canStop: false,
                canRestart: false,
                canRefresh: true,
                canToggleTrace: true,
                traceVisible: false,
                outputLength: String(this.getState().terminalBody || '').length,
                lineCount: 1,
            };
        }

        async restoreSession(restorePath: string) {
            this.restored.push(restorePath);
            return this.getState();
        }

        async selectAgent(agentId: string) {
            this.selectedAgents.push(agentId);
            return this.getState();
        }

        async attachToActiveInstance(instanceId?: string) {
            this.attachedInstances.push(instanceId || '');
            return this.getState();
        }

        async approvePendingTrust() {
            this.approvePendingTrustCalls += 1;
            return {
                ...this.getState(),
                trustStatus: 'trusted',
                pendingTrustProject: '',
            };
        }

        async requestProjectTrust() {
            this.requestProjectTrustCalls += 1;
            return {
                ...this.getState(),
                trustStatus: 'prompt_required',
                pendingTrustProject: '/tmp/Wizard_Erasmus',
            };
        }

        async closeRuntime() {
            this.closeRuntimeCalls += 1;
            return this.getState();
        }

        async exportInspectPayload() {
            this.exports += 1;
            return { ok: true };
        }

        async runHealthCheck() {
            this.healthChecks += 1;
            return { ok: true };
        }

        async invokeRuntimeAction(action: string) {
            this.runtimeActions.push(action);
            const failure = this.runtimeActionFailures.get(action);
            if (failure) {
                throw new Error(failure);
            }
            return this.getState();
        }

        async reconfigure() {
            this.reconfigureCalls += 1;
        }
    }

    class FakeTeamAppSessionTreeProvider {
        static instances: FakeTeamAppSessionTreeProvider[] = [];
        refreshCalls = 0;
        agentFilter: 'all' | 'active' | 'attention' = 'all';
        constructor(private readonly client: FakeTeamAppClient) {
            FakeTeamAppSessionTreeProvider.instances.push(this);
        }
        dispose(): void {}
        refresh(): void {
            this.refreshCalls += 1;
        }
        setAgentFilter(filter: 'all' | 'active' | 'attention'): void {
            this.agentFilter = filter;
            this.refresh();
        }
        inspectSnapshot() {
            const rootItems = [
                {
                    label: 'Shell Session',
                    description: 'idle · console',
                    contextValue: 'wizard-session-root',
                    tooltip: 'Runtime status: Disconnected',
                    childCount: 0,
                },
            ];
            const agents = this.client.getState().agents as Array<Record<string, unknown>>;
            if (Array.isArray(agents) && agents.length > 0) {
                rootItems.push({
                    label: this.agentFilter === 'attention'
                        ? 'Needs Attention'
                        : (this.agentFilter === 'active' ? 'Active Agents' : 'Agents'),
                    description: this.agentFilter === 'attention'
                        ? '1 · attention only'
                        : (this.agentFilter === 'active' ? '1 · active only' : '1'),
                    contextValue: 'wizard-agent-section',
                    tooltip: '',
                    childCount: 1,
                });
            }
            return {
                agentFilter: this.agentFilter,
                rootItems,
                session: {
                    label: 'Shell Session',
                    description: 'idle · console',
                    contextValue: 'wizard-session-root',
                    tooltip: 'Runtime status: Disconnected',
                    childCount: 0,
                },
                activeInstances: [],
                agents: [],
                restores: [],
            };
        }
    }

    class FakeTeamAppShellViewProvider {
        static instances: FakeTeamAppShellViewProvider[] = [];
        openCalls = 0;
        constructor(_client: FakeTeamAppClient, _extensionUri: unknown) {
            FakeTeamAppShellViewProvider.instances.push(this);
        }
        dispose(): void {}
        async open() {
            this.openCalls += 1;
        }
        inspectPresentation() {
            return {
                viewResolved: true,
                renderedHtmlLength: 2048,
                renderedHtmlSummary: {
                    hasHeroSection: true,
                    hasRuntimeToolbar: true,
                    hasRuntimeGuidanceSection: true,
                    hasStartupDefaultsSection: true,
                    hasStartupLauncherHelp: true,
                    hasPromptSection: true,
                    hasChatSection: true,
                    hasSummarySection: true,
                    hasHealthRecoverySection: true,
                    hasRecoveryQueueDetail: true,
                    hasLiveProgressSection: true,
                    hasTerminalSection: true,
                    hasPrimaryLaunchControl: true,
                    hasSecondaryLaunchControl: true,
                    hasAttachLatestControl: true,
                    hasTerminalSelectorControl: false,
                    hasLiveLaneCards: false,
                    liveLaneCardCount: 0,
                    showsLiveLaneAssignments: false,
                    showsRuntimeModeLabel: true,
                    showsGuidanceStatusSnippet: true,
                    showsGuidanceNextActionSnippet: true,
                    showsGuidanceRecoverySnippet: true,
                    showsSelectedTerminalAgent: true,
                    showsLatestChatSnippet: true,
                    showsSummarySnippet: true,
                    showsLiveProgressSnippet: true,
                    showsTerminalSnippet: true,
                    showsSelectedAgentAssignmentSnippet: false,
                    showsSelectedAgentReviewSnippet: false,
                    contentEvidenceCount: 3,
                },
            };
        }
    }

    const noopDisposable: MockDisposable = { dispose() {} };
    const workspaceState = new Map<string, unknown>();
    const mockVscode = {
        commands: {
            registerCommand: (command: string, handler: (...args: unknown[]) => unknown) => {
                commandHandlers.set(command, handler);
                return noopDisposable;
            },
            executeCommand: async (command: string) => {
                openedCommands.push(command);
            },
        },
        window: {
            createTreeView: (viewId: string, options: Record<string, unknown>) => {
                treeViews.push({ viewId, options });
                return noopDisposable;
            },
            registerWebviewViewProvider: (viewId: string) => {
                webviewProviders.push(viewId);
                return noopDisposable;
            },
            showErrorMessage: async (message: string) => {
                errorMessages.push(message);
            },
            showWarningMessage: async (message: string) => {
                warningMessages.push(message);
            },
            showInformationMessage: async (message: string) => {
                infoMessages.push(message);
            },
            showInputBox: async () => 'Do the thing',
            showOpenDialog: async () => [{ fsPath: '/tmp/session.json' }],
            createOutputChannel: () => ({ appendLine() {}, dispose() {} }),
            showTextDocument: async () => {},
        },
        workspace: {
            onDidChangeConfiguration: (listener: (event: { affectsConfiguration: (section: string) => boolean }) => void) => {
                configurationListeners.push(listener);
                return noopDisposable;
            },
            getConfiguration: (_section?: string) => ({
                get: <T>(key: string, fallback: T) => (configurationValues.has(key) ? configurationValues.get(key) : fallback) as T,
            }),
            workspaceFolders: [],
            openTextDocument: async (options: unknown) => {
                openDocuments.push(options);
                return {};
            },
        },
    };

    moduleCtor._load = function patchedLoad(request: unknown, parent: unknown, isMain: unknown) {
        if (request === 'vscode') {
            return mockVscode;
        }
        if (request === './wizard-shell-client-factory') {
            return {
                createWizardShellClient: (...args: unknown[]) => new FakeTeamAppClient(args[0], args[1]),
            };
        }
        if (request === './team-app-session-tree') {
            return { TeamAppSessionTreeProvider: FakeTeamAppSessionTreeProvider };
        }
        if (request === './team-app-shell-view') {
            return {
                TEAM_APP_SHELL_VIEW_ID: 'wizard-erasmus.shell',
                TeamAppShellViewProvider: FakeTeamAppShellViewProvider,
            };
        }
        if (request === './team-app-resolver') {
            return {
                loadTeamAppSettings: () => ({
                    projectRoot: '/tmp/Wizard_Erasmus',
                    pythonPath: 'python',
                    mode: 'extension',
                    standalonePath: undefined,
                    consolePath: undefined,
                    artifactRoot: undefined,
                }),
                resolveTeamAppRuntime: () => ({
                    repoRoot: '/tmp/Wizard_Erasmus',
                    mode: 'extension',
                    executablePath: '',
                }),
            };
        }
        return moduleLoad(request, parent, isMain);
    };

    for (const key of Object.keys(require.cache)) {
        if (key.includes('extensions/vscode-wizard-erasmus') && key.endsWith('.js')) {
            delete require.cache[key];
        }
    }

    const extension = require('../src/extension') as typeof import('../src/extension');

    return {
        extension,
        commandHandlers,
        configurationListeners,
        infoMessages,
        warningMessages,
        errorMessages,
        treeViews,
        webviewProviders,
        openDocuments,
        openedCommands,
        context: {
            extensionPath: 'C:/wizard/extensions/vscode-wizard-erasmus',
            extensionUri: { fsPath: 'C:/wizard/extensions/vscode-wizard-erasmus' },
            extension: { packageJSON: { version: '3.1.0' } },
            subscriptions: [] as unknown[],
            workspaceState: {
                get: <T>(key: string, fallback: T) => (workspaceState.has(key) ? workspaceState.get(key) : fallback) as T,
                update: async (key: string, value: unknown) => {
                    workspaceState.set(key, value);
                },
            },
        },
        configurationValues,
        get client() {
            assert.equal(FakeTeamAppClient.instances.length, 1, 'Expected one TeamAppClient instance.');
            return FakeTeamAppClient.instances[0];
        },
        get treeProvider() {
            assert.equal(FakeTeamAppSessionTreeProvider.instances.length, 1, 'Expected one TeamAppSessionTreeProvider instance.');
            return FakeTeamAppSessionTreeProvider.instances[0];
        },
        get shellProvider() {
            assert.equal(FakeTeamAppShellViewProvider.instances.length, 1, 'Expected one TeamAppShellViewProvider instance.');
            return FakeTeamAppShellViewProvider.instances[0];
        },
    };
}

describe('extension integration', () => {
    it('registers the Team App tree and shell views on activation', () => {
        const harness = loadExtensionWithMocks();
        harness.extension.activate(harness.context as never);

        assert.equal(harness.treeViews.length, 1);
        assert.equal(harness.treeViews[0].viewId, 'wizard-erasmus.teams');
        assert.deepEqual(harness.webviewProviders, ['wizard-erasmus.shell']);
        assert.deepEqual(harness.errorMessages, []);
    });

    it('registers core Team App commands and legacy redirects', () => {
        const harness = loadExtensionWithMocks();
        harness.extension.activate(harness.context as never);

        const expected = [
            'wizard-erasmus.openMainView',
            'wizard-erasmus.launchRuntime',
            'wizard-erasmus.launchTeamApp',
            'wizard-erasmus.launchAdditionalInstance',
            'wizard-erasmus.attachActiveInstance',
            'wizard-erasmus.closeInstance',
            'wizard-erasmus.createTeam',
            'wizard-erasmus.startSession',
            'wizard-erasmus.startSessionWithPrompt',
            'wizard-erasmus.beginSessionWithPrompt',
            'wizard-erasmus.sendFollowUp',
            'wizard-erasmus.sendFollowUpWithPrompt',
            'wizard-erasmus.beginFollowUpWithPrompt',
            'wizard-erasmus.sendTerminalText',
            'wizard-erasmus.setSelectedAgentModel',
            'wizard-erasmus.setStartupProfile',
            'wizard-erasmus.selectTerminalAgent',
            'wizard-erasmus.openAgentTerminal',
            'wizard-erasmus.openSelectedAgentTerminal',
            'wizard-erasmus.toggleTerminalTrace',
            'wizard-erasmus.forceOversight',
            'wizard-erasmus.runRuntimeHealthSweep',
            'wizard-erasmus.resumePendingAgents',
            'wizard-erasmus.interruptSelectedAgent',
            'wizard-erasmus.useSelectedAgentDefault',
            'wizard-erasmus.forceSelectedAgentCodex',
            'wizard-erasmus.forceSelectedAgentClaude',
            'wizard-erasmus.forceSelectedAgentClaudeCode',
            'wizard-erasmus.restoreLatestSession',
            'wizard-erasmus.flushRuntimeSnapshot',
            'wizard-erasmus.restoreSession',
            'wizard-erasmus.approveProjectTrust',
            'wizard-erasmus.requestProjectTrust',
            'wizard-erasmus.refreshTeams',
            'wizard-erasmus.showAllAgents',
            'wizard-erasmus.showActiveAgents',
            'wizard-erasmus.showAttentionAgents',
            'wizard-erasmus.inspectState',
            'wizard-erasmus.inspectShellPresentation',
            'wizard-erasmus.inspectAgentTerminal',
            'wizard-erasmus.inspectSessionTree',
            'wizard-erasmus.getShellState',
            'wizard-erasmus.focusAgent',
            'wizard-erasmus.runHealthCheck',
            'wizard-erasmus.exportTeamSnapshot',
            'wizard-erasmus.openAutomationPanel',
            'wizard-erasmus.selfTest',
            'wizard-erasmus.sendReminder',
        ];

        for (const command of expected) {
            assert.ok(harness.commandHandlers.has(command), `Missing command ${command}`);
        }
    });

    it('routes project-trust approval through the Team App client', async () => {
        const harness = loadExtensionWithMocks();
        harness.extension.activate(harness.context as never);

        await harness.commandHandlers.get('wizard-erasmus.approveProjectTrust')?.();

        assert.equal(harness.client.approvePendingTrustCalls, 1);
        assert.equal(harness.shellProvider.openCalls, 1);
    });

    it('routes project-trust requests through the Team App client', async () => {
        const harness = loadExtensionWithMocks();
        harness.extension.activate(harness.context as never);

        await harness.commandHandlers.get('wizard-erasmus.requestProjectTrust')?.();

        assert.equal(harness.client.requestProjectTrustCalls, 1);
        assert.equal(harness.shellProvider.openCalls, 1);
    });

    it('starts a Team App session from the createTeam compatibility command', async () => {
        const harness = loadExtensionWithMocks();
        harness.extension.activate(harness.context as never);

        await harness.commandHandlers.get('wizard-erasmus.createTeam')?.();

        assert.equal(harness.shellProvider.openCalls, 1);
        assert.deepEqual(harness.client.submitInitialPrompts, ['Do the thing']);
    });

    it('supports prompt-driven session commands for harness callers', async () => {
        const harness = loadExtensionWithMocks();
        harness.extension.activate(harness.context as never);

        await harness.commandHandlers.get('wizard-erasmus.startSessionWithPrompt')?.('Ship the harness update');
        await harness.commandHandlers.get('wizard-erasmus.sendFollowUpWithPrompt')?.('Also attach to the latest runtime');

        assert.deepEqual(harness.client.submitInitialPrompts, ['Ship the harness update']);
        assert.deepEqual(harness.client.followUps, ['Also attach to the latest runtime']);
    });

    it('supports async prompt-driven session commands for harness callers', async () => {
        const harness = loadExtensionWithMocks();
        harness.extension.activate(harness.context as never);

        const start = await harness.commandHandlers.get('wizard-erasmus.beginSessionWithPrompt')?.('Launch a background session');
        const followUp = await harness.commandHandlers.get('wizard-erasmus.beginFollowUpWithPrompt')?.('Queue a background follow-up');
        await flushAsync();

        assert.deepEqual(start, {
            accepted: true,
            action: 'start-session',
            prompt: 'Launch a background session',
        });
        assert.deepEqual(followUp, {
            accepted: true,
            action: 'send-follow-up',
            prompt: 'Queue a background follow-up',
        });
        assert.deepEqual(harness.client.submitInitialPrompts, ['Launch a background session']);
        assert.deepEqual(harness.client.followUps, ['Queue a background follow-up']);
    });

    it('routes restore command through Team App restore flow', async () => {
        const harness = loadExtensionWithMocks();
        harness.extension.activate(harness.context as never);

        await harness.commandHandlers.get('wizard-erasmus.restoreSession')?.();

        assert.deepEqual(harness.client.restored, ['/tmp/session.json']);
    });

    it('attaches to an active instance and can close it from the new commands', async () => {
        const harness = loadExtensionWithMocks();
        harness.extension.activate(harness.context as never);

        await harness.commandHandlers.get('wizard-erasmus.attachActiveInstance')?.('instance-77');
        await harness.commandHandlers.get('wizard-erasmus.closeInstance')?.();

        assert.deepEqual(harness.client.attachedInstances, ['instance-77']);
        assert.equal(harness.client.closeRuntimeCalls, 1);
    });

    it('launches an additional Team App instance from the dedicated command', async () => {
        const harness = loadExtensionWithMocks();
        harness.extension.activate(harness.context as never);

        await harness.commandHandlers.get('wizard-erasmus.launchAdditionalInstance')?.();

        assert.equal(harness.client.launchInstanceCalls, 1);
    });

    it('attaches the local session instead of launching another runtime in extension mode', async () => {
        const harness = loadExtensionWithMocks();
        harness.extension.activate(harness.context as never);
        harness.client.stateOverrides.runtimeMode = 'extension';

        await harness.commandHandlers.get('wizard-erasmus.launchAdditionalInstance')?.();

        assert.equal(harness.client.launchInstanceCalls, 0);
        assert.deepEqual(harness.client.attachedInstances, ['']);
    });

    it('focuses the selected agent in the Team App client', async () => {
        const harness = loadExtensionWithMocks();
        harness.extension.activate(harness.context as never);

        await harness.commandHandlers.get('wizard-erasmus.focusAgent')?.('worker-2');

        assert.deepEqual(harness.client.selectedAgents, ['worker-2']);
    });

    it('sends terminal text through the Team App client', async () => {
        const harness = loadExtensionWithMocks();
        harness.extension.activate(harness.context as never);

        await harness.commandHandlers.get('wizard-erasmus.sendTerminalText')?.('tail -n 20 build.log', 'erasmus');

        assert.deepEqual(harness.client.terminalInputs, [{ text: 'tail -n 20 build.log', agentId: 'erasmus' }]);
    });

    it('sets the selected agent model through the Team App client', async () => {
        const harness = loadExtensionWithMocks();
        harness.extension.activate(harness.context as never);

        await harness.commandHandlers.get('wizard-erasmus.setSelectedAgentModel')?.('gpt-5.4', 'worker-2');

        assert.deepEqual(harness.client.modelOverrides, [{ model: 'gpt-5.4', agentId: 'worker-2' }]);
    });

    it('updates startup defaults through the Team App client', async () => {
        const harness = loadExtensionWithMocks();
        harness.extension.activate(harness.context as never);

        await harness.commandHandlers.get('wizard-erasmus.setStartupProfile')?.({
            teamMode: 'full',
            launcherPreset: 'codex',
            fenrusLauncherSelection: 'default',
            dangerousMode: false,
            command: 'codex',
            model: 'gpt-5.4',
            reasoningEffort: 'high',
        });

        assert.deepEqual(harness.client.startupProfiles, [{
            teamMode: 'full',
            launcherPreset: 'codex',
            fenrusLauncherSelection: 'default',
            dangerousMode: false,
            command: 'codex',
            model: 'gpt-5.4',
            reasoningEffort: 'high',
        }]);
    });

    it('toggles terminal trace visibility through the Team App client', async () => {
        const harness = loadExtensionWithMocks();
        harness.extension.activate(harness.context as never);

        await harness.commandHandlers.get('wizard-erasmus.toggleTerminalTrace')?.(true);

        assert.deepEqual(harness.client.terminalTraceValues, [true]);
    });

    it('switches the visible terminal lane through the Team App client', async () => {
        const harness = loadExtensionWithMocks();
        harness.extension.activate(harness.context as never);

        await harness.commandHandlers.get('wizard-erasmus.selectTerminalAgent')?.('worker-2');

        assert.deepEqual(harness.client.selectedTerminalAgents, ['worker-2']);
    });

    it('opens the dedicated agent terminal through the Team App client', async () => {
        const harness = loadExtensionWithMocks();
        harness.extension.activate(harness.context as never);

        await harness.commandHandlers.get('wizard-erasmus.openAgentTerminal')?.('worker-2');
        const inspect = await harness.commandHandlers.get('wizard-erasmus.inspectAgentTerminal')?.();

        assert.deepEqual(harness.client.openedAgentTerminals, ['worker-2']);
        assert.equal(harness.shellProvider.openCalls, 1);
        assert.equal((inspect as Record<string, unknown>).open, true);
        assert.equal((inspect as Record<string, unknown>).agentId, 'erasmus');
    });

    it('returns a structured shell presentation snapshot for harness callers', async () => {
        const harness = loadExtensionWithMocks();
        harness.extension.activate(harness.context as never);

        const result = await harness.commandHandlers.get('wizard-erasmus.inspectShellPresentation')?.();

        assert.deepEqual(result, {
            viewResolved: true,
            renderedHtmlLength: 2048,
            renderedHtmlSummary: {
                hasHeroSection: true,
                hasRuntimeToolbar: true,
                hasRuntimeGuidanceSection: true,
                hasStartupDefaultsSection: true,
                hasStartupLauncherHelp: true,
                hasPromptSection: true,
                hasChatSection: true,
                hasSummarySection: true,
                hasHealthRecoverySection: true,
                hasRecoveryQueueDetail: true,
                hasLiveProgressSection: true,
                hasTerminalSection: true,
                hasPrimaryLaunchControl: true,
                hasSecondaryLaunchControl: true,
                hasAttachLatestControl: true,
                hasTerminalSelectorControl: false,
                hasLiveLaneCards: false,
                liveLaneCardCount: 0,
                showsLiveLaneAssignments: false,
                showsRuntimeModeLabel: true,
                showsGuidanceStatusSnippet: true,
                showsGuidanceNextActionSnippet: true,
                showsGuidanceRecoverySnippet: true,
                showsSelectedTerminalAgent: true,
                showsLatestChatSnippet: true,
                showsSummarySnippet: true,
                showsLiveProgressSnippet: true,
                showsTerminalSnippet: true,
                showsSelectedAgentAssignmentSnippet: false,
                showsSelectedAgentReviewSnippet: false,
                contentEvidenceCount: 3,
            },
            presentation: {
                sessionTitle: 'Shell Session',
                runtimeMode: 'console',
                runtimeModeLabel: 'in-editor console runtime',
                prefersInEditorShell: true,
                primaryLaunchLabel: 'Start In-Editor Runtime',
                secondaryLaunchLabel: 'Start Additional In-Editor Runtime',
                showsAttachLatestControl: true,
                selectedAgentId: 'erasmus',
                selectedTerminalAgentId: 'erasmus',
                selectedAgentTitle: 'Erasmus',
                selectedAgentNeedsAttention: false,
                selectedAgentAssignmentSnippet: '',
                selectedAgentReviewSnippet: '',
                hasTerminalSelector: false,
                terminalSelectableCount: 0,
                hasStartupPanel: true,
                startupTeamMode: 'simple',
                startupLauncherPreset: 'claude-code',
                startupFenrusLauncherSelection: 'default',
                startupDangerousMode: true,
                startupCommandSnippet: 'claude',
                hasRuntimeGuidance: true,
                guidanceSeverity: 'healthy',
                guidanceStatusSnippet: 'The in-editor runtime is idle and ready for work.',
                guidanceNextActionSnippet: 'Start Session to launch a new run in this shell.',
                guidanceRecoverySnippet: 'No recovery is needed because the runtime is idle.',
                terminalTraceVisible: false,
                agentCount: 0,
                activeInstanceCount: 0,
                recentRestoreCount: 0,
                hasChatPanel: true,
                chatLineCount: 1,
                chatHasContent: true,
                chatPlaceholderVisible: false,
                latestChatSnippet: 'Shell chat line',
                hasSummaryPanel: true,
                summaryHasContent: true,
                summaryPlaceholderVisible: false,
                summarySnippet: 'Shell summary text',
                hasLiveProgressPanel: true,
                completedAgentCount: 0,
                blockedAgentCount: 0,
                waitingAgentCount: 0,
                liveProgressSnippet: 'Shell summary text',
                liveLaneCount: 0,
                hasTerminalPanel: true,
                terminalHasContent: true,
                terminalPlaceholderVisible: false,
                terminalSnippet: 'Shell terminal output',
            },
        });
        assert.equal(harness.shellProvider.openCalls, 1);
    });

    it('returns a structured session tree snapshot for harness callers', async () => {
        const harness = loadExtensionWithMocks();
        harness.extension.activate(harness.context as never);

        const result = await harness.commandHandlers.get('wizard-erasmus.inspectSessionTree')?.();

        assert.deepEqual(result, {
            agentFilter: 'all',
            rootItems: [
                {
                    label: 'Shell Session',
                    description: 'idle · console',
                    contextValue: 'wizard-session-root',
                    tooltip: 'Runtime status: Disconnected',
                    childCount: 0,
                },
            ],
            session: {
                label: 'Shell Session',
                description: 'idle · console',
                contextValue: 'wizard-session-root',
                tooltip: 'Runtime status: Disconnected',
                childCount: 0,
            },
            activeInstances: [],
            agents: [],
            restores: [],
        });
    });

    it('switches the Sessions tree into the needs-attention filter', async () => {
        const harness = loadExtensionWithMocks();
        harness.extension.activate(harness.context as never);
        harness.client.stateOverrides.agents = [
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
                        statusReason: 'Needs review',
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
        ];

        await harness.commandHandlers.get('wizard-erasmus.showAttentionAgents')?.();
        const result = await harness.commandHandlers.get('wizard-erasmus.inspectSessionTree')?.() as Record<string, unknown>;

        assert.equal(result.agentFilter, 'attention');
        const rootItems = result.rootItems as Array<Record<string, unknown>>;
        assert.equal(rootItems[1]?.label, 'Needs Attention');
    });

    it('routes runtime-native recovery actions through the Team App client', async () => {
        const harness = loadExtensionWithMocks();
        harness.extension.activate(harness.context as never);

        await harness.commandHandlers.get('wizard-erasmus.forceOversight')?.();
        await harness.commandHandlers.get('wizard-erasmus.runRuntimeHealthSweep')?.();
        await harness.commandHandlers.get('wizard-erasmus.resumePendingAgents')?.();
        await harness.commandHandlers.get('wizard-erasmus.interruptSelectedAgent')?.();
        await harness.commandHandlers.get('wizard-erasmus.useSelectedAgentDefault')?.();
        await harness.commandHandlers.get('wizard-erasmus.forceSelectedAgentCodex')?.();
        await harness.commandHandlers.get('wizard-erasmus.forceSelectedAgentClaude')?.();
        await harness.commandHandlers.get('wizard-erasmus.forceSelectedAgentClaudeCode')?.();
        await harness.commandHandlers.get('wizard-erasmus.restoreLatestSession')?.();
        await harness.commandHandlers.get('wizard-erasmus.flushRuntimeSnapshot')?.();

        assert.deepEqual(
            harness.client.runtimeActions,
            [
                'force_oversight',
                'health_check',
                'resume_pending_agents',
                'interrupt_selected_agent',
                'agent_use_default',
                'agent_force_codex',
                'agent_force_claude',
                'agent_force_claude_code',
                'restore_latest_session',
                'flush_snapshot',
            ],
        );
        assert.equal(harness.shellProvider.openCalls, 10);
    });

    it('suppresses duplicate recovery error popups for repeated failures', async () => {
        const harness = loadExtensionWithMocks();
        harness.extension.activate(harness.context as never);
        harness.client.runtimeActionFailures.set('resume_pending_agents', 'Recovery action failed: Instance not found');

        await harness.commandHandlers.get('wizard-erasmus.resumePendingAgents')?.();
        await harness.commandHandlers.get('wizard-erasmus.resumePendingAgents')?.();

        assert.deepEqual(harness.errorMessages, ['Recovery action failed: Instance not found']);
        assert.deepEqual(harness.client.runtimeActions, ['resume_pending_agents']);
    });

    it('preselects the clicked agent for agent-scoped runtime actions', async () => {
        const harness = loadExtensionWithMocks();
        harness.extension.activate(harness.context as never);

        await harness.commandHandlers.get('wizard-erasmus.interruptSelectedAgent')?.('worker-2');
        await harness.commandHandlers.get('wizard-erasmus.useSelectedAgentDefault')?.('worker-3');
        await harness.commandHandlers.get('wizard-erasmus.forceSelectedAgentCodex')?.('worker-4');

        assert.deepEqual(harness.client.selectedAgents, ['worker-2', 'worker-3', 'worker-4']);
        assert.deepEqual(harness.client.runtimeActions, [
            'interrupt_selected_agent',
            'agent_use_default',
            'agent_force_codex',
        ]);
        assert.equal(harness.shellProvider.openCalls, 3);
    });

    it('reconfigures the client when wizard settings change', async () => {
        const harness = loadExtensionWithMocks();
        harness.extension.activate(harness.context as never);

        harness.configurationListeners[0]({
            affectsConfiguration: (section: string) => section === 'wizard-erasmus',
        });
        await flushAsync();

        assert.equal(harness.client.reconfigureCalls, 1);
        assert.equal(harness.treeProvider.refreshCalls, 1);
    });

    it('schedules background refresh using the configured interval', () => {
        const harness = loadExtensionWithMocks();
        harness.configurationValues.set('refreshIntervalSeconds', 9);

        const originalSetInterval = global.setInterval;
        const originalClearInterval = global.clearInterval;
        const scheduled: Array<{ callback: () => void; ms: number }> = [];
        const cleared: unknown[] = [];
        global.setInterval = ((callback: (...args: unknown[]) => void, ms?: number) => {
            const handle = {
                callback: () => callback(),
                ms: Number(ms || 0),
                unref() {},
            };
            scheduled.push({ callback: handle.callback, ms: handle.ms });
            return handle as unknown as ReturnType<typeof setInterval>;
        }) as typeof setInterval;
        global.clearInterval = ((handle: unknown) => {
            cleared.push(handle);
        }) as typeof clearInterval;

        try {
            harness.extension.activate(harness.context as never);
        } finally {
            global.setInterval = originalSetInterval;
            global.clearInterval = originalClearInterval;
        }

        assert.equal(scheduled.length, 1);
        assert.equal(scheduled[0]?.ms, 9000);
        void scheduled[0]?.callback();
        assert.deepEqual(harness.client.refreshCalls, [
            { autoLaunch: false },
            { autoLaunch: false },
        ]);
        assert.equal(cleared.length, 0);
    });

    it('opens health check and snapshot documents', async () => {
        const harness = loadExtensionWithMocks();
        harness.extension.activate(harness.context as never);

        await harness.commandHandlers.get('wizard-erasmus.runHealthCheck')?.();
        await harness.commandHandlers.get('wizard-erasmus.exportTeamSnapshot')?.();

        assert.equal(harness.client.healthChecks, 1);
        assert.equal(harness.client.exports, 1);
        assert.equal(harness.openDocuments.length, 2);
    });

    it('returns structured inspect and shell state for automation callers', async () => {
        const harness = loadExtensionWithMocks();
        harness.extension.activate(harness.context as never);

        const inspect = await harness.commandHandlers.get('wizard-erasmus.inspectState')?.();
        const shellState = await harness.commandHandlers.get('wizard-erasmus.getShellState')?.();

        assert.deepEqual(inspect, { ok: true });
        assert.equal((shellState as { sessionTitle?: string }).sessionTitle, 'Shell Session');
    });

    it('redirects legacy commands with a warning instead of running worker management', async () => {
        const harness = loadExtensionWithMocks();
        harness.extension.activate(harness.context as never);

        await harness.commandHandlers.get('wizard-erasmus.sendReminder')?.();

        assert.equal(harness.shellProvider.openCalls, 1);
        assert.equal(harness.warningMessages.length, 1);
        assert.match(harness.warningMessages[0], /legacy/i);
    });
});
