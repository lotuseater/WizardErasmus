import * as fs from 'fs';
import * as fsp from 'fs/promises';
import * as path from 'path';
import * as vscode from 'vscode';
import { spawn } from 'child_process';

import { disconnectedShellState, shellStateFromInspect, withActiveInstances } from './team-app-shell-state';
import {
    activeBeaconPath,
    buildAutomationPaths,
    filterActiveInstancesForArtifactRoot,
    loadTeamAppSettings,
    makeAutomationPrefix,
    readActiveInstances,
    resolveTeamAppRuntime,
} from './team-app-resolver';
import {
    EMPTY_SHELL_STATE,
    TeamAppActiveInstance,
    TeamAppInspectResponse,
    TeamAppShellState,
    TeamAppStoredConnection,
} from './team-app-types';

const ACTIVE_CONNECTION_KEY = 'wizard-erasmus.teamApp.activeConnection';
const DEFAULT_TIMEOUT_MS = 10_000;
const STARTUP_TIMEOUT_MS = 20_000;
const POLL_INTERVAL_MS = 200;

interface AutomationResponseEnvelope {
    seq?: number;
    status?: string;
    error?: {
        code?: string;
        message?: string;
    };
    msg?: string;
    [key: string]: unknown;
}

export interface TeamAppStartupProfileUpdate {
    teamMode?: string;
    launcherPreset?: string;
    fenrusLauncherSelection?: string;
    dangerousMode?: boolean;
    command?: string;
    model?: string;
    reasoningEffort?: string;
}

function delay(ms: number): Promise<void> {
    return new Promise((resolve) => setTimeout(resolve, ms));
}

function errorMessage(error: unknown): string {
    if (error instanceof Error) {
        return error.message;
    }
    return String(error);
}

function instanceIdFromResponse(response: AutomationResponseEnvelope): string | undefined {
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

function artifactRootOverride(context: vscode.ExtensionContext): string | undefined {
    try {
        return resolveTeamAppRuntime(context).artifactRoot;
    } catch {
        return loadTeamAppSettings(context).artifactRoot;
    }
}

export class TeamAppClient implements vscode.Disposable {
    private readonly stateEmitter = new vscode.EventEmitter<TeamAppShellState>();
    private currentState: TeamAppShellState = { ...EMPTY_SHELL_STATE };
    private connection: TeamAppStoredConnection | undefined;
    private lastSeq = 0;

    constructor(
        private readonly context: vscode.ExtensionContext,
        private readonly output: vscode.OutputChannel,
    ) {}

    readonly onDidChangeState = this.stateEmitter.event;

    dispose(): void {
        this.stateEmitter.dispose();
    }

    getState(): TeamAppShellState {
        return this.currentState;
    }

    private updateState(next: TeamAppShellState): TeamAppShellState {
        this.currentState = next;
        this.stateEmitter.fire(next);
        return next;
    }

    private async rememberConnection(): Promise<void> {
        await this.context.workspaceState.update(ACTIVE_CONNECTION_KEY, this.connection ?? null);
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
        this.lastSeq = await this.maxKnownSeq(saved.respPath);
        return saved;
    }

    private async attachFromBeacon(): Promise<TeamAppStoredConnection | undefined> {
        const resolvedRuntime = (() => {
            try {
                return resolveTeamAppRuntime(this.context);
            } catch {
                return undefined;
            }
        })();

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
        this.lastSeq = await this.maxKnownSeq(this.connection.respPath);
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

    private async maxKnownSeq(respPath: string): Promise<number> {
        if (!fs.existsSync(respPath)) {
            return 0;
        }
        try {
            const content = await fsp.readFile(respPath, 'utf-8');
            let maxSeq = 0;
            for (const line of content.split(/\r?\n/)) {
                if (!line.trim()) {
                    continue;
                }
                try {
                    const payload = JSON.parse(line) as AutomationResponseEnvelope;
                    if (typeof payload.seq === 'number') {
                        maxSeq = Math.max(maxSeq, payload.seq);
                    }
                } catch {
                    continue;
                }
            }
            return maxSeq;
        } catch {
            return 0;
        }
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
        const runtime = resolveTeamAppRuntime(this.context);
        const automationPrefix = makeAutomationPrefix(runtime.mode);
        const automation = buildAutomationPaths(automationPrefix, runtime.artifactRoot);

        await Promise.all([
            fsp.mkdir(automation.artifactDir, { recursive: true }),
            fsp.mkdir(automation.runArtifactDir, { recursive: true }),
            fsp.mkdir(automation.sharedRunArtifactRoot, { recursive: true }),
        ]);

        const env = {
            ...process.env,
            WIZARD_TEAM_APP_AUTOMATION_PREFIX: automationPrefix,
            WIZARD_TEAM_APP_HEADLESS_PROMPTS: '1',
            WIZARD_TEAM_APP_NO_ACTIVATE: '1',
            WIZARD_TEAM_APP_KEEP_AUTOMATION_ARTIFACTS: '1',
            WIZARD_TEAM_APP_TEMP_DIR: automation.artifactDir,
            WIZARD_TEAM_APP_RUN_ARTIFACT_DIR: automation.runArtifactDir,
            WIZARD_TEAM_APP_RUN_ARTIFACT_ROOT: automation.sharedRunArtifactRoot,
        };

        const child = spawn(runtime.executablePath, [], {
            cwd: runtime.repoRoot,
            env,
            detached: true,
            stdio: 'ignore',
        });
        child.unref();

        this.connection = {
            ...automation,
            repoRoot: runtime.repoRoot,
            runtimeMode: runtime.mode,
            runtimePath: runtime.executablePath,
            pid: child.pid,
        };
        this.lastSeq = 0;
        await this.rememberConnection();
        this.output.appendLine(`[wizard-erasmus] launched ${runtime.mode} Wizard runtime at ${runtime.executablePath}`);
        await this.waitUntilReady();
        return this.connection;
    }

    async launchInstance(target?: string): Promise<AutomationResponseEnvelope> {
        const runtime = (() => {
            try {
                return resolveTeamAppRuntime(this.context);
            } catch {
                return undefined;
            }
        })();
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

    async closeInstance(force = false): Promise<AutomationResponseEnvelope> {
        return this.request('close_instance', { force }, DEFAULT_TIMEOUT_MS, false);
    }

    listActiveInstances(): TeamAppActiveInstance[] {
        return filterActiveInstancesForArtifactRoot(
            readActiveInstances(),
            artifactRootOverride(this.context),
        )
            .sort((left, right) => (right.heartbeat_ts || 0) - (left.heartbeat_ts || 0));
    }

    async attachToActiveInstance(instanceId?: string): Promise<TeamAppShellState> {
        const entries = this.listActiveInstances();
        const target = instanceId
            ? entries.find((entry) => entry.instance_id === instanceId || entry.session_id === instanceId)
            : entries[0];
        if (!target) {
            throw new Error('No active Wizard runtime instances are available to attach.');
        }

        const resolvedRuntime = (() => {
            try {
                return resolveTeamAppRuntime(this.context);
            } catch {
                return undefined;
            }
        })();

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
        this.lastSeq = await this.maxKnownSeq(this.connection.respPath);
        await this.rememberConnection();
        return this.refresh({ autoLaunch: false });
    }

    async closeRuntime(force = false): Promise<TeamAppShellState> {
        try {
            await this.closeInstance(force);
        } catch (error) {
            this.output.appendLine(`[wizard-erasmus] close_instance failed: ${errorMessage(error)}`);
        }
        this.connection = undefined;
        await this.context.workspaceState.update(ACTIVE_CONNECTION_KEY, null);
        const runtime = (() => {
            try {
                return resolveTeamAppRuntime(this.context);
            } catch {
                return undefined;
            }
        })();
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
            const runtime = (() => {
                try {
                    return resolveTeamAppRuntime(this.context);
                } catch {
                    return undefined;
                }
            })();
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
            const runtime = (() => {
                try {
                    return resolveTeamAppRuntime(this.context);
                } catch {
                    return undefined;
                }
            })();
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
                return resolveTeamAppRuntime(this.context);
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
        this.connection = undefined;
        await this.context.workspaceState.update(ACTIVE_CONNECTION_KEY, null);
        await this.refresh({ autoLaunch: false });
    }

    private activeInstanceId(state: TeamAppShellState): string {
        const rawSnapshot = state.rawSnapshot || {};
        const direct = typeof rawSnapshot.instance_id === 'string'
            ? rawSnapshot.instance_id
            : typeof rawSnapshot.session_id === 'string'
                ? rawSnapshot.session_id
                : this.connection?.instanceId;
        if (!direct) {
            throw new Error('No Wizard runtime instance is connected yet.');
        }
        return direct;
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
    ): Promise<AutomationResponseEnvelope> {
        const connection = await this.ensureConnection(autoLaunch);
        if (!connection) {
            throw new Error('No Wizard runtime is available.');
        }

        const execute = async (): Promise<AutomationResponseEnvelope> => {
            this.lastSeq = Math.max(this.lastSeq, await this.maxKnownSeq(connection.respPath));
            const seq = this.lastSeq + 1;
            this.lastSeq = seq;
            const requestPayload = { seq, cmd, ...payload };
            const tempPath = `${connection.cmdPath}.tmp`;
            await fsp.mkdir(path.dirname(connection.cmdPath), { recursive: true });
            await fsp.writeFile(tempPath, JSON.stringify(requestPayload), 'utf-8');
            await fsp.rename(tempPath, connection.cmdPath);
            const response = await this.waitForResponse(connection.respPath, seq, timeoutMs);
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
            if (!autoLaunch) {
                throw error;
            }
            this.output.appendLine(`[wizard-erasmus] ${cmd} failed against current runtime, relaunching: ${errorMessage(error)}`);
            this.connection = undefined;
            await this.context.workspaceState.update(ACTIVE_CONNECTION_KEY, null);
            await this.launchRuntime();
            return execute();
        }
    }

    private async waitForResponse(respPath: string, seq: number, timeoutMs: number): Promise<AutomationResponseEnvelope> {
        const deadline = Date.now() + timeoutMs;
        while (Date.now() < deadline) {
            if (fs.existsSync(respPath)) {
                const content = await fsp.readFile(respPath, 'utf-8');
                for (const line of content.split(/\r?\n/)) {
                    if (!line.trim()) {
                        continue;
                    }
                    try {
                        const payload = JSON.parse(line) as AutomationResponseEnvelope;
                        if (payload.seq === seq) {
                            return payload;
                        }
                    } catch {
                        continue;
                    }
                }
            }
            await delay(POLL_INTERVAL_MS);
        }
        throw new Error(`Timed out waiting for Wizard runtime response to seq=${seq}`);
    }
}
