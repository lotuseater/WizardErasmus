import * as vscode from 'vscode';

import { TeamAppResolvedRuntime } from './team-app-types';
import { AgentTreeFilter, TeamAppSessionTreeProvider } from './team-app-session-tree';
import { TeamAppShellViewProvider, TEAM_APP_SHELL_VIEW_ID } from './team-app-shell-view';
import { describeTeamAppShellPresentation } from './team-app-shell-render';
import { resolveTeamAppRuntime } from './team-app-resolver';
import { createUiErrorNotifier } from './ui-error-notifier';
import { createWizardShellClient } from './wizard-shell-client-factory';

let treeProvider: TeamAppSessionTreeProvider | undefined;

const LEGACY_RETIRED_COMMANDS = [
    'wizard-erasmus.sendReminder',
    'wizard-erasmus.restartWorker',
    'wizard-erasmus.replaceWorker',
    'wizard-erasmus.reassignSubtask',
    'wizard-erasmus.escalateToFenrus',
    'wizard-erasmus.readWorkerOutput',
    'wizard-erasmus.pauseRecovery',
    'wizard-erasmus.addFenrusHelper',
    'wizard-erasmus.exportClaudeConversationInsights',
    'wizard-erasmus.applyTeamworkProtocol',
    'wizard-erasmus.bootstrapTeam',
    'wizard-erasmus.updateBeliefCard',
    'wizard-erasmus.setDependency',
    'wizard-erasmus.seedDemoTeam',
    'wizard-erasmus.toggleAutomationHints',
];

const AGENT_SCOPED_RUNTIME_ACTIONS = new Set([
    'interrupt_selected_agent',
    'agent_use_default',
    'agent_force_codex',
    'agent_force_claude',
    'agent_force_claude_code',
]);
const NOISY_RUNTIME_ACTIONS = new Set([
    'resume_pending_agents',
    'restore_latest_session',
    'flush_snapshot',
]);
const DUPLICATE_RUNTIME_ACTION_WINDOW_MS = 10_000;

function resolveAgentId(candidate: unknown): string {
    if (typeof candidate === 'string') {
        return candidate;
    }
    if (candidate && typeof candidate === 'object') {
        const withId = candidate as { id?: unknown; agent?: { id?: unknown } };
        if (typeof withId.id === 'string') {
            return withId.id;
        }
        if (withId.agent && typeof withId.agent.id === 'string') {
            return withId.agent.id;
        }
    }
    return '';
}

function resolvePromptArgument(candidate: unknown): string {
    return typeof candidate === 'string' ? candidate.trim() : '';
}

async function openJsonDocument(payload: unknown, title: string): Promise<void> {
    const document = await vscode.workspace.openTextDocument({
        language: title.endsWith('.md') ? 'markdown' : 'json',
        content: typeof payload === 'string' ? payload : JSON.stringify(payload, null, 2),
    });
    await vscode.window.showTextDocument(document, { preview: false });
}

export function activate(context: vscode.ExtensionContext) {
    const output = vscode.window.createOutputChannel('Wizard Erasmus');
    const uiErrors = createUiErrorNotifier(output);
    const client = createWizardShellClient(context, output);
    const initialAgentTreeFilter = context.workspaceState.get<AgentTreeFilter>('wizard-erasmus.agentTreeFilter', 'all');
    treeProvider = new TeamAppSessionTreeProvider(client, initialAgentTreeFilter);
    const shellProvider = new TeamAppShellViewProvider(client, context.extensionUri, uiErrors.show);
    let refreshTimer: ReturnType<typeof setInterval> | undefined;
    const inFlightRuntimeActions = new Set<string>();
    const lastFailedRuntimeActionAt = new Map<string, number>();

    const registerCommand = (command: string, handler: (...args: unknown[]) => Promise<unknown> | unknown) =>
        vscode.commands.registerCommand(command, async (...args: unknown[]) => {
            try {
                return await handler(...args);
            } catch (error) {
                await uiErrors.show(error instanceof Error ? error.message : String(error));
                return undefined;
            }
        });

    const refreshIntervalSeconds = (): number => {
        const configured = vscode.workspace
            .getConfiguration('wizard-erasmus')
            .get<number>('refreshIntervalSeconds', 15);
        if (typeof configured !== 'number' || !Number.isFinite(configured)) {
            return 15;
        }
        return Math.min(300, Math.max(3, Math.round(configured)));
    };

    const scheduleAutoRefresh = (): void => {
        if (refreshTimer) {
            clearInterval(refreshTimer);
            refreshTimer = undefined;
        }
        const intervalMs = refreshIntervalSeconds() * 1000;
        refreshTimer = setInterval(() => {
            void client.refresh({ autoLaunch: false }).catch((error) => {
                output.appendLine(
                    `[wizard-erasmus] background refresh failed: ${error instanceof Error ? error.message : String(error)}`,
                );
            });
        }, intervalMs);
        if (typeof (refreshTimer as { unref?: () => void }).unref === 'function') {
            (refreshTimer as { unref: () => void }).unref();
        }
    };

    scheduleAutoRefresh();

    const beginBackgroundAction = (
        label: string,
        task: Promise<unknown>,
        extra: Record<string, unknown> = {},
    ): Record<string, unknown> => {
        void task.catch((error) => {
            output.appendLine(`[wizard-erasmus] ${label} failed: ${error instanceof Error ? error.message : String(error)}`);
        });
        return {
            accepted: true,
            action: label,
            ...extra,
        };
    };

    const startSession = async (candidatePrompt?: unknown): Promise<unknown> => {
        await shellProvider.open();
        const providedPrompt = resolvePromptArgument(candidatePrompt);
        const prompt = providedPrompt || (await vscode.window.showInputBox({
            prompt: 'Describe the task for the Wizard runtime',
            ignoreFocusOut: true,
        }))?.trim() || '';
        if (!prompt) {
            return;
        }
        return client.submitInitialPrompt(prompt);
    };

    const sendFollowUp = async (candidatePrompt?: unknown): Promise<unknown> => {
        await shellProvider.open();
        const providedPrompt = resolvePromptArgument(candidatePrompt);
        const prompt = providedPrompt || (await vscode.window.showInputBox({
            prompt: 'Follow-up prompt for the active Wizard session',
            ignoreFocusOut: true,
        }))?.trim() || '';
        if (!prompt) {
            return;
        }
        return client.submitFollowUp(prompt);
    };

    const sendTerminalText = async (candidateText?: unknown, candidateAgentId?: unknown): Promise<unknown> => {
        await shellProvider.open();
        const providedText = resolvePromptArgument(candidateText);
        const text = providedText || (await vscode.window.showInputBox({
            prompt: 'Terminal input for the selected Wizard agent',
            ignoreFocusOut: true,
        }))?.trim() || '';
        if (!text) {
            return;
        }
        const agentId = resolveAgentId(candidateAgentId);
        return client.sendTerminalText(text, agentId || undefined);
    };

    const setSelectedAgentModel = async (candidateModel?: unknown, candidateAgentId?: unknown): Promise<unknown> => {
        await shellProvider.open();
        const currentState = client.getState();
        const selectedAgentId = resolveAgentId(candidateAgentId) || currentState.selectedAgentDetails?.agentId || '';
        if (!selectedAgentId) {
            throw new Error('Select an agent before setting a model override.');
        }
        const providedModel = resolvePromptArgument(candidateModel);
        const model = providedModel || (await vscode.window.showInputBox({
            prompt: `Model override for ${currentState.selectedAgentDetails?.title || selectedAgentId}`,
            ignoreFocusOut: true,
            value: currentState.selectedAgentDetails?.model || '',
        }))?.trim() || '';
        if (!model) {
            return;
        }
        return client.setAgentModelOverride(model, selectedAgentId);
    };

    const setTerminalTraceVisible = async (candidateEnabled?: unknown): Promise<unknown> => {
        await shellProvider.open();
        const currentState = client.getState();
        const enabled = typeof candidateEnabled === 'boolean'
            ? candidateEnabled
            : !currentState.terminalShowLowSignal;
        return client.setTerminalLowSignal(enabled);
    };

    const selectTerminalAgent = async (candidate?: unknown): Promise<unknown> => {
        await shellProvider.open();
        const agentId = resolveAgentId(candidate);
        if (!agentId) {
            throw new Error('Select an agent before switching the terminal lane.');
        }
        return client.selectTerminalAgent(agentId);
    };

    const openAgentTerminal = async (candidate?: unknown): Promise<unknown> => {
        await shellProvider.open();
        const currentState = client.getState();
        const agentId = resolveAgentId(candidate)
            || currentState.selectedTerminalAgentId
            || currentState.selectedAgentId
            || '';
        if (!agentId) {
            throw new Error('Select an agent before opening the Agent Terminal.');
        }
        return client.openAgentTerminal(agentId);
    };

    const updateStartupProfile = async (candidate?: unknown): Promise<unknown> => {
        await shellProvider.open();
        const payload = candidate && typeof candidate === 'object'
            ? candidate as Record<string, unknown>
            : {};
        return client.setStartupProfile({
            teamMode: typeof payload.teamMode === 'string' ? payload.teamMode : undefined,
            launcherPreset: typeof payload.launcherPreset === 'string' ? payload.launcherPreset : undefined,
            fenrusLauncherSelection:
                typeof payload.fenrusLauncherSelection === 'string'
                    ? payload.fenrusLauncherSelection
                    : undefined,
            dangerousMode:
                typeof payload.dangerousMode === 'boolean' ? payload.dangerousMode : undefined,
            command: typeof payload.command === 'string' ? payload.command : undefined,
            model: typeof payload.model === 'string' ? payload.model : undefined,
            reasoningEffort:
                typeof payload.reasoningEffort === 'string' ? payload.reasoningEffort : undefined,
        });
    };

    const setAgentTreeFilter = async (filter: AgentTreeFilter): Promise<unknown> => {
        treeProvider?.setAgentFilter(filter);
        await context.workspaceState.update('wizard-erasmus.agentTreeFilter', filter);
        return treeProvider?.inspectSnapshot();
    };

    const invokeRuntimeAction = async (action: string, candidate?: unknown): Promise<unknown> => {
        await shellProvider.open();
        const now = Date.now();
        if (inFlightRuntimeActions.has(action)) {
            output.appendLine(`[wizard-erasmus] ignored duplicate in-flight runtime action "${action}"`);
            return client.getState();
        }
        if (NOISY_RUNTIME_ACTIONS.has(action)) {
            const lastFailure = lastFailedRuntimeActionAt.get(action) || 0;
            if (now - lastFailure < DUPLICATE_RUNTIME_ACTION_WINDOW_MS) {
                output.appendLine(`[wizard-erasmus] suppressed repeated noisy runtime action "${action}" after a recent failure`);
                return client.getState();
            }
        }
        const agentId = resolveAgentId(candidate);
        if (agentId && AGENT_SCOPED_RUNTIME_ACTIONS.has(action)) {
            await client.selectAgent(agentId, true);
        }
        inFlightRuntimeActions.add(action);
        try {
            const result = await client.invokeRuntimeAction(action, action === 'health_check' ? 20_000 : undefined);
            lastFailedRuntimeActionAt.delete(action);
            return result;
        } catch (error) {
            lastFailedRuntimeActionAt.set(action, Date.now());
            throw error;
        } finally {
            inFlightRuntimeActions.delete(action);
        }
    };

    const launchRuntimeShell = async (): Promise<void> => {
        await shellProvider.open();
        await client.launchRuntime();
        await client.refresh({ autoLaunch: false });
    };

    const launchSecondaryRuntime = async (): Promise<void> => {
        await shellProvider.open();
        if (client.getState().runtimeMode === 'extension') {
            await client.attachToActiveInstance();
        } else {
            await client.launchInstance();
        }
        await client.refresh({ autoLaunch: false });
    };

    const restoreSession = async (pathFromCommand?: string): Promise<void> => {
        let targetPath = pathFromCommand;
        if (!targetPath) {
            const picked = await vscode.window.showOpenDialog({
                canSelectMany: false,
                openLabel: 'Restore Wizard Session',
                filters: { JSON: ['json'] },
            });
            targetPath = picked?.[0]?.fsPath;
        }
        if (!targetPath) {
            return;
        }
        await shellProvider.open();
        await client.restoreSession(targetPath);
    };

    const approveProjectTrust = async (): Promise<void> => {
        await shellProvider.open();
        await client.approvePendingTrust();
    };

    const requestProjectTrust = async (): Promise<void> => {
        await shellProvider.open();
        await client.requestProjectTrust();
    };

    const runHealthCheck = async (): Promise<void> => {
        const health = await client.runHealthCheck();
        await openJsonDocument(health, 'wizard-runtime-health.json');
    };

    const exportSnapshot = async (): Promise<void> => {
        const payload = await client.exportInspectPayload();
        await openJsonDocument(payload, 'wizard-runtime-inspect.json');
    };

    const retired = async (command: string): Promise<void> => {
        await shellProvider.open();
        await vscode.window.showWarningMessage(
            `The legacy "${command}" workflow is retired. Use the in-editor Wizard runtime shell for normal orchestration and recovery work. Reach for the standalone app only when you intentionally want a separate window.`,
        );
    };

    context.subscriptions.push(
        output,
        client,
        treeProvider,
        shellProvider,
        { dispose: () => refreshTimer && clearInterval(refreshTimer) },
        vscode.window.createTreeView('wizard-erasmus.teams', {
            treeDataProvider: treeProvider,
            showCollapseAll: false,
        }),
        vscode.window.registerWebviewViewProvider(TEAM_APP_SHELL_VIEW_ID, shellProvider),
        vscode.workspace.onDidChangeConfiguration(async (event) => {
            if (event.affectsConfiguration('wizard-erasmus') || event.affectsConfiguration('python.defaultInterpreterPath')) {
                scheduleAutoRefresh();
                await client.reconfigure();
                treeProvider?.refresh();
            }
        }),

        registerCommand('wizard-erasmus.openMainView', async () => {
            await shellProvider.open();
            await client.refresh({ autoLaunch: false });
        }),
        registerCommand('wizard-erasmus.openAutomationPanel', async () => {
            await shellProvider.open();
            await client.refresh({ autoLaunch: false });
        }),
        registerCommand('wizard-erasmus.launchRuntime', launchRuntimeShell),
        registerCommand('wizard-erasmus.launchTeamApp', launchRuntimeShell),
        registerCommand('wizard-erasmus.launchAdditionalInstance', launchSecondaryRuntime),
        registerCommand('wizard-erasmus.attachActiveInstance', async (...args: unknown[]) => {
            await shellProvider.open();
            const instanceId = typeof args[0] === 'string' ? args[0] : undefined;
            await client.attachToActiveInstance(instanceId);
        }),
        registerCommand('wizard-erasmus.closeInstance', async () => {
            await shellProvider.open();
            await client.closeRuntime(true);
        }),
        registerCommand('wizard-erasmus.createTeam', startSession),
        registerCommand('wizard-erasmus.startSession', startSession),
        registerCommand('wizard-erasmus.sendFollowUp', sendFollowUp),
        registerCommand('wizard-erasmus.sendTerminalText', async (...args: unknown[]) =>
            sendTerminalText(args[0], args[1])),
        registerCommand('wizard-erasmus.setSelectedAgentModel', async (...args: unknown[]) =>
            setSelectedAgentModel(args[0], args[1])),
        registerCommand('wizard-erasmus.setStartupProfile', async (...args: unknown[]) =>
            updateStartupProfile(args[0])),
        registerCommand('wizard-erasmus.selectTerminalAgent', async (...args: unknown[]) =>
            selectTerminalAgent(args[0])),
        registerCommand('wizard-erasmus.openAgentTerminal', async (...args: unknown[]) =>
            openAgentTerminal(args[0])),
        registerCommand('wizard-erasmus.openSelectedAgentTerminal', async () =>
            openAgentTerminal()),
        registerCommand('wizard-erasmus.toggleTerminalTrace', async (...args: unknown[]) =>
            setTerminalTraceVisible(args[0])),
        registerCommand('wizard-erasmus.forceOversight', async () =>
            invokeRuntimeAction('force_oversight')),
        registerCommand('wizard-erasmus.runRuntimeHealthSweep', async () =>
            invokeRuntimeAction('health_check')),
        registerCommand('wizard-erasmus.resumePendingAgents', async () =>
            invokeRuntimeAction('resume_pending_agents')),
        registerCommand('wizard-erasmus.interruptSelectedAgent', async (...args: unknown[]) =>
            invokeRuntimeAction('interrupt_selected_agent', args[0])),
        registerCommand('wizard-erasmus.useSelectedAgentDefault', async (...args: unknown[]) =>
            invokeRuntimeAction('agent_use_default', args[0])),
        registerCommand('wizard-erasmus.forceSelectedAgentCodex', async (...args: unknown[]) =>
            invokeRuntimeAction('agent_force_codex', args[0])),
        registerCommand('wizard-erasmus.forceSelectedAgentClaude', async (...args: unknown[]) =>
            invokeRuntimeAction('agent_force_claude', args[0])),
        registerCommand('wizard-erasmus.forceSelectedAgentClaudeCode', async (...args: unknown[]) =>
            invokeRuntimeAction('agent_force_claude_code', args[0])),
        registerCommand('wizard-erasmus.restoreLatestSession', async () =>
            invokeRuntimeAction('restore_latest_session')),
        registerCommand('wizard-erasmus.flushRuntimeSnapshot', async () =>
            invokeRuntimeAction('flush_snapshot')),
        registerCommand('wizard-erasmus.startSessionWithPrompt', async (...args: unknown[]) => startSession(args[0])),
        registerCommand('wizard-erasmus.sendFollowUpWithPrompt', async (...args: unknown[]) => sendFollowUp(args[0])),
        registerCommand('wizard-erasmus.beginSessionWithPrompt', async (...args: unknown[]) => {
            const prompt = resolvePromptArgument(args[0]);
            if (!prompt) {
                throw new Error('beginSessionWithPrompt requires a prompt string.');
            }
            await shellProvider.open();
            return beginBackgroundAction('start-session', client.submitInitialPrompt(prompt), { prompt });
        }),
        registerCommand('wizard-erasmus.beginFollowUpWithPrompt', async (...args: unknown[]) => {
            const prompt = resolvePromptArgument(args[0]);
            if (!prompt) {
                throw new Error('beginFollowUpWithPrompt requires a prompt string.');
            }
            await shellProvider.open();
            return beginBackgroundAction('send-follow-up', client.submitFollowUp(prompt), { prompt });
        }),
        registerCommand('wizard-erasmus.restoreSession', async () => restoreSession()),
        registerCommand('wizard-erasmus.restoreSessionFromEntry', async (...args: unknown[]) =>
            restoreSession(typeof args[0] === 'string' ? args[0] : undefined)),
        registerCommand('wizard-erasmus.approveProjectTrust', approveProjectTrust),
        registerCommand('wizard-erasmus.requestProjectTrust', requestProjectTrust),
        registerCommand('wizard-erasmus.refreshTeams', async () => client.refresh({ autoLaunch: false })),
        registerCommand('wizard-erasmus.showAllAgents', async () => setAgentTreeFilter('all')),
        registerCommand('wizard-erasmus.showActiveAgents', async () => setAgentTreeFilter('active')),
        registerCommand('wizard-erasmus.showAttentionAgents', async () => setAgentTreeFilter('attention')),
        registerCommand('wizard-erasmus.inspectState', async () => client.exportInspectPayload()),
        registerCommand('wizard-erasmus.inspectShellPresentation', async () => {
            await shellProvider.open();
            await client.refresh({ autoLaunch: false });
            const providerSnapshot = (shellProvider as unknown as {
                inspectPresentation?: () => Record<string, unknown>;
            }).inspectPresentation?.() || {
                viewResolved: false,
                renderedHtmlLength: 0,
            };
            return {
                ...providerSnapshot,
                presentation: describeTeamAppShellPresentation(client.getState()),
            };
        }),
        registerCommand('wizard-erasmus.inspectAgentTerminal', async (...args: unknown[]) =>
            client.inspectAgentTerminal(typeof args[0] === 'string' ? args[0] : undefined)),
        registerCommand('wizard-erasmus.inspectSessionTree', async () => {
            await client.refresh({ autoLaunch: false });
            return treeProvider && typeof (treeProvider as { inspectSnapshot?: () => Record<string, unknown> }).inspectSnapshot === 'function'
                ? (treeProvider as { inspectSnapshot: () => Record<string, unknown> }).inspectSnapshot()
                : { rootItems: [], session: null, activeInstances: [], agents: [], restores: [] };
        }),
        registerCommand('wizard-erasmus.getShellState', async () => {
            await client.refresh({ autoLaunch: false });
            return client.getState();
        }),
        registerCommand('wizard-erasmus.focusAgent', async (candidate?: unknown) => {
            const agentId = resolveAgentId(candidate);
            if (!agentId) {
                throw new Error('Select an agent from the session tree first.');
            }
            await shellProvider.open();
            await client.selectAgent(agentId, true);
        }),
        registerCommand('wizard-erasmus.runHealthCheck', runHealthCheck),
        registerCommand('wizard-erasmus.exportTeamSnapshot', exportSnapshot),
        registerCommand('wizard-erasmus.selfTest', runHealthCheck),
        ...LEGACY_RETIRED_COMMANDS.map((command) => registerCommand(command, async () => retired(command))),
    );

    void client.refresh({ autoLaunch: false });
}

export function deactivate() {
    treeProvider?.dispose();
    treeProvider = undefined;
}

export function describeResolvedRuntime(context: vscode.ExtensionContext): TeamAppResolvedRuntime {
    return resolveTeamAppRuntime(context);
}
