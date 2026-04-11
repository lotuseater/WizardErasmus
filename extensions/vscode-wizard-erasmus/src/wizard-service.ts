import * as path from 'path';
import * as vscode from 'vscode';

import { AgentOutputPanel } from './agent-output-panel';
import { AgentProcessRegistry } from './agent-process';
import { CliBridge, PluginState } from './cli-bridge';
import { analyzeClaudeConversationLogs, ClaudeConversationInsights } from './claude-conversation-insights';
import {
    buildFenrusInitialInstruction,
    buildFenrusProtocolText,
    collectTeamSubtasks,
    DEFAULT_FENRUS_NAME,
    DEFAULT_FENRUS_ROLE,
    FENRUS_TEAM_SUBTASK,
} from './fenrus';
import { defaultWizardSearchRoots, findWizardRoot } from './paths';
import { runPythonFunction } from './python-bridge';
import { AgentInfo, buildTeamSnapshot, getAgentId, isFenrusAgent, TeamBelief, TeamData, TeamEvent, TeamSnapshot, withRuntimeStatus } from './team-model';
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
}

interface InstanceCreateResult {
    status: string;
    instance_id: string;
    hwnd?: number;
    project_name?: string;
    launch_command?: string;
    msg?: string;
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

export interface AutomationDemoSeedResult {
    teamId: string;
    name: string;
    workerCount: number;
    fenrusInstanceId: string;
    workerInstanceIds: string[];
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
    refreshIntervalMs: number;
    fenrus: FenrusSettings;
    claude: {
        enabled: boolean;
        logsPath: string;
    };
    team: TeamBootstrapSettings;
    automation: AutomationSettings;
    recovery: RecoverySettings;
}

export interface FenrusAttachResult {
    attached: boolean;
    instanceId?: string;
    message: string;
}

export interface TeamBootstrapSettings {
    autoLaunchWorkersOnCreate: boolean;
    workerLaunchCommand: string;
    notifyFenrusOnBootstrap: boolean;
}

export interface AutomationSettings {
    overlayEnabled: boolean;
    hintsVisible: boolean;
    statusBarEnabled: boolean;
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
    automation: AutomationSettings;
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

export interface RecoveryActionResult {
    status: string;
    action?: string;
    new_instance_id?: string;
    delivered_to?: string;
    message?: string;
    msg?: string;
    result?: {
        raw_text?: string;
        inferred_state?: string;
    };
    resume_packet?: {
        instruction?: string;
        [key: string]: unknown;
    };
}

const CONFIG_SECTION = 'wizard-erasmus';
const COMMAND_CACHE_TTL_MS = 60 * 1000;
const CLAUDE_INSIGHTS_CACHE_TTL_MS = 5 * 60 * 1000;
const TEAM_CREATE_TIMEOUT_MS = 3 * 60 * 1000;
const BOOTSTRAP_TIMEOUT_BASE_MS = 30 * 1000;
const BOOTSTRAP_TIMEOUT_PER_WORKER_MS = 40 * 1000;
const BOOTSTRAP_TIMEOUT_MAX_MS = 8 * 60 * 1000;

function firstWorkspaceFolder(): string | undefined {
    return vscode.workspace.workspaceFolders?.[0]?.uri.fsPath;
}

function clampInt(value: number, minimum: number, maximum: number): number {
    return Math.min(maximum, Math.max(minimum, Math.round(value)));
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
}

function buildLocalAgentLaunchSpec(options: {
    cli: string;
    prompt: string;
    model?: string;
    reasoningEffort?: string;
    dangerousMode?: boolean;
}): LocalAgentLaunchSpec {
    const cli = options.cli.trim() || 'claude';
    const binary = parseCommandBinary(cli).toLowerCase();
    const model = options.model?.trim() || '';
    const reasoningEffort = options.reasoningEffort?.trim() || '';
    const args: string[] = [];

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
        return { cli, args };
    }

    if (binary === 'codex') {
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
        return { cli, args };
    }

    if (binary === 'gemini' && model) {
        args.push('--model', model);
    }
    args.push(options.prompt);
    return { cli, args };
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
        const explicitRoot = config.get<string>('projectRoot')?.trim();
        const workspaceFolders = vscode.workspace.workspaceFolders?.map((folder) => folder.uri.fsPath) || [];
        const projectRoot = findWizardRoot(defaultWizardSearchRoots(this.context.extensionPath, workspaceFolders, explicitRoot))
            || path.resolve(this.context.extensionPath, '..', '..');
        const pythonPath = config.get<string>('pythonPath')?.trim()
            || vscode.workspace.getConfiguration('python').get<string>('defaultInterpreterPath')?.trim()
            || process.env.PYTHON
            || 'python';
        const refreshIntervalMs = clampInt(config.get<number>('refreshIntervalSeconds', 15), 3, 300) * 1000;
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
            autoLaunchWorkersOnCreate: config.get<boolean>('team.autoLaunchWorkersOnCreate', true),
            workerLaunchCommand: config.get<string>('team.workerLaunchCommand', 'claude').trim() || 'claude',
            notifyFenrusOnBootstrap: config.get<boolean>('team.notifyFenrusOnBootstrap', true),
        };
        const automation: AutomationSettings = {
            overlayEnabled: config.get<boolean>('automation.overlayEnabled', true),
            hintsVisible: config.get<boolean>('automation.hintsVisible', false),
            statusBarEnabled: config.get<boolean>('automation.statusBarEnabled', true),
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
            refreshIntervalMs,
            fenrus,
            claude,
            team,
            automation,
            recovery,
        };
    }

    getExtensionVersion(): string {
        const metadata = this.context.extension.packageJSON as { version?: string };
        return metadata.version || 'dev';
    }

    async setAutomationHintsVisible(visible: boolean): Promise<void> {
        const config = vscode.workspace.getConfiguration(CONFIG_SECTION);
        await config.update('automation.hintsVisible', visible, vscode.ConfigurationTarget.Global);
    }

    async toggleAutomationHintsVisible(): Promise<boolean> {
        const next = !this.getRuntimeConfig().automation.hintsVisible;
        await this.setAutomationHintsVisible(next);
        return next;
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
        const workerCli = (options.workerLaunchCommand || runtime.team.workerLaunchCommand || 'claude').trim() || 'claude';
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
                    this.processRegistry.spawn('fenrus', {
                        cli: launch.cli,
                        args: launch.args,
                        cwd: projectPath,
                        role: 'reviewer',
                        subtask: 'Co-director oversight',
                    });
                    fenrus = { attached: true, message: `Fenrus launched with ${resolved.command}.` };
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

    ensureLocalAgentProcess(agent: AgentInfo, options: EnsureLocalAgentProcessOptions = {}) {
        const agentId = getAgentId(agent);
        let proc = this.processRegistry.get(agentId);
        if (!proc) {
            // Spawn on-demand for agents registered in DB but not running locally
            const runtime = this.getRuntimeConfig();
            const launch = buildLocalAgentLaunchSpec({
                cli: (options.launchCommand || agent.launch_command || runtime.team.workerLaunchCommand || 'claude').trim() || 'claude',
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
            dbPath: process.env.WIZARD_DB || path.join(runtime.projectRoot, 'wizard_state.db'),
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
            automation: runtime.automation,
            recovery: runtime.recovery,
            snapshot,
        };
    }

    async applyTeamworkProtocol(team: TeamData): Promise<number> {
        return await this.applyTeamworkProtocolById(team.id);
    }

    async addFenrusHelper(team: TeamData): Promise<FenrusAttachResult> {
        const runtime = this.getRuntimeConfig();
        const alreadyAttached = (team.context || []).some((item) => item.key === 'fenrus_instance_id')
            || (team.members || []).some((member) => member.project_name === runtime.fenrus.projectName);
        if (alreadyAttached) {
            return {
                attached: false,
                message: `${runtime.fenrus.projectName} is already attached to this team.`,
            };
        }

        return await this.attachFenrusHelperByBlueprint({
            id: team.id,
            name: team.name,
            task: team.task,
            subtasks: collectTeamSubtasks(team),
        });
    }

    async bootstrapTeam(
        team: Pick<TeamData, 'id' | 'name' | 'task'> & Partial<Pick<TeamData, 'context'>>,
        options: { expectedWorkers?: number } = {},
    ): Promise<TeamBootstrapResult> {
        const runtime = this.getRuntimeConfig();
        const expectedWorkers = Math.max(
            1,
            options.expectedWorkers
                || collectTeamSubtasks(team as TeamData).length
                || 1,
        );
        const timeoutMs = Math.min(
            BOOTSTRAP_TIMEOUT_MAX_MS,
            BOOTSTRAP_TIMEOUT_BASE_MS + (expectedWorkers * BOOTSTRAP_TIMEOUT_PER_WORKER_MS),
        );
        const projectPath = firstWorkspaceFolder() || runtime.projectRoot;
        const result = await this.callMcpTool<TeamBootstrapResult>('tool_bootstrap_team', {
            team_id: team.id,
            project_path: projectPath,
            worker_launch_command: runtime.team.workerLaunchCommand,
            notify_fenrus: runtime.team.notifyFenrusOnBootstrap,
        }, timeoutMs, runtime);

        if (result.status !== 'ok') {
            throw new Error(result.msg || result.message || `Failed to bootstrap team "${team.name}".`);
        }

        // Spawn processes for workers launched by DAB-based bootstrap
        for (const worker of result.workers || []) {
            if (worker.instance_id && !this.processRegistry.get(worker.instance_id)) {
                const launch = buildLocalAgentLaunchSpec({
                    cli: worker.launch_command || runtime.team.workerLaunchCommand,
                    prompt: worker.subtask || '',
                });
                this.processRegistry.spawn(worker.instance_id, {
                    cli: launch.cli,
                    args: launch.args,
                    cwd: projectPath,
                    role: worker.role || 'worker',
                    subtask: worker.subtask || '',
                });
            }
        }

        return result;
    }

    async seedAutomationDemoTeam(): Promise<AutomationDemoSeedResult> {
        const runtime = this.getRuntimeConfig();
        const teamName = 'automation-demo';
        const task = 'Automation-safe demo team for the panel and DAB visual tests.';
        const subtasks = [
            'Split auth logic into focused modules',
            'Add verification coverage and test fixes',
        ];
        const approvedPlan = [
            `Approved demo plan for ${teamName}`,
            'Directors: Wizard Erasmus and Fenrus',
            `Goal: ${task}`,
            'Fenrus reviewed the seeded plan so the UI can show the co-director workflow without launching real agents.',
            'Execution:',
            `1. Worker 1 handles: ${subtasks[0]}`,
            `2. Worker 2 handles: ${subtasks[1]}`,
            'Common rules:',
            '- Report changed files, commands run, blockers, and remaining risks.',
            '- Escalate to Wizard Erasmus and Fenrus if the approach looks weak or blocked.',
        ].join('\n');

        const teamId = await runPythonFunction<string>({
            pythonPath: runtime.pythonPath,
            modulePath: runtime.mcpDir,
            moduleName: 'wizard_db',
            functionName: 'create_team',
            kwargs: {
                name: teamName,
                task,
                overseer_instance_id: 'wizard-main',
            },
            timeoutMs: 10000,
        });

        await runPythonFunction<void>({
            pythonPath: runtime.pythonPath,
            modulePath: runtime.mcpDir,
            moduleName: 'wizard_db',
            functionName: 'add_team_member',
            kwargs: {
                team_id: teamId,
                instance_id: 'wizard-main',
                role: 'overseer',
                subtask: 'Direct the demo workers and keep the plan coherent.',
            },
            timeoutMs: 10000,
        });

        await this.applyTeamworkProtocolById(teamId);
        await this.setTeamContext(teamId, 'original_task', task, 'critical');
        await this.setTeamContext(teamId, 'worker_count', String(subtasks.length), 'normal');
        await this.setTeamContext(teamId, 'approved_plan', approvedPlan, 'critical');
        for (let index = 0; index < subtasks.length; index += 1) {
            await this.setTeamContext(teamId, `subtask_${index}`, subtasks[index], 'high');
        }

        const fenrusInstanceId = await runPythonFunction<string>({
            pythonPath: runtime.pythonPath,
            modulePath: runtime.mcpDir,
            moduleName: 'wizard_db',
            functionName: 'create_instance',
            kwargs: {
                project_path: runtime.projectRoot,
                project_name: runtime.fenrus.projectName,
                launch_command: runtime.fenrus.launchCommand,
            },
            timeoutMs: 10000,
        });
        await runPythonFunction<void>({
            pythonPath: runtime.pythonPath,
            modulePath: runtime.mcpDir,
            moduleName: 'wizard_db',
            functionName: 'add_team_member',
            kwargs: {
                team_id: teamId,
                instance_id: fenrusInstanceId,
                role: runtime.fenrus.role,
                subtask: FENRUS_TEAM_SUBTASK,
            },
            timeoutMs: 10000,
        });
        await runPythonFunction<void>({
            pythonPath: runtime.pythonPath,
            modulePath: runtime.mcpDir,
            moduleName: 'wizard_db',
            functionName: 'update_instance',
            kwargs: {
                instance_id: fenrusInstanceId,
                state: 'working',
                current_task: 'Review the seeded plan and watch worker execution.',
                project_name: runtime.fenrus.projectName,
            },
            timeoutMs: 10000,
        });
        await this.setTeamContext(teamId, 'fenrus_instance_id', fenrusInstanceId, 'high');

        const workerInstanceIds: string[] = [];
        for (let index = 0; index < subtasks.length; index += 1) {
            const workerName = `automation-demo-worker-${index + 1}`;
            const workerId = await runPythonFunction<string>({
                pythonPath: runtime.pythonPath,
                modulePath: runtime.mcpDir,
                moduleName: 'wizard_db',
                functionName: 'create_instance',
                kwargs: {
                    project_path: runtime.projectRoot,
                    project_name: workerName,
                    launch_command: runtime.team.workerLaunchCommand,
                },
                timeoutMs: 10000,
            });
            workerInstanceIds.push(workerId);
            await runPythonFunction<void>({
                pythonPath: runtime.pythonPath,
                modulePath: runtime.mcpDir,
                moduleName: 'wizard_db',
                functionName: 'add_team_member',
                kwargs: {
                    team_id: teamId,
                    instance_id: workerId,
                    role: 'worker',
                    subtask: subtasks[index],
                },
                timeoutMs: 10000,
            });
            await runPythonFunction<void>({
                pythonPath: runtime.pythonPath,
                modulePath: runtime.mcpDir,
                moduleName: 'wizard_db',
                functionName: 'update_instance',
                kwargs: {
                    instance_id: workerId,
                    state: 'working',
                    current_task: subtasks[index],
                    project_name: workerName,
                },
                timeoutMs: 10000,
            });
            await runPythonFunction<void>({
                pythonPath: runtime.pythonPath,
                modulePath: runtime.mcpDir,
                moduleName: 'wizard_db',
                functionName: 'update_team_member',
                kwargs: {
                    team_id: teamId,
                    instance_id: workerId,
                    status: 'working',
                    progress: 'Seeded for visual automation.',
                    last_checked: Date.now(),
                },
                timeoutMs: 10000,
            });
        }

        await runPythonFunction<void>({
            pythonPath: runtime.pythonPath,
            modulePath: runtime.mcpDir,
            moduleName: 'wizard_db',
            functionName: 'append_team_event',
            kwargs: {
                team_id: teamId,
                event_type: 'plan_approved',
                summary: 'Automation panel seeded a demo plan for visual testing.',
                severity: 'info',
                source: 'wizard-automation-panel',
                details_json: {
                    fenrus_instance_id: fenrusInstanceId,
                    workers: workerInstanceIds,
                },
                confidence: 0.95,
                auto_applied: true,
            },
            timeoutMs: 10000,
        });
        await runPythonFunction<void>({
            pythonPath: runtime.pythonPath,
            modulePath: runtime.mcpDir,
            moduleName: 'wizard_db',
            functionName: 'update_team_status',
            kwargs: {
                team_id: teamId,
                status: 'active',
            },
            timeoutMs: 10000,
        });

        return {
            teamId,
            name: teamName,
            workerCount: subtasks.length,
            fenrusInstanceId,
            workerInstanceIds,
        };
    }

    async suggestRecovery(team: TeamData, member: AgentInfo, observation: RecoveryObservation): Promise<RecoverySuggestion | undefined> {
        const runtime = this.getRuntimeConfig();
        const response = await this.callMcpTool<{ status: string; suggestion?: RecoverySuggestion | null }>('tool_suggest_team_recovery', {
            team_id: team.id,
            instance_id: member.instance_id || member.id,
            stale_refreshes: observation.staleRefreshes,
            no_progress_refreshes: observation.noProgressRefreshes,
            minutes_since_change: observation.minutesSinceChange,
        }, 15000, runtime);

        return response.suggestion || undefined;
    }

    async readWorkerOutput(team: TeamData, member: AgentInfo, autoApplied = false): Promise<RecoveryActionResult> {
        return await this.applyRecoveryAction(team.id, member, 'read_output', { autoApplied });
    }

    async sendWorkerReminder(team: TeamData, member: AgentInfo, message?: string, autoApplied = false): Promise<RecoveryActionResult> {
        return await this.applyRecoveryAction(team.id, member, 'remind', { message, autoApplied });
    }

    async restartWorker(team: TeamData, member: AgentInfo, autoApplied = false): Promise<RecoveryActionResult> {
        return await this.applyRecoveryAction(team.id, member, 'restart', { autoApplied, stopOldInstance: true });
    }

    async replaceWorker(team: TeamData, member: AgentInfo, options: { autoApplied?: boolean; stopOldInstance?: boolean; subtask?: string } = {}): Promise<RecoveryActionResult> {
        return await this.applyRecoveryAction(team.id, member, 'replace', {
            autoApplied: options.autoApplied,
            stopOldInstance: options.stopOldInstance,
            subtask: options.subtask,
        });
    }

    async pauseWorkerRecovery(team: TeamData, member: AgentInfo): Promise<RecoveryActionResult> {
        return await this.applyRecoveryAction(team.id, member, 'pause');
    }

    async escalateWorker(team: TeamData, member: AgentInfo, message?: string, autoApplied = false): Promise<RecoveryActionResult> {
        return await this.applyRecoveryAction(team.id, member, 'escalate', { message, autoApplied });
    }

    async requestWorkerEvidence(team: TeamData, member: AgentInfo, autoApplied = false): Promise<RecoveryActionResult> {
        return await this.applyRecoveryAction(team.id, member, 'request_evidence', { autoApplied });
    }

    async reassignWorker(team: TeamData, member: AgentInfo, subtask: string, options: {
        instruction?: string;
        waitingOnType?: 'worker' | 'tool' | 'verification' | 'context' | 'external';
        waitingOnTarget?: string;
        dependencyNote?: string;
    } = {}): Promise<void> {
        const runtime = this.getRuntimeConfig();
        await this.callMcpTool<void>('tool_reassign_team_member', {
            team_id: team.id,
            instance_id: member.instance_id || member.id,
            subtask,
            instruction: options.instruction,
            waiting_on_type: options.waitingOnType,
            waiting_on_target: options.waitingOnTarget,
            dependency_note: options.dependencyNote,
        }, 15000, runtime);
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
            kwargs: {
                team_id: team.id,
                instance_id: member.instance_id || member.id,
            },
            timeoutMs: 15000,
        });
    }

    async loadTeamEvents(team: TeamData, member?: AgentInfo, limit = 25): Promise<TeamEvent[]> {
        const runtime = this.getRuntimeConfig();
        const response = await this.callMcpTool<{ status: string; events?: TeamEvent[] }>('tool_team_event_log', {
            team_id: team.id,
            instance_id: member ? (member.instance_id || member.id) : undefined,
            limit,
        }, 15000, runtime);

        return response.events || [];
    }

    async updateBeliefCard(team: TeamData, member: AgentInfo, belief: {
        beliefSummary: string;
        currentFocus?: string;
        believedState?: string;
        blocker?: string;
        nextStep?: string;
        confidence?: number;
    }): Promise<void> {
        const runtime = this.getRuntimeConfig();
        await this.callMcpTool<void>('tool_update_team_belief', {
            team_id: team.id,
            instance_id: member.instance_id || member.id,
            belief_summary: belief.beliefSummary,
            current_focus: belief.currentFocus,
            believed_state: belief.believedState,
            blocker: belief.blocker,
            next_step: belief.nextStep,
            confidence: belief.confidence,
        }, 15000, runtime);
    }

    async setWorkerDependency(team: TeamData, member: AgentInfo, dependency: {
        dependencyKind: 'worker' | 'tool' | 'verification' | 'context' | 'external';
        dependencyLabel: string;
        targetInstanceId?: string;
        blocking?: boolean;
        status?: 'active' | 'resolved';
    }): Promise<void> {
        const runtime = this.getRuntimeConfig();
        await this.callMcpTool<void>('tool_set_team_dependency', {
            team_id: team.id,
            source_instance_id: member.instance_id || member.id,
            target_instance_id: dependency.targetInstanceId,
            dependency_kind: dependency.dependencyKind,
            dependency_label: dependency.dependencyLabel,
            blocking: dependency.blocking,
            status: dependency.status,
        }, 15000, runtime);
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

    private async applyRecoveryAction(
        teamId: string,
        member: AgentInfo,
        action: RecoverySuggestion['action'],
        options: {
            autoApplied?: boolean;
            message?: string;
            stopOldInstance?: boolean;
            subtask?: string;
        } = {},
    ): Promise<RecoveryActionResult> {
        const runtime = this.getRuntimeConfig();
        const result = await this.callMcpTool<RecoveryActionResult>('tool_apply_team_recovery', {
            team_id: teamId,
            instance_id: member.instance_id || member.id,
            action,
            auto_applied: Boolean(options.autoApplied),
            message: options.message,
            stop_old_instance: options.stopOldInstance,
            subtask: options.subtask,
        }, action === 'restart' || action === 'replace' ? 60000 : 20000, runtime);

        if (result.status !== 'ok') {
            throw new Error(result.msg || result.message || `Recovery action "${action}" failed.`);
        }

        return result;
    }

    private watchProcessCompletion(proc: import('./agent-process').AgentProcess, teamId: string, instanceId: string): void {
        const sub = proc.onStatusChange((status) => {
            if (status !== 'done' && status !== 'error') {
                return;
            }
            sub.dispose();

            // Persist final output and status to DB (best-effort)
            const output = proc.getOutputLines().join('\n');
            const state = status === 'done' ? 'completed' : 'error';
            const runtime = this.getRuntimeConfig();
            void runPythonFunction<void>({
                pythonPath: runtime.pythonPath,
                modulePath: runtime.mcpDir,
                moduleName: 'wizard_db',
                functionName: 'update_instance',
                kwargs: { instance_id: instanceId, state, last_output: output.slice(-2000) },
                timeoutMs: 10000,
            }).catch(() => { /* best-effort persistence */ });

            void runPythonFunction<void>({
                pythonPath: runtime.pythonPath,
                modulePath: runtime.mcpDir,
                moduleName: 'wizard_db',
                functionName: 'append_team_event',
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
        const claudeCmd = runtime.team.workerLaunchCommand || 'claude';
        const claudeBinary = parseCommandBinary(claudeCmd);
        if (claudeBinary && await this.commandExists(claudeBinary)) {
            return { command: claudeCmd, fallback: true };
        }

        return { command: '', fallback: true };
    }

    private async attachFenrusHelperByBlueprint(team: { id: string; name: string; task: string; subtasks: string[] }): Promise<FenrusAttachResult> {
        const runtime = this.getRuntimeConfig();
        if (!runtime.fenrus.enabled) {
            return { attached: false, message: 'Fenrus integration is disabled in settings.' };
        }

        const resolved = await this.resolveFenrusLaunchCommand(runtime);
        if (!resolved.command) {
            return {
                attached: false,
                message: `Neither "${runtime.fenrus.launchCommand}" nor "${runtime.team.workerLaunchCommand}" are available on PATH. Install Codex or Claude CLI.`,
            };
        }

        const actualLaunchCommand = resolved.command;
        const fallbackNote = resolved.fallback
            ? ` (falling back to ${actualLaunchCommand} because ${runtime.fenrus.launchCommand} is unavailable)`
            : '';

        const projectPath = firstWorkspaceFolder() || runtime.projectRoot;
        const initialInstruction = buildFenrusInitialInstruction({
            teamId: team.id,
            teamName: team.name,
            task: team.task,
            subtasks: team.subtasks,
            fenrusName: runtime.fenrus.projectName,
            maxRounds: runtime.fenrus.maxRounds,
            maxBulletsPerTurn: runtime.fenrus.maxBulletsPerTurn,
        });

        // Spawn Fenrus as a managed process
        const launch = buildLocalAgentLaunchSpec({
            cli: actualLaunchCommand,
            prompt: initialInstruction.replace(/\r?\n/g, ' ').replace(/\s+/g, ' ').trim(),
        });
        this.processRegistry.spawn('fenrus-legacy', {
            cli: launch.cli,
            args: launch.args,
            cwd: projectPath,
            role: 'reviewer',
            subtask: 'Co-director oversight',
        });

        const instance = await this.callMcpTool<InstanceCreateResult>('tool_create_instance', {
            project_path: projectPath,
            project_name: runtime.fenrus.projectName,
            launch_command: actualLaunchCommand,
            initial_instruction: initialInstruction,
        }, 45000, runtime);

        if (instance.status !== 'ok') {
            return {
                attached: false,
                message: (instance.msg || 'Fenrus instance creation failed.') + fallbackNote,
            };
        }

        await runPythonFunction<void>({
            pythonPath: runtime.pythonPath,
            modulePath: runtime.mcpDir,
            moduleName: 'wizard_db',
            functionName: 'add_team_member',
            kwargs: {
                team_id: team.id,
                instance_id: instance.instance_id,
                role: runtime.fenrus.role,
                subtask: FENRUS_TEAM_SUBTASK,
            },
            timeoutMs: 10000,
        });

        await runPythonFunction<void>({
            pythonPath: runtime.pythonPath,
            modulePath: runtime.mcpDir,
            moduleName: 'wizard_db',
            functionName: 'set_team_context',
            kwargs: {
                team_id: team.id,
                key: 'fenrus_instance_id',
                value: instance.instance_id,
                priority: 'high',
                source_instance_id: instance.instance_id,
            },
            timeoutMs: 10000,
        });

        return {
            attached: true,
            instanceId: instance.instance_id,
            message: `${runtime.fenrus.projectName} attached as ${runtime.fenrus.role}.${fallbackNote}`,
        };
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
            kwargs: { args },
            timeoutMs,
        });
    }
}
