import * as os from 'os';
import * as path from 'path';
import * as vscode from 'vscode';

import { AgentOutputPanel } from './agent-output-panel';
import { AgentProcessRegistry } from './agent-process';
import { CliBridge, PluginState } from './cli-bridge';
import { analyzeClaudeConversationLogs, ClaudeConversationInsights } from './claude-conversation-insights';
import {
    buildFenrusInitialInstruction,
    buildFenrusProtocolText,
    DEFAULT_FENRUS_NAME,
    DEFAULT_FENRUS_ROLE,
} from './fenrus';
import { defaultWizardSearchRoots, findWizardRoot } from './paths';
import { runPythonFunction } from './python-bridge';
import { loadTeamAppSettings } from './team-app-resolver';
import { AgentInfo, buildTeamSnapshot, getAgentId, TeamData, TeamEvent, TeamSnapshot, withRuntimeStatus } from './team-model';
import { buildTeamworkProtocolEntries } from './teamwork-protocol';

interface ExtensionSnapshotPayload {
    teams: TeamData[];
    instances: AgentInfo[];
    events?: TeamEvent[];
}

interface TeamCreateResult {
    status: string;
    team_id: string;
    subtasks: string[];
    protocolContextCount?: number;
    next_steps?: string[];
    auto_decomposition?: {
        domains?: string[];
        complexity?: string;
        recommended_workers?: number;
        needs_sub_teams?: boolean;
        sub_team_suggestion?: string;
        past_similar?: Array<{ title?: string; content?: string }>;
    };
}

export interface TeamCreateOptions {
    workerLaunchCommand?: string;
    fenrusLaunchCommand?: string;
    workerModel?: string;
    workerReasoningEffort?: string;
    dangerousMode?: boolean;
}

export interface EnsureLocalAgentProcessOptions {
    launchCommand?: string;
    prompt?: string;
    model?: string;
    reasoningEffort?: string;
    dangerousMode?: boolean;
    forceRespawn?: boolean;
}

export interface TeamBootstrapWorker {
    instance_id: string;
    project_name?: string;
    subtask?: string;
    role?: string;
    launch_command?: string;
    status?: string;
}

export interface TeamBootstrapResult {
    status: string;
    team_id: string;
    already_bootstrapped?: boolean;
    approved_plan?: string;
    approved_by?: string[];
    workers?: TeamBootstrapWorker[];
    failures?: Array<{ subtask?: string; msg?: string }>;
    fenrus_notified?: boolean;
    team_started?: boolean;
    message?: string;
    msg?: string;
}

export interface FenrusSettings {
    enabled: boolean;
    autoProvisionOnTeamCreate: boolean;
    launchCommand: string;
    projectName: string;
    role: string;
    maxRounds: number;
    maxBulletsPerTurn: number;
}

export interface WizardRuntimeConfig {
    projectRoot: string;
    mcpDir: string;
    pythonPath: string;
    dbPath: string;
    refreshIntervalMs: number;
    fenrus: FenrusSettings;
    claude: {
        enabled: boolean;
        logsPath: string;
    };
    team: TeamBootstrapSettings;
    recovery: RecoverySettings;
}

export interface FenrusAttachResult {
    attached: boolean;
    instanceId?: string;
    message: string;
}

export interface TeamBootstrapSettings {
    workerLaunchCommand: string;
}

export interface HealthCheckResult {
    projectRoot: string;
    mcpDir: string;
    pythonPath: string;
    refreshIntervalMs: number;
    dbPath: string;
    fenrus: {
        enabled: boolean;
        autoProvisionOnTeamCreate: boolean;
        launchCommand: string;
        available: boolean;
    };
    claude: {
        enabled: boolean;
        logsPath: string;
        insights: ClaudeConversationInsights;
    };
    team: TeamBootstrapSettings;
    recovery: RecoverySettings;
    snapshot: TeamSnapshot;
}

export type RecoveryMode = 'manual' | 'autonomous';

export interface RecoverySettings {
    enabled: boolean;
    mode: RecoveryMode;
    notificationTimeoutMs: number;
    staleMinutes: number;
    noProgressRefreshes: number;
    autoReplaceAfterFailedRestart: boolean;
}

export interface RecoveryObservation {
    staleRefreshes: number;
    noProgressRefreshes: number;
    minutesSinceChange: number;
}

export interface RecoverySuggestion {
    action: 'read_output' | 'remind' | 'restart' | 'replace' | 'request_evidence' | 'pause' | 'escalate';
    confidence: number;
    confidence_level: 'high' | 'medium' | 'low';
    severity: 'info' | 'warning' | 'error';
    summary: string;
    reason: string;
    auto_apply: boolean;
    member_status?: string;
    observation?: Record<string, unknown>;
}

const CONFIG_SECTION = 'wizard-erasmus';
const COMMAND_CACHE_TTL_MS = 60 * 1000;
const CLAUDE_INSIGHTS_CACHE_TTL_MS = 5 * 60 * 1000;
const TEAM_CREATE_TIMEOUT_MS = 3 * 60 * 1000;

function firstWorkspaceFolder(): string | undefined {
    return vscode.workspace.workspaceFolders?.[0]?.uri.fsPath;
}

function clampInt(value: number, minimum: number, maximum: number): number {
    return Math.min(maximum, Math.max(minimum, Math.round(value)));
}

function safeDbStem(projectRoot: string): string {
    const stem = path.basename(projectRoot) || 'wizard';
    return stem.replace(/[^a-zA-Z0-9._-]+/g, '-');
}

function parseCommandBinary(command: string): string {
    const trimmed = command.trim();
    if (!trimmed) {
        return '';
    }

    if (trimmed.startsWith('"')) {
        const endQuote = trimmed.indexOf('"', 1);
        return endQuote > 1 ? trimmed.slice(1, endQuote) : trimmed.slice(1);
    }

    const firstSpace = trimmed.search(/\s/);
    return firstSpace === -1 ? trimmed : trimmed.slice(0, firstSpace);
}

interface LocalAgentLaunchSpec {
    cli: string;
    args: string[];
    closeStdinOnStart: boolean;
}

interface ParsedCommandInvocation {
    executable: string;
    args: string[];
}

function fenrusInstanceId(teamId: string): string {
    return `fenrus-${teamId.trim()}`;
}

function parseCommandInvocation(command: string): ParsedCommandInvocation {
    const trimmed = command.trim();
    if (!trimmed) {
        return { executable: '', args: [] };
    }

    const tokens: string[] = [];
    let current = '';
    let quote: '"' | "'" | '' = '';

    for (let index = 0; index < trimmed.length; index += 1) {
        const char = trimmed[index];

        if (quote) {
            if (char === quote) {
                quote = '';
            } else {
                current += char;
            }
            continue;
        }

        if (char === '"' || char === '\'') {
            quote = char;
            continue;
        }

        if (/\s/.test(char)) {
            if (current) {
                tokens.push(current);
                current = '';
            }
            continue;
        }

        current += char;
    }

    if (current) {
        tokens.push(current);
    }

    return {
        executable: tokens[0] || '',
        args: tokens.slice(1),
    };
}

function launcherFamily(command: string): string {
    const parsed = parseCommandInvocation(command);
    const executable = parsed.executable || parseCommandBinary(command);
    const portableBase = executable.replace(/\\/g, '/').split('/').pop() || executable;
    const normalized = portableBase.replace(/\.[^.]+$/, '') || portableBase;
    return normalized.trim().toLowerCase();
}

export function buildLocalAgentLaunchSpec(options: {
    cli: string;
    prompt: string;
    model?: string;
    reasoningEffort?: string;
    dangerousMode?: boolean;
}): LocalAgentLaunchSpec {
    const parsed = parseCommandInvocation(options.cli);
    const cli = parsed.executable || options.cli.trim() || 'codex';
    const binary = launcherFamily(options.cli);
    const model = options.model?.trim() || '';
    const reasoningEffort = options.reasoningEffort?.trim() || '';
    const args: string[] = [...parsed.args];

    if (binary === 'claude') {
        if (options.dangerousMode) {
            args.push('--dangerously-skip-permissions');
        }
        if (model) {
            args.push('--model', model);
        }
        if (reasoningEffort) {
            args.push('--effort', reasoningEffort);
        }
        args.push('-p', options.prompt);
        return { cli, args, closeStdinOnStart: false };
    }

    if (binary === 'codex') {
        if (args[0] !== 'exec') {
            args.push('exec');
        }
        if (options.dangerousMode) {
            args.push('--dangerously-bypass-approvals-and-sandbox');
        }
        if (model) {
            args.push('--model', model);
        }
        if (reasoningEffort) {
            args.push('-c', `model_reasoning_effort="${reasoningEffort}"`);
        }
        args.push(options.prompt);
        return { cli, args, closeStdinOnStart: true };
    }

    if (binary === 'gemini' && model) {
        args.push('--model', model);
    }
    args.push(options.prompt);
    return { cli, args, closeStdinOnStart: false };
}

export class WizardService {
    private readonly commandAvailabilityCache = new Map<string, { value: boolean; checkedAt: number }>();
    private claudeInsightsCache: { key: string; value: ClaudeConversationInsights; checkedAt: number } | undefined;
    private readonly outputChannel: vscode.OutputChannel;
    private cliBridge: CliBridge | undefined;
    readonly processRegistry: AgentProcessRegistry;

    constructor(private readonly context: vscode.ExtensionContext) {
        this.processRegistry = new AgentProcessRegistry();
        this.outputChannel = vscode.window.createOutputChannel('Wizard Erasmus');
        context.subscriptions.push(this.processRegistry, this.outputChannel);
    }

    log(message: string): void {
        this.outputChannel.appendLine(`[${new Date().toISOString()}] ${message}`);
    }

    /** Initialize the CLI bridge for file-based IPC with Claude Code. */
    initCliBridge(handler: CliBridge['handler']): CliBridge {
        const runtime = this.getRuntimeConfig();
        this.cliBridge = new CliBridge(runtime.projectRoot, handler, (msg) => this.log(msg));
        this.context.subscriptions.push(this.cliBridge);
        return this.cliBridge;
    }

    /** Dump current plugin state to .wizard-state.json for Claude Code to read. */
    dumpCliBridgeState(state: PluginState): void {
        if (!this.cliBridge) {
            // Lazy-init with no command handler (state dump only)
            const runtime = this.getRuntimeConfig();
            this.cliBridge = new CliBridge(runtime.projectRoot, async () => ({ status: 'no handler' }), (msg) => this.log(msg));
            this.context.subscriptions.push(this.cliBridge);
        }
        this.cliBridge.dumpState(state);
    }

    clearRuntimeCaches(): void {
        this.commandAvailabilityCache.clear();
        this.claudeInsightsCache = undefined;
    }

    getRuntimeConfig(): WizardRuntimeConfig {
        const config = vscode.workspace.getConfiguration(CONFIG_SECTION);
        const settings = loadTeamAppSettings(this.context);
        const explicitRoot = config.get<string>('projectRoot')?.trim();
        const workspaceFolders = vscode.workspace.workspaceFolders?.map((folder) => folder.uri.fsPath) || [];
        const projectRoot = findWizardRoot(defaultWizardSearchRoots(this.context.extensionPath, workspaceFolders, explicitRoot))
            || path.resolve(this.context.extensionPath, '..', '..');
        const pythonPath = config.get<string>('pythonPath')?.trim()
            || vscode.workspace.getConfiguration('python').get<string>('defaultInterpreterPath')?.trim()
            || process.env.PYTHON
            || 'python';
        const refreshIntervalMs = clampInt(config.get<number>('refreshIntervalSeconds', 15), 3, 300) * 1000;
        const extensionLocalDbRoot = settings.artifactRoot
            ? path.resolve(settings.artifactRoot)
            : this.context.globalStorageUri?.fsPath
                ? this.context.globalStorageUri.fsPath
                : path.join(os.tmpdir(), 'wizard_erasmus_vscode_db', safeDbStem(projectRoot));
        const isolatedExtensionDbPath = path.join(extensionLocalDbRoot, 'wizard_extension_state.db');
        const dbPath = settings.mode === 'extension' || settings.mode === 'auto'
            ? isolatedExtensionDbPath
            : (process.env.WIZARD_DB || path.join(projectRoot, 'wizard_state.db'));
        const fenrus: FenrusSettings = {
            enabled: config.get<boolean>('fenrus.enabled', true),
            autoProvisionOnTeamCreate: config.get<boolean>('fenrus.autoProvisionOnTeamCreate', true),
            launchCommand: config.get<string>('fenrus.launchCommand', 'codex').trim() || 'codex',
            projectName: config.get<string>('fenrus.projectName', DEFAULT_FENRUS_NAME).trim() || DEFAULT_FENRUS_NAME,
            role: config.get<string>('fenrus.role', DEFAULT_FENRUS_ROLE).trim() || DEFAULT_FENRUS_ROLE,
            maxRounds: clampInt(config.get<number>('fenrus.maxRounds', 2), 1, 4),
            maxBulletsPerTurn: clampInt(config.get<number>('fenrus.maxBulletsPerTurn', 3), 1, 5),
        };
        const claude = {
            enabled: config.get<boolean>('claude.enabled', true),
            logsPath: config.get<string>('claude.logsPath', '').trim(),
        };
        const team: TeamBootstrapSettings = {
            workerLaunchCommand: config.get<string>('team.workerLaunchCommand', 'codex').trim() || 'codex',
        };
        const recovery: RecoverySettings = {
            enabled: config.get<boolean>('recovery.enabled', true),
            mode: config.get<RecoveryMode>('recovery.mode', 'autonomous'),
            notificationTimeoutMs: clampInt(config.get<number>('recovery.notificationTimeoutSeconds', 90), 5, 600) * 1000,
            staleMinutes: clampInt(config.get<number>('recovery.staleMinutes', 8), 1, 120),
            noProgressRefreshes: clampInt(config.get<number>('recovery.noProgressRefreshes', 4), 1, 20),
            autoReplaceAfterFailedRestart: config.get<boolean>('recovery.autoReplaceAfterFailedRestart', true),
        };

        return {
            projectRoot,
            mcpDir: path.join(projectRoot, 'src', 'mcp'),
            pythonPath,
            dbPath,
            refreshIntervalMs,
            fenrus,
            claude,
            team,
            recovery,
        };
    }

    async loadSnapshot(): Promise<TeamSnapshot> {
        const runtime = this.getRuntimeConfig();

        // Run all three in parallel — sync and Fenrus are best-effort, only snapshot is required
        const [fenrusAvailable, , payload] = await Promise.all([
            this.isFenrusAvailable(runtime).catch(() => false),
            this.callMcpTool<Record<string, unknown>>('tool_sync_team_coordination', {}, 20000, runtime).catch(() => {}),
            runPythonFunction<ExtensionSnapshotPayload>({
                pythonPath: runtime.pythonPath,
                modulePath: runtime.mcpDir,
                moduleName: 'wizard_db',
                functionName: 'get_extension_snapshot',
                env: this.pythonEnv(runtime),
                timeoutMs: 15000,
            }),
        ]);

        const snapshot = buildTeamSnapshot(payload.teams || [], payload.instances || [], payload.events || [], {
            fenrusName: runtime.fenrus.projectName,
            expectFenrus: runtime.fenrus.enabled && fenrusAvailable,
            staleAfterMs: runtime.recovery.staleMinutes * 60 * 1000,
        });

        return withRuntimeStatus(snapshot, {
            fenrusEnabled: runtime.fenrus.enabled,
            fenrusAvailable,
            fenrusLaunchCommand: runtime.fenrus.launchCommand,
            recoveryEnabled: runtime.recovery.enabled,
            recoveryMode: runtime.recovery.mode,
        });
    }

    async createTeam(name: string, task: string, options: TeamCreateOptions = {}): Promise<TeamCreateResult & {
        fenrus?: FenrusAttachResult;
        bootstrap?: TeamBootstrapResult;
    }> {
        const runtime = this.getRuntimeConfig();
        const result = await this.callMcpTool<TeamCreateResult>('tool_create_team', { name, task }, TEAM_CREATE_TIMEOUT_MS, runtime);

        try { result.protocolContextCount = await this.applyTeamworkProtocolById(result.team_id); } catch { /* optional */ }

        const subtasks = result.subtasks || [];
        const projectPath = firstWorkspaceFolder() || runtime.projectRoot;

        // Spawn worker processes directly — no terminals, no DAB, no shell escaping
        const resolvedWorker = await this.resolveWorkerLaunchCommand(runtime, options.workerLaunchCommand);
        if (!resolvedWorker.command) {
            throw new Error(
                'No worker launcher was found. Install Codex or Claude CLI, or set wizard-erasmus.team.workerLaunchCommand.',
            );
        }
        if (resolvedWorker.fallback) {
            const preferredLabel = resolvedWorker.preferred ? `"${resolvedWorker.preferred}"` : 'the configured launcher';
            this.log(`Worker launch command ${preferredLabel} is unavailable; falling back to "${resolvedWorker.command}".`);
        }
        const workerCli = resolvedWorker.command;
        const launchedWorkers: Array<{ id: string; subtask: string }> = [];
        for (let i = 0; i < subtasks.length; i++) {
            const workerId = `worker-${result.team_id}-${i}`;
            const launch = buildLocalAgentLaunchSpec({
                cli: workerCli,
                prompt: subtasks[i],
                model: options.workerModel,
                reasoningEffort: options.workerReasoningEffort,
                dangerousMode: options.dangerousMode,
            });
            const proc = this.processRegistry.spawn(workerId, {
                cli: launch.cli,
                args: launch.args,
                cwd: projectPath,
                role: 'worker',
                subtask: subtasks[i],
                closeStdinOnStart: launch.closeStdinOnStart,
            });
            this.watchProcessCompletion(proc, result.team_id, workerId);
            launchedWorkers.push({ id: workerId, subtask: subtasks[i] });

            // Register in DB (best-effort)
            try {
                await runPythonFunction<void>({
                pythonPath: runtime.pythonPath,
                modulePath: runtime.mcpDir,
                moduleName: 'wizard_db',
                functionName: 'add_team_member',
                env: this.pythonEnv(runtime),
                kwargs: {
                    team_id: result.team_id,
                    instance_id: workerId,
                        role: 'worker',
                        subtask: subtasks[i],
                    },
                    timeoutMs: 10000,
                });
            } catch { /* DB registration is best-effort */ }
        }

        // Spawn Fenrus co-director process
        let fenrus: FenrusAttachResult | undefined;
        if (runtime.fenrus.enabled && runtime.fenrus.autoProvisionOnTeamCreate && subtasks.length > 0) {
            try {
                const preferredFenrus = (options.fenrusLaunchCommand || '').trim();
                const resolved = preferredFenrus
                    ? { command: preferredFenrus, fallback: false }
                    : await this.resolveFenrusLaunchCommand(runtime);
                if (resolved.command) {
                    const fenrusId = await this.registerFenrusAttachment(
                        result.team_id,
                        projectPath,
                        resolved.command,
                    );
                    const fenrusInstruction = buildFenrusInitialInstruction({
                        teamId: result.team_id,
                        teamName: name,
                        task,
                        subtasks,
                        fenrusName: runtime.fenrus.projectName,
                        maxRounds: runtime.fenrus.maxRounds,
                        maxBulletsPerTurn: runtime.fenrus.maxBulletsPerTurn,
                    });
                    const launch = buildLocalAgentLaunchSpec({
                        cli: resolved.command,
                        prompt: fenrusInstruction.replace(/\r?\n/g, ' ').replace(/\s+/g, ' ').trim(),
                        model: options.workerModel,
                        reasoningEffort: options.workerReasoningEffort,
                        dangerousMode: options.dangerousMode,
                    });
                    const proc = this.processRegistry.spawn(fenrusId, {
                        cli: launch.cli,
                        args: launch.args,
                        cwd: projectPath,
                        role: 'reviewer',
                        subtask: 'Co-director oversight',
                        closeStdinOnStart: launch.closeStdinOnStart,
                    });
                    this.watchProcessCompletion(proc, result.team_id, fenrusId);
                    fenrus = {
                        attached: true,
                        instanceId: fenrusId,
                        message: `Fenrus launched with ${resolved.command}.`,
                    };
                } else {
                    fenrus = { attached: false, message: 'Neither codex nor claude available.' };
                }
            } catch {
                fenrus = { attached: false, message: 'Fenrus launch failed.' };
            }
        }

        const bootstrap: TeamBootstrapResult = {
            status: 'ok',
            team_id: result.team_id,
            workers: launchedWorkers.map((w) => ({ instance_id: w.id, subtask: w.subtask, status: 'starting' })),
        };

        return { ...result, fenrus, bootstrap };
    }

    private async registerFenrusAttachment(
        teamId: string,
        projectPath: string,
        launchCommand: string,
    ): Promise<string> {
        const runtime = this.getRuntimeConfig();
        const instanceId = fenrusInstanceId(teamId);
        const now = Date.now();
        const subtask = 'Co-director oversight';

        try {
            await runPythonFunction<string>({
                pythonPath: runtime.pythonPath,
                modulePath: runtime.mcpDir,
                moduleName: 'wizard_db',
                functionName: 'create_instance',
                env: this.pythonEnv(runtime),
                kwargs: {
                    project_path: projectPath,
                    project_name: runtime.fenrus.projectName,
                    launch_command: launchCommand,
                    instance_id: instanceId,
                },
                timeoutMs: 10000,
            });
        } catch (error) {
            this.log(`Fenrus instance registration failed for ${instanceId}: ${error instanceof Error ? error.message : String(error)}`);
        }

        try {
            await runPythonFunction<void>({
                pythonPath: runtime.pythonPath,
                modulePath: runtime.mcpDir,
                moduleName: 'wizard_db',
                functionName: 'add_team_member',
                env: this.pythonEnv(runtime),
                kwargs: {
                    team_id: teamId,
                    instance_id: instanceId,
                    role: runtime.fenrus.role,
                    subtask,
                },
                timeoutMs: 10000,
            });
        } catch (error) {
            this.log(`Fenrus team-member registration failed for ${instanceId}: ${error instanceof Error ? error.message : String(error)}`);
        }

        try {
            await this.setTeamContext(teamId, 'fenrus_instance_id', instanceId, 'high');
        } catch (error) {
            this.log(`Fenrus context registration failed for ${instanceId}: ${error instanceof Error ? error.message : String(error)}`);
        }

        try {
            await runPythonFunction<void>({
                pythonPath: runtime.pythonPath,
                modulePath: runtime.mcpDir,
                moduleName: 'wizard_db',
                functionName: 'update_instance',
                env: this.pythonEnv(runtime),
                kwargs: {
                    instance_id: instanceId,
                    state: 'working',
                    current_task: subtask,
                    last_checked: now,
                    launch_command: launchCommand,
                    project_name: runtime.fenrus.projectName,
                },
                timeoutMs: 10000,
            });
        } catch (error) {
            this.log(`Fenrus instance state update failed for ${instanceId}: ${error instanceof Error ? error.message : String(error)}`);
        }

        return instanceId;
    }

    ensureLocalAgentProcess(agent: AgentInfo, options: EnsureLocalAgentProcessOptions = {}) {
        const agentId = getAgentId(agent);
        let proc = this.processRegistry.get(agentId);
        if (options.forceRespawn) {
            proc = undefined;
        }
        if (proc && proc.status !== 'starting' && proc.status !== 'running') {
            proc = undefined;
        }
        if (!proc) {
            // Spawn on-demand for agents registered in DB but not running locally
            const runtime = this.getRuntimeConfig();
            const launch = buildLocalAgentLaunchSpec({
                cli: (options.launchCommand || agent.launch_command || runtime.team.workerLaunchCommand || 'codex').trim() || 'codex',
                prompt: options.prompt || agent.subtask || 'Report your current status.',
                model: options.model,
                reasoningEffort: options.reasoningEffort,
                dangerousMode: options.dangerousMode,
            });
            const cwd = agent.project_path || firstWorkspaceFolder() || runtime.projectRoot;
            proc = this.processRegistry.spawn(agentId, {
                cli: launch.cli,
                args: launch.args,
                cwd,
                role: agent.role || 'worker',
                subtask: agent.subtask || '',
                closeStdinOnStart: launch.closeStdinOnStart,
            });
        }
        return proc;
    }

    async focusAgent(agent: AgentInfo): Promise<void> {
        const agentId = getAgentId(agent);

        // If panel already open, just reveal it
        if (AgentOutputPanel.reveal(agentId)) {
            return;
        }

        const proc = this.ensureLocalAgentProcess(agent);

        // Open the webview panel
        AgentOutputPanel.open(this.context, agent, proc, this.processRegistry);
    }

    async exportSnapshotDocument(snapshot?: TeamSnapshot): Promise<TeamSnapshot> {
        const resolvedSnapshot = snapshot || await this.loadSnapshot();
        const document = await vscode.workspace.openTextDocument({
            language: 'json',
            content: JSON.stringify(resolvedSnapshot, null, 2),
        });
        await vscode.window.showTextDocument(document, { preview: false });
        return resolvedSnapshot;
    }

    async loadClaudeConversationInsights(forceReload = false): Promise<ClaudeConversationInsights> {
        const runtime = this.getRuntimeConfig();
        const key = JSON.stringify({
            projectRoot: runtime.projectRoot,
            enabled: runtime.claude.enabled,
            logsPath: runtime.claude.logsPath,
        });
        const now = Date.now();

        if (!forceReload && this.claudeInsightsCache && this.claudeInsightsCache.key === key
            && (now - this.claudeInsightsCache.checkedAt) < CLAUDE_INSIGHTS_CACHE_TTL_MS) {
            return this.claudeInsightsCache.value;
        }

        const insights = await analyzeClaudeConversationLogs({
            projectRoot: runtime.projectRoot,
            logsPath: runtime.claude.logsPath,
            enabled: runtime.claude.enabled,
        });

        this.claudeInsightsCache = {
            key,
            value: insights,
            checkedAt: now,
        };

        return insights;
    }

    async runHealthCheck(): Promise<HealthCheckResult> {
        const runtime = this.getRuntimeConfig();
        const snapshot = await this.loadSnapshot();
        const fenrusAvailability = await this.isFenrusAvailable(runtime);
        const claudeInsights = await this.loadClaudeConversationInsights();

        return {
            projectRoot: runtime.projectRoot,
            mcpDir: runtime.mcpDir,
            pythonPath: runtime.pythonPath,
            refreshIntervalMs: runtime.refreshIntervalMs,
            dbPath: runtime.dbPath,
            fenrus: {
                enabled: runtime.fenrus.enabled,
                autoProvisionOnTeamCreate: runtime.fenrus.autoProvisionOnTeamCreate,
                launchCommand: runtime.fenrus.launchCommand,
                available: fenrusAvailability,
            },
            claude: {
                enabled: runtime.claude.enabled,
                logsPath: runtime.claude.logsPath,
                insights: claudeInsights,
            },
            team: runtime.team,
            recovery: runtime.recovery,
            snapshot,
        };
    }

    async sendTeamReminder(team: TeamData, message: string): Promise<void> {
        const runtime = this.getRuntimeConfig();
        await this.callMcpTool<void>('tool_team_remind', {
            team_id: team.id,
            message,
        }, 15000, runtime);
    }

    async loadResumePacket(team: TeamData, member: AgentInfo): Promise<Record<string, unknown> | undefined> {
        const runtime = this.getRuntimeConfig();
        return await runPythonFunction<Record<string, unknown> | undefined>({
            pythonPath: runtime.pythonPath,
            modulePath: runtime.mcpDir,
            moduleName: 'wizard_db',
            functionName: 'build_resume_packet',
            env: this.pythonEnv(runtime),
            kwargs: {
                team_id: team.id,
                instance_id: member.instance_id || member.id,
            },
            timeoutMs: 15000,
        });
    }

    private async setFenrusProtocol(teamId: string): Promise<void> {
        const runtime = this.getRuntimeConfig();
        await this.setTeamContext(
            teamId,
            'fenrus_protocol',
            buildFenrusProtocolText(runtime.fenrus.maxRounds, runtime.fenrus.maxBulletsPerTurn),
            'high',
        );
    }

    private async applyTeamworkProtocolById(teamId: string): Promise<number> {
        await this.setFenrusProtocol(teamId);
        const entries = buildTeamworkProtocolEntries();
        for (const entry of entries) {
            await this.setTeamContext(teamId, entry.key, entry.value, entry.priority);
        }

        return entries.length + 1;
    }

    private async setTeamContext(teamId: string, key: string, value: string, priority: string): Promise<void> {
        const runtime = this.getRuntimeConfig();
        await runPythonFunction<void>({
            pythonPath: runtime.pythonPath,
            modulePath: runtime.mcpDir,
            moduleName: 'wizard_db',
            functionName: 'set_team_context',
            env: this.pythonEnv(runtime),
            kwargs: {
                team_id: teamId,
                key,
                value,
                priority,
                source_instance_id: 'wizard-main',
            },
            timeoutMs: 10000,
        });
    }

    private watchProcessCompletion(proc: import('./agent-process').AgentProcess, teamId: string, instanceId: string): void {
        const sub = proc.onStatusChange((status) => {
            if (status !== 'done' && status !== 'error' && status !== 'stopped') {
                return;
            }
            sub.dispose();

            // Persist final output and status to DB (best-effort)
            const output = proc.getOutputLines().join('\n');
            const state = status === 'done'
                ? 'completed'
                : status === 'stopped'
                    ? 'stopped'
                    : 'error';
            const runtime = this.getRuntimeConfig();
            void runPythonFunction<void>({
                pythonPath: runtime.pythonPath,
                modulePath: runtime.mcpDir,
                moduleName: 'wizard_db',
                functionName: 'update_instance',
                env: this.pythonEnv(runtime),
                kwargs: { instance_id: instanceId, state, last_output: output.slice(-2000) },
                timeoutMs: 10000,
            }).catch(() => { /* best-effort persistence */ });

            if (status === 'stopped') {
                return;
            }

            void runPythonFunction<void>({
                pythonPath: runtime.pythonPath,
                modulePath: runtime.mcpDir,
                moduleName: 'wizard_db',
                functionName: 'append_team_event',
                env: this.pythonEnv(runtime),
                kwargs: {
                    team_id: teamId,
                    event_type: status === 'done' ? 'worker_completed' : 'worker_failed',
                    severity: status === 'done' ? 'info' : 'warning',
                    summary: `${instanceId} ${state}`,
                    details_json: JSON.stringify({ exit_code: proc.exitCode, output_lines: proc.getOutputLines().length }),
                },
                timeoutMs: 10000,
            }).catch(() => { /* best-effort event logging */ });
        });
    }

    private async resolveFenrusLaunchCommand(runtime: WizardRuntimeConfig): Promise<{ command: string; fallback: boolean }> {
        const primary = parseCommandBinary(runtime.fenrus.launchCommand);
        if (primary && await this.commandExists(primary)) {
            return { command: runtime.fenrus.launchCommand, fallback: false };
        }

        // Fallback: use Claude CLI instead of Codex
        const fallbackCmd = runtime.team.workerLaunchCommand || 'codex';
        const fallbackBinary = parseCommandBinary(fallbackCmd);
        if (fallbackBinary && await this.commandExists(fallbackBinary)) {
            return { command: fallbackCmd, fallback: true };
        }

        return { command: '', fallback: true };
    }

    private async resolveWorkerLaunchCommand(
        runtime: WizardRuntimeConfig,
        override?: string,
    ): Promise<{ command: string; fallback: boolean; preferred: string }> {
        const preferred = (override || runtime.team.workerLaunchCommand || '').trim();
        const preferredBinary = parseCommandBinary(preferred);
        if (preferredBinary && await this.commandExists(preferredBinary)) {
            return { command: preferred, fallback: false, preferred };
        }

        const fallbacks = ['codex', 'claude'];
        for (const candidate of fallbacks) {
            if (!candidate || candidate === preferredBinary) {
                continue;
            }
            if (await this.commandExists(candidate)) {
                return { command: candidate, fallback: true, preferred };
            }
        }

        return { command: '', fallback: true, preferred };
    }

    private async commandExists(command: string): Promise<boolean> {
        const runtime = this.getRuntimeConfig();
        const now = Date.now();
        const cached = this.commandAvailabilityCache.get(command);
        if (cached && (now - cached.checkedAt) < COMMAND_CACHE_TTL_MS) {
            return cached.value;
        }

        const exists = await runPythonFunction<string | null>({
            pythonPath: runtime.pythonPath,
            modulePath: runtime.mcpDir,
            moduleName: 'shutil',
            functionName: 'which',
            env: this.pythonEnv(runtime),
            args: [command],
            timeoutMs: 10000,
        });

        const value = Boolean(exists);
        this.commandAvailabilityCache.set(command, { value, checkedAt: now });
        return value;
    }

    private async isFenrusAvailable(runtime = this.getRuntimeConfig()): Promise<boolean> {
        if (!runtime.fenrus.enabled) {
            return false;
        }
        const resolved = await this.resolveFenrusLaunchCommand(runtime);
        return Boolean(resolved.command);
    }

    private async callMcpTool<T>(
        functionName: string,
        args: Record<string, unknown>,
        timeoutMs: number,
        runtime = this.getRuntimeConfig(),
    ): Promise<T> {
        return await runPythonFunction<T>({
            pythonPath: runtime.pythonPath,
            modulePath: runtime.mcpDir,
            moduleName: 'wizard_mcp_server',
            functionName,
            env: this.pythonEnv(runtime),
            kwargs: { args },
            timeoutMs,
        });
    }

    private pythonEnv(runtime: WizardRuntimeConfig): Record<string, string> {
        return {
            WIZARD_DB: runtime.dbPath,
        };
    }
}
