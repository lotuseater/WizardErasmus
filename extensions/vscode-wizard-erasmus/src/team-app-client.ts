import * as fs from 'fs';
import * as path from 'path';
import * as vscode from 'vscode';

import { AgentOutputPanel, AgentTerminalSession, AgentTerminalSnapshot } from './agent-output-panel';
import { disconnectedShellState, shellStateFromInspect, withActiveInstances } from './team-app-shell-state';
import {
    activeBeaconPath,
    makeAutomationPrefix,
} from './team-app-resolver';
import {
    EMPTY_SHELL_STATE,
    TeamAppActiveInstance,
    TeamAppInspectResponse,
    TeamAppShellState,
    TeamAppStartupProfileUpdate,
    TeamAppStoredConnection,
} from './team-app-types';
import {
    FileTeamAppTransport,
    TeamAppAutomationResponseEnvelope,
    TeamAppTransport,
} from './team-app-transport';
import {
    FileTeamAppRuntimeHost,
    TeamAppRuntimeHost,
} from './team-app-runtime-host';
import { flattenAgentTree } from './team-app-shell-metrics';
import { WizardShellClient } from './wizard-shell-client';

const ACTIVE_CONNECTION_KEY = 'wizard-erasmus.teamApp.activeConnection';
const DEFAULT_TIMEOUT_MS = 10_000;
const STARTUP_TIMEOUT_MS = 20_000;
const POLL_INTERVAL_MS = 200;

function delay(ms: number): Promise<void> {
    return new Promise((resolve) => setTimeout(resolve, ms));
}

function errorMessage(error: unknown): string {
    if (error instanceof Error) {
        return error.message;
    }
    return String(error);
}

function isMissingInstanceError(error: unknown): boolean {
    const message = errorMessage(error).toLowerCase();
    return message.includes('instance not found')
        || message.includes('target instance_id not found')
        || message.includes('target instance not found');
}

function instanceIdFromResponse(response: TeamAppAutomationResponseEnvelope): string | undefined {
    return typeof response.instance_id === 'string'
        ? response.instance_id
        : typeof response.session_id === 'string'
            ? response.session_id
            : undefined;
}

function startupProfilePayload(update: TeamAppStartupProfileUpdate): Record<string, unknown> {
    const payload: Record<string, unknown> = {};
    if (typeof update.teamMode === 'string') {
        payload.team_mode = update.teamMode;
    }
    if (typeof update.launcherPreset === 'string') {
        payload.launcher_preset = update.launcherPreset;
    }
    if (typeof update.fenrusLauncherSelection === 'string') {
        payload.fenrus_launcher = update.fenrusLauncherSelection;
    }
    if (typeof update.dangerousMode === 'boolean') {
        payload.dangerous_mode = update.dangerousMode;
    }
    if (typeof update.command === 'string') {
        payload.command = update.command;
    }
    if (typeof update.model === 'string') {
        payload.model = update.model;
    }
    if (typeof update.reasoningEffort === 'string') {
        payload.reasoning_effort = update.reasoningEffort;
    }
    return payload;
}

function relaySnapshotFromState(state: TeamAppShellState): AgentTerminalSnapshot {
    const agentId = state.selectedTerminalAgentId || state.selectedAgentId || '';
    const selectedNode = flattenAgentTree(state.agents).find((agent) => agent.id === agentId);
    const selectedDetails = state.selectedAgentDetails?.agentId === agentId
        ? state.selectedAgentDetails
        : undefined;
    const title = selectedDetails?.title || selectedNode?.title || agentId || 'Agent Terminal';
    const status = selectedDetails?.status || selectedNode?.status || state.phase || 'idle';
    const output = state.terminalBody || '';
    return {
        agentId,
        title,
        role: '',
        subtask: selectedDetails?.assignment || selectedNode?.assignment || '',
        mode: 'relay',
        modeLabel: 'Relay transcript',
        tone: new Set(['blocked', 'error', 'failed']).has(status.trim().toLowerCase())
            ? 'attention'
            : new Set(['assigned', 'planning', 'reviewing', 'waiting']).has(status.trim().toLowerCase())
                ? 'watch'
                : output.trim()
                    ? 'healthy'
                    : 'idle',
        status,
        statusDetail: selectedDetails?.statusReason || selectedNode?.statusReason || '',
        provider: selectedDetails?.provider || selectedNode?.provider || '',
        backend: selectedDetails?.backend || selectedNode?.backend || '',
        cwd: '',
        launchCommand: '',
        traceVisible: state.terminalShowLowSignal,
        traceLabel: state.terminalShowLowSignal ? 'Trace shown' : 'Trace filtered',
        output,
        lineCount: output.trim() ? output.split(/\r?\n/).length : 0,
        canSendInput: Boolean(agentId),
        canStop: false,
        canRestart: false,
        canRefresh: true,
        canToggleTrace: true,
        relayHint: 'This terminal is backed by the Team App automation contract, so input is relayed and restart/stop stay disabled here.',
        emptyText: agentId
            ? 'No relay transcript has been captured for this agent yet.'
            : 'Select an agent terminal before opening the Agent Terminal panel.',
    };
}

export class TeamAppClient implements WizardShellClient {
    private readonly stateEmitter = new vscode.EventEmitter<TeamAppShellState>();
    private currentState: TeamAppShellState = { ...EMPTY_SHELL_STATE };
    private connection: TeamAppStoredConnection | undefined;
    private lastSeq = 0;

    constructor(
        private readonly context: vscode.ExtensionContext,
        private readonly output: vscode.OutputChannel,
        private readonly transport: TeamAppTransport = new FileTeamAppTransport(),
        private readonly runtimeHost: TeamAppRuntimeHost = new FileTeamAppRuntimeHost(context),
    ) {}

    readonly onDidChangeState = this.stateEmitter.event;

    dispose(): void {
        this.stateEmitter.dispose();
    }

    getState(): TeamAppShellState {
        return this.currentState;
    }

    private tryResolveRuntime() {
        try {
            return this.runtimeHost.resolveRuntime();
        } catch {
            return undefined;
        }
    }

    private updateState(next: TeamAppShellState): TeamAppShellState {
        this.currentState = next;
        this.stateEmitter.fire(next);
        return next;
    }

    private async rememberConnection(): Promise<void> {
        await this.context.workspaceState.update(ACTIVE_CONNECTION_KEY, this.connection ?? null);
    }

    private async clearConnection(): Promise<void> {
        this.connection = undefined;
        this.lastSeq = 0;
        await this.context.workspaceState.update(ACTIVE_CONNECTION_KEY, null);
    }

    private async restoreSavedConnection(): Promise<TeamAppStoredConnection | undefined> {
        const saved = this.context.workspaceState.get<TeamAppStoredConnection | null>(ACTIVE_CONNECTION_KEY, null);
        if (!saved) {
            return undefined;
        }
        if (!fs.existsSync(saved.cmdPath) || !fs.existsSync(path.dirname(saved.cmdPath))) {
            await this.context.workspaceState.update(ACTIVE_CONNECTION_KEY, null);
            return undefined;
        }
        this.connection = {
            ...saved,
            runtimeMode: saved.runtimeMode || 'console',
            runtimePath: saved.runtimePath || '',
        };
        this.lastSeq = await this.transport.maxKnownSeq(saved);
        return saved;
    }

    private async attachFromBeacon(): Promise<TeamAppStoredConnection | undefined> {
        const resolvedRuntime = this.tryResolveRuntime();

        const entries = this.listActiveInstances()
            .filter((entry) => fs.existsSync(entry.cmd_path) && fs.existsSync(path.dirname(entry.cmd_path)))
            .sort((left, right) => (right.heartbeat_ts || 0) - (left.heartbeat_ts || 0));

        if (entries.length === 0) {
            return undefined;
        }

        const entry = entries[0];
        this.connection = {
            automationPrefix: entry.automation_prefix,
            rootDir: path.dirname(entry.artifact_dir),
            artifactDir: entry.artifact_dir,
            runArtifactDir: entry.run_artifact_dir,
            sharedRunArtifactRoot: path.dirname(entry.run_artifact_dir),
            cmdPath: entry.cmd_path,
            respPath: entry.resp_path,
            eventsPath: entry.events_path,
            repoRoot: resolvedRuntime?.repoRoot || this.currentState.repoRoot || '',
            runtimeMode: entry.runtime_mode || resolvedRuntime?.mode || 'console',
            runtimePath: resolvedRuntime?.executablePath || '',
            pid: entry.pid || undefined,
            instanceId: entry.instance_id || entry.session_id || undefined,
        };
        this.lastSeq = await this.transport.maxKnownSeq(this.connection);
        await this.rememberConnection();
        return this.connection;
    }

    private async ensureConnection(autoLaunch: boolean): Promise<TeamAppStoredConnection | undefined> {
        if (this.connection && fs.existsSync(this.connection.cmdPath) && fs.existsSync(path.dirname(this.connection.cmdPath))) {
            return this.connection;
        }
        if (await this.restoreSavedConnection()) {
            return this.connection;
        }
        if (await this.attachFromBeacon()) {
            return this.connection;
        }
        if (!autoLaunch) {
            return undefined;
        }
        return this.launchRuntime();
    }

    private async waitForActiveInstance(match: {
        instanceId?: string;
        pid?: number;
        excludePid?: number;
    }): Promise<TeamAppActiveInstance> {
        const deadline = Date.now() + STARTUP_TIMEOUT_MS;
        while (Date.now() < deadline) {
            const entries = this.listActiveInstances();
            const direct = entries.find((entry) => {
                if (match.pid && entry.pid === match.pid) {
                    return true;
                }
                if (match.instanceId && (entry.instance_id === match.instanceId || entry.session_id === match.instanceId)) {
                    return true;
                }
                return false;
            });
            if (direct) {
                return direct;
            }
            if (!match.pid && !match.instanceId) {
                const fallback = entries.find((entry) => entry.pid !== match.excludePid);
                if (fallback) {
                    return fallback;
                }
            }
            await delay(POLL_INTERVAL_MS);
        }
        throw new Error('Timed out waiting for the launched Wizard runtime instance to appear in the active-instance beacon.');
    }

    private async launchStandaloneSession(prompt: string): Promise<TeamAppShellState> {
        const bootstrap = await this.ensureConnection(true);
        const bootstrapPid = bootstrap?.pid;
        const launch = await this.request('launch_instance', {
            startup_task: prompt,
        }, STARTUP_TIMEOUT_MS, true);
        const launched = await this.waitForActiveInstance({
            pid: typeof launch.pid === 'number' ? launch.pid : undefined,
            instanceId: instanceIdFromResponse(launch),
            excludePid: bootstrapPid,
        });
        return this.attachToActiveInstance(launched.instance_id || launched.session_id);
    }

    async launchRuntime(): Promise<TeamAppStoredConnection> {
        this.connection = await this.runtimeHost.launchRuntime();
        this.lastSeq = 0;
        await this.rememberConnection();
        this.output.appendLine(
            `[wizard-erasmus] launched ${this.connection.runtimeMode} Wizard runtime at ${this.connection.runtimePath}`,
        );
        await this.waitUntilReady();
        return this.connection;
    }

    async launchInstance(target?: string): Promise<TeamAppAutomationResponseEnvelope> {
        const runtime = this.tryResolveRuntime();
        const currentMode = this.connection?.runtimeMode || runtime?.mode;
        if (currentMode === 'console' && !target) {
            const launched = await this.launchRuntime();
            return {
                status: 'ok',
                launched_runtime: true,
                instance_id: launched.instanceId,
                pid: launched.pid,
            };
        }
        return this.request('launch_instance', {
            target,
            automation_prefix: makeAutomationPrefix('child'),
        }, STARTUP_TIMEOUT_MS, true);
    }

    async closeInstance(force = false): Promise<TeamAppAutomationResponseEnvelope> {
        return this.request('close_instance', { force }, DEFAULT_TIMEOUT_MS, false);
    }

    listActiveInstances(): TeamAppActiveInstance[] {
        return this.runtimeHost.listActiveInstances();
    }

    async attachToActiveInstance(instanceId?: string): Promise<TeamAppShellState> {
        const entries = this.listActiveInstances();
        const target = instanceId
            ? entries.find((entry) => entry.instance_id === instanceId || entry.session_id === instanceId)
            : entries[0];
        if (!target) {
            throw new Error('No active Wizard runtime instances are available to attach.');
        }

        const resolvedRuntime = this.tryResolveRuntime();

        this.connection = {
            automationPrefix: target.automation_prefix,
            rootDir: path.dirname(target.artifact_dir),
            artifactDir: target.artifact_dir,
            runArtifactDir: target.run_artifact_dir,
            sharedRunArtifactRoot: path.dirname(target.run_artifact_dir),
            cmdPath: target.cmd_path,
            respPath: target.resp_path,
            eventsPath: target.events_path,
            repoRoot: resolvedRuntime?.repoRoot || this.currentState.repoRoot || '',
            runtimeMode: resolvedRuntime?.mode
                || (this.currentState.runtimeMode === 'console' ? 'console' : 'standalone'),
            runtimePath: resolvedRuntime?.executablePath || this.currentState.runtimePath,
            pid: target.pid || undefined,
            instanceId: target.instance_id || target.session_id || undefined,
        };
        this.lastSeq = await this.transport.maxKnownSeq(this.connection);
        await this.rememberConnection();
        return this.refresh({ autoLaunch: false });
    }

    async closeRuntime(force = false): Promise<TeamAppShellState> {
        try {
            await this.closeInstance(force);
        } catch (error) {
            this.output.appendLine(`[wizard-erasmus] close_instance failed: ${errorMessage(error)}`);
        }
        await this.clearConnection();
        const runtime = this.tryResolveRuntime();
        return this.updateState(withActiveInstances(
            disconnectedShellState(
                runtime?.repoRoot || this.currentState.repoRoot,
                runtime?.mode || 'unresolved',
                runtime?.executablePath || '',
                'The Wizard runtime is disconnected. Launch a new runtime or attach to an active instance.',
            ),
            this.listActiveInstances(),
        ));
    }

    async refresh(options: { autoLaunch?: boolean } = {}): Promise<TeamAppShellState> {
        const autoLaunch = options.autoLaunch ?? false;
        const activeInstances = this.listActiveInstances();
        const connection = await this.ensureConnection(autoLaunch);
        if (!connection) {
            const runtime = this.tryResolveRuntime();
            return this.updateState(withActiveInstances(
                disconnectedShellState(
                    runtime?.repoRoot || this.currentState.repoRoot,
                    runtime?.mode || 'unresolved',
                    runtime?.executablePath || '',
                    'Launch the Wizard runtime from the shell view to start a new session, or attach to a running instance.',
                ),
                activeInstances,
            ));
        }

        try {
            const inspect = await this.request('inspect', {
                include_chat: true,
                include_summary: true,
                include_terminals: true,
            }, STARTUP_TIMEOUT_MS, false) as TeamAppInspectResponse;
            const next = withActiveInstances(shellStateFromInspect(connection, inspect), activeInstances);
            return this.updateState(next);
        } catch (error) {
            const fallback = withActiveInstances(disconnectedShellState(
                connection.repoRoot,
                connection.runtimeMode,
                connection.runtimePath,
                'The Wizard runtime did not respond to inspect. You can relaunch it from the shell view.',
            ), activeInstances);
            fallback.lastError = errorMessage(error);
            return this.updateState(fallback);
        }
    }

    async submitInitialPrompt(prompt: string): Promise<TeamAppShellState> {
        const current = await this.refresh({ autoLaunch: true });
        if (!current.connected) {
            const runtime = this.tryResolveRuntime();
            if (runtime?.mode === 'standalone') {
                return this.launchStandaloneSession(prompt);
            }
        }
        const instanceId = this.activeInstanceId(current);
        await this.request('submit_initial_prompt', {
            instance_id: instanceId,
            prompt,
        }, STARTUP_TIMEOUT_MS, false);
        return this.refresh({ autoLaunch: false });
    }

    async submitFollowUp(prompt: string): Promise<TeamAppShellState> {
        const current = await this.refresh({ autoLaunch: true });
        const instanceId = this.activeInstanceId(current);
        await this.request('submit_follow_up', {
            instance_id: instanceId,
            prompt,
        }, STARTUP_TIMEOUT_MS, false);
        return this.refresh({ autoLaunch: false });
    }

    async restoreSession(statePath: string): Promise<TeamAppShellState> {
        await this.request('restore_session', { path: statePath }, STARTUP_TIMEOUT_MS, true);
        return this.refresh({ autoLaunch: false });
    }

    async selectAgent(agentId: string, switchToTerminal = true): Promise<TeamAppShellState> {
        await this.request('select_agent', {
            agent_id: agentId,
            switch_to_terminal: switchToTerminal,
        }, DEFAULT_TIMEOUT_MS, true);
        return this.refresh({ autoLaunch: false });
    }

    async selectTerminalAgent(agentId: string): Promise<TeamAppShellState> {
        return this.selectAgent(agentId, true);
    }

    async sendTerminalText(text: string, agentId?: string): Promise<TeamAppShellState> {
        await this.request('send_terminal', {
            agent_id: agentId,
            text,
        }, DEFAULT_TIMEOUT_MS, false);
        return this.refresh({ autoLaunch: false });
    }

    async openAgentTerminal(agentId?: string): Promise<TeamAppShellState> {
        const targetId = agentId || this.getState().selectedTerminalAgentId || this.getState().selectedAgentId;
        if (!targetId) {
            throw new Error('Select an agent before opening the Agent Terminal.');
        }
        await this.selectTerminalAgent(targetId);
        AgentOutputPanel.openShared(this.context, this, (state) => {
            const snapshot = relaySnapshotFromState(state);
            return {
                key: `relay:${snapshot.agentId}:${snapshot.traceVisible ? 'trace' : 'filtered'}`,
                snapshot,
                sendInput: async (text: string) => {
                    await this.sendTerminalText(text, snapshot.agentId);
                },
                refresh: async () => {
                    await this.refresh({ autoLaunch: false });
                },
                toggleTrace: async (enabled: boolean) => {
                    await this.setTerminalLowSignal(enabled);
                },
            } satisfies AgentTerminalSession;
        });
        return this.getState();
    }

    async inspectAgentTerminal(_agentId?: string): Promise<Record<string, unknown>> {
        return AgentOutputPanel.inspect();
    }

    async setAgentModelOverride(model: string, agentId?: string): Promise<TeamAppShellState> {
        await this.request('set_agent_model_override', {
            agent_id: agentId,
            model,
        }, DEFAULT_TIMEOUT_MS, false);
        return this.refresh({ autoLaunch: false });
    }

    async setTerminalLowSignal(enabled: boolean): Promise<TeamAppShellState> {
        await this.request('set_terminal_low_signal', {
            enabled,
        }, DEFAULT_TIMEOUT_MS, false);
        return this.refresh({ autoLaunch: false });
    }

    async setStartupProfile(update: TeamAppStartupProfileUpdate): Promise<TeamAppShellState> {
        await this.request('set_startup_profile', startupProfilePayload(update), DEFAULT_TIMEOUT_MS, false);
        return this.refresh({ autoLaunch: false });
    }

    async approvePendingTrust(): Promise<TeamAppShellState> {
        const current = await this.refresh({ autoLaunch: false });
        if (current.trustStatus !== 'prompt_required') {
            throw new Error('No pending project-trust approval is active in the current Wizard runtime.');
        }
        await this.request('answer_trust_prompt', {
            approved: true,
        }, DEFAULT_TIMEOUT_MS, false);
        return this.refresh({ autoLaunch: false });
    }

    async requestProjectTrust(): Promise<TeamAppShellState> {
        const current = await this.refresh({ autoLaunch: false });
        const cwd = current.pendingTrustProject || current.repoRoot;
        if (!cwd) {
            throw new Error('The Wizard runtime did not report a project path for trust approval.');
        }
        await this.request('request_project_trust', {
            cwd,
        }, DEFAULT_TIMEOUT_MS, false);
        return this.refresh({ autoLaunch: false });
    }

    async invokeRuntimeAction(action: string, timeoutMs = DEFAULT_TIMEOUT_MS): Promise<TeamAppShellState> {
        const current = await this.refresh({ autoLaunch: true });
        const instanceId = this.activeInstanceId(current);
        await this.request('ui_invoke', {
            instance_id: instanceId,
            action,
        }, timeoutMs, false);
        return this.refresh({ autoLaunch: false });
    }

    async exportInspectPayload(): Promise<Record<string, unknown>> {
        const state = await this.refresh({ autoLaunch: false });
        return {
            state,
            inspect: state.rawInspect || {},
            snapshot: state.rawSnapshot || {},
        };
    }

    async runHealthCheck(): Promise<Record<string, unknown>> {
        const runtime = (() => {
            try {
                return this.runtimeHost.resolveRuntime();
            } catch (error) {
                return { error: errorMessage(error) };
            }
        })();
        const state = await this.refresh({ autoLaunch: false });
        return {
            state,
            runtime,
            activeBeaconPath: activeBeaconPath(),
            activeInstances: this.listActiveInstances(),
            storedConnection: this.connection || null,
        };
    }

    async reconfigure(): Promise<void> {
        await this.clearConnection();
        await this.refresh({ autoLaunch: false });
    }

    private activeInstanceId(state: TeamAppShellState): string {
        const rawSnapshot = state.rawSnapshot || {};
        const direct = typeof rawSnapshot.instance_id === 'string'
            ? rawSnapshot.instance_id
            : typeof rawSnapshot.session_id === 'string'
                ? rawSnapshot.session_id
                : this.connection?.instanceId;
        if (direct && state.activeInstances.some((entry) => entry.instance_id === direct || entry.session_id === direct)) {
            return direct;
        }
        if (state.activeInstances.length === 1) {
            return state.activeInstances[0].instance_id || state.activeInstances[0].session_id;
        }
        if (!direct) {
            throw new Error('No Wizard runtime instance is connected yet.');
        }
        return direct;
    }

    private async handleMissingInstance(command: string, originalError: unknown): Promise<never> {
        this.output.appendLine(
            `[wizard-erasmus] ${command} targeted a missing instance; disconnecting stale attachment: ${errorMessage(originalError)}`,
        );
        await this.clearConnection();
        const runtime = this.tryResolveRuntime();
        const activeInstances = this.listActiveInstances();
        this.updateState(withActiveInstances(
            disconnectedShellState(
                runtime?.repoRoot || this.currentState.repoRoot,
                runtime?.mode || 'unresolved',
                runtime?.executablePath || '',
                activeInstances.length > 0
                    ? 'The previously connected Wizard session is gone. Attach one of the remaining live sessions below, or start a new one.'
                    : 'The previously connected Wizard session is gone. Start a new Wizard session or runtime to continue.',
            ),
            activeInstances,
        ));
        throw new Error(
            activeInstances.length > 0
                ? 'The selected Wizard session is no longer available. The extension refreshed the live session list. Attach a live session and retry the action if needed.'
                : 'The selected Wizard session is no longer available. The extension disconnected from the stale run. Start a new session and retry the action if needed.',
        );
    }

    private async waitUntilReady(): Promise<void> {
        const deadline = Date.now() + STARTUP_TIMEOUT_MS;
        let lastError = 'runtime did not answer snapshot';
        while (Date.now() < deadline) {
            try {
                const response = await this.request('snapshot', {}, 1_000, false);
                if (response.status === 'ok') {
                    this.connection = {
                        ...this.connection!,
                        instanceId: instanceIdFromResponse(response) || this.connection?.instanceId,
                    };
                    await this.rememberConnection();
                    return;
                }
            } catch (error) {
                lastError = errorMessage(error);
                await delay(POLL_INTERVAL_MS);
            }
        }
        throw new Error(`Wizard runtime never became automation-ready: ${lastError}`);
    }

    private async request(
        cmd: string,
        payload: Record<string, unknown>,
        timeoutMs: number,
        autoLaunch: boolean,
    ): Promise<TeamAppAutomationResponseEnvelope> {
        const connection = await this.ensureConnection(autoLaunch);
        if (!connection) {
            throw new Error('No Wizard runtime is available.');
        }

        const execute = async (): Promise<TeamAppAutomationResponseEnvelope> => {
            this.lastSeq = Math.max(this.lastSeq, await this.transport.maxKnownSeq(connection));
            const seq = this.lastSeq + 1;
            this.lastSeq = seq;
            const requestPayload = { seq, cmd, ...payload };
            const response = await this.transport.sendRequest(connection, requestPayload, timeoutMs);
            if (typeof response.instance_id === 'string' || typeof response.session_id === 'string') {
                connection.instanceId = instanceIdFromResponse(response);
                await this.rememberConnection();
            }
            if (response.status === 'error' || response.status === 'blocked') {
                throw new Error(response.error?.message || response.msg || `${cmd} failed`);
            }
            return response;
        };

        try {
            return await execute();
        } catch (error) {
            if (isMissingInstanceError(error)) {
                await this.handleMissingInstance(cmd, error);
            }
            if (!autoLaunch) {
                throw error;
            }
            this.output.appendLine(`[wizard-erasmus] ${cmd} failed against current runtime, relaunching: ${errorMessage(error)}`);
            await this.clearConnection();
            await this.launchRuntime();
            return execute();
        }
    }
}
