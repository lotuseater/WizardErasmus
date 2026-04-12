import * as fs from 'fs';
import * as fsp from 'fs/promises';
import * as os from 'os';
import * as path from 'path';
import * as vscode from 'vscode';

import { AgentOutputPanel, AgentTerminalSession, AgentTerminalSnapshot } from './agent-output-panel';
import { AgentInfo, getAgentId, isFenrusAgent, isStaleAgent, TeamData, TeamEvent, TeamSnapshot, summarizeCriticalPath, summarizeTeam } from './team-model';
import { TeamAppChatLine, TeamAppInspectResponse, TeamAppRecentRestoreEntry, TeamAppShellState, TeamAppStartupProfile, TeamAppStartupProfileUpdate } from './team-app-types';
import { disconnectedShellState, shellStateFromInspect, withActiveInstances } from './team-app-shell-state';
import { loadTeamAppSettings } from './team-app-resolver';
import { WizardService } from './wizard-service';
import { WizardShellClient } from './wizard-shell-client';

const CURRENT_TEAM_KEY = 'wizard-erasmus.embedded.currentTeamId';
const SELECTED_AGENT_KEY = 'wizard-erasmus.embedded.selectedAgentId';
const SELECTED_TERMINAL_AGENT_KEY = 'wizard-erasmus.embedded.selectedTerminalAgentId';
const TERMINAL_TRACE_KEY = 'wizard-erasmus.embedded.terminalShowLowSignal';
const STARTUP_PROFILE_KEY = 'wizard-erasmus.embedded.startupProfile';
const MODEL_OVERRIDES_KEY = 'wizard-erasmus.embedded.modelOverrides';
const LAUNCHER_OVERRIDES_KEY = 'wizard-erasmus.embedded.launcherOverrides';
const PERSISTED_SESSION_VERSION = 2;

type LauncherOverride = 'default' | 'codex' | 'claude' | 'claude-code';

interface EmbeddedWizardService {
    getRuntimeConfig(): {
        projectRoot: string;
        fenrus: { projectName: string };
        recovery: { staleMinutes: number };
        team: { workerLaunchCommand: string };
    };
    loadSnapshot(): Promise<TeamSnapshot>;
    createTeam(
        name: string,
        task: string,
        options?: {
            workerLaunchCommand?: string;
            fenrusLaunchCommand?: string;
            workerModel?: string;
            workerReasoningEffort?: string;
            dangerousMode?: boolean;
        },
    ): Promise<{ team_id: string }>;
    sendTeamReminder(team: TeamData, message: string): Promise<void>;
    loadResumePacket(team: TeamData, member: AgentInfo): Promise<Record<string, unknown> | undefined>;
    runHealthCheck(): Promise<unknown>;
    ensureLocalAgentProcess(
        agent: AgentInfo,
        options?: {
            launchCommand?: string;
            prompt?: string;
            model?: string;
            reasoningEffort?: string;
            dangerousMode?: boolean;
            forceRespawn?: boolean;
        },
    ): {
        output: string;
        lineCount?: number;
        status?: string;
        startedAt?: number;
        cli?: string;
        args?: string[];
        cwd?: string;
        role?: string;
        subtask?: string;
        closeStdinOnStart?: boolean;
        onOutput?: vscode.Event<string>;
        onStatusChange?: vscode.Event<string>;
        sendInput(text: string): void;
        kill(): void;
    };
    readonly processRegistry: {
        get(id: string): {
            output: string;
            lineCount?: number;
            startedAt?: number;
            status?: string;
            cli?: string;
            args?: string[];
            cwd?: string;
            role?: string;
            subtask?: string;
            closeStdinOnStart?: boolean;
            onOutput?: vscode.Event<string>;
            onStatusChange?: vscode.Event<string>;
            sendInput(text: string): void;
            kill(): void;
        } | undefined;
        getAll(): Array<{ id: string }>;
        killAll(): void;
    };
}

interface EmbeddedBuildResult {
    state: TeamAppShellState;
    currentTeamId: string;
    selectedAgentId: string;
    selectedTerminalAgentId: string;
    terminalsByAgent: Record<string, string>;
}

interface EmbeddedProcessOutputAnalysis {
    displayText: string;
    hasMeaningfulProgress: boolean;
    waitingForServer: boolean;
    serverWaitMs: number;
}

interface PersistedEmbeddedSession {
    version: number;
    savedAt: number;
    sessionId: string;
    sessionTitle: string;
    taskExcerpt: string;
    phase: string;
    projectPath: string;
    selectedTeamId: string;
    selectedAgentId: string;
    selectedTerminalAgentId: string;
    terminalShowLowSignal: boolean;
    startupProfile: TeamAppStartupProfile;
    modelOverrides: Record<string, string>;
    launcherOverrides: Record<string, LauncherOverride>;
    localChat: TeamAppChatLine[];
    snapshot: TeamSnapshot;
    terminalsByAgent: Record<string, string>;
}

interface EmbeddedSnapshotOptions {
    repoRoot: string;
    runtimePath: string;
    artifactRoot: string;
    startupProfile: TeamAppStartupProfile;
    selectedTeamId: string;
    selectedAgentId: string;
    selectedTerminalAgentId: string;
    terminalShowLowSignal: boolean;
    modelOverrides: Record<string, string>;
    launcherOverrides: Record<string, LauncherOverride>;
    localChat: TeamAppChatLine[];
    recentRestoreEntries: TeamAppRecentRestoreEntry[];
    persistedTerminalsByAgent?: Record<string, string>;
    service: EmbeddedWizardService;
}

function sanitizeFileStem(value: string): string {
    return value.replace(/[^a-zA-Z0-9._-]+/g, '-').replace(/^-+|-+$/g, '') || 'wizard-session';
}

function buildTeamName(prompt: string): string {
    return sanitizeFileStem(prompt.trim().slice(0, 32).toLowerCase());
}

function stringValue(value: unknown): string {
    return typeof value === 'string' ? value : '';
}

function firstWorkspaceProfile(runtime: EmbeddedWizardService['getRuntimeConfig'] extends () => infer T ? T : never): TeamAppStartupProfile {
    return {
        teamMode: 'full',
        launcherPreset: runtime.team.workerLaunchCommand || 'codex',
        fenrusLauncherSelection: 'default',
        fenrusLauncherFollowsSharedProfile: true,
        dangerousMode: true,
        command: runtime.team.workerLaunchCommand || 'codex',
        model: '',
        reasoningEffort: '',
    };
}

function mergedStartupProfile(
    runtime: EmbeddedWizardService['getRuntimeConfig'] extends () => infer T ? T : never,
    persisted: Partial<TeamAppStartupProfile> | undefined,
): TeamAppStartupProfile {
    const defaults = firstWorkspaceProfile(runtime);
    return {
        ...defaults,
        ...(persisted || {}),
        teamMode: stringValue(persisted?.teamMode) || defaults.teamMode,
        launcherPreset: stringValue(persisted?.launcherPreset) || defaults.launcherPreset,
        fenrusLauncherSelection: stringValue(persisted?.fenrusLauncherSelection) || defaults.fenrusLauncherSelection,
        dangerousMode: typeof persisted?.dangerousMode === 'boolean' ? persisted.dangerousMode : defaults.dangerousMode,
        command: stringValue(persisted?.command) || defaults.command,
        model: stringValue(persisted?.model),
        reasoningEffort: stringValue(persisted?.reasoningEffort),
        fenrusLauncherFollowsSharedProfile:
            typeof persisted?.fenrusLauncherFollowsSharedProfile === 'boolean'
                ? persisted.fenrusLauncherFollowsSharedProfile
                : defaults.fenrusLauncherFollowsSharedProfile,
    };
}

function flattenTeams(teams: TeamData[]): TeamData[] {
    const result: TeamData[] = [];
    const visit = (team: TeamData) => {
        result.push(team);
        for (const child of team.sub_teams || []) {
            visit(child);
        }
    };
    for (const team of teams) {
        visit(team);
    }
    return result;
}

function findTeamById(teams: TeamData[], teamId: string): TeamData | undefined {
    for (const team of teams) {
        if (team.id === teamId) {
            return team;
        }
        const child = findTeamById(team.sub_teams || [], teamId);
        if (child) {
            return child;
        }
    }
    return undefined;
}

function collectTeamIds(team: TeamData): Set<string> {
    const result = new Set<string>();
    const visit = (current: TeamData) => {
        result.add(current.id);
        for (const child of current.sub_teams || []) {
            visit(child);
        }
    };
    visit(team);
    return result;
}

function collectTeamMembers(team: TeamData): AgentInfo[] {
    const members: AgentInfo[] = [];
    const visit = (current: TeamData) => {
        members.push(...(current.members || []));
        for (const child of current.sub_teams || []) {
            visit(child);
        }
    };
    visit(team);
    return members;
}

function cloneTeam(team: TeamData): TeamData {
    return {
        ...team,
        members: (team.members || []).map((member) => ({ ...member })),
        beliefs: (team.beliefs || []).map((belief) => ({ ...belief })),
        dependencies: (team.dependencies || []).map((dependency) => ({ ...dependency })),
        context: (team.context || []).map((item) => ({ ...item })),
        sub_teams: (team.sub_teams || []).map((child) => cloneTeam(child)),
    };
}

function latestTeamTimestamp(team: TeamData): number {
    let latest = 0;
    const visit = (current: TeamData) => {
        for (const member of current.members || []) {
            latest = Math.max(latest, member.last_checked || member.created_at || 0);
        }
        for (const child of current.sub_teams || []) {
            visit(child);
        }
    };
    visit(team);
    return latest;
}

function sliceSnapshotToTeam(
    snapshot: TeamSnapshot,
    teamId: string,
    staleAfterMs = 5 * 60 * 1000,
): TeamSnapshot {
    const selectedTeam = teamId ? findTeamById(snapshot.teams, teamId) : undefined;
    if (!selectedTeam) {
        return snapshot;
    }

    const clonedTeam = cloneTeam(selectedTeam);
    const teamIds = collectTeamIds(clonedTeam);
    const memberIds = new Set(collectTeamMembers(clonedTeam).map((member) => getAgentId(member)));
    const metrics = summarizeTeam(clonedTeam, {
        now: snapshot.generatedAt,
        staleAfterMs,
    });

    return {
        ...snapshot,
        teams: [clonedTeam],
        instances: snapshot.instances.filter((instance) => memberIds.has(getAgentId(instance))),
        soloInstances: snapshot.soloInstances.filter((instance) => memberIds.has(getAgentId(instance))),
        events: snapshot.events.filter((event) => teamIds.has(event.team_id)),
        alerts: snapshot.alerts.filter((alert) => !alert.teamId || teamIds.has(alert.teamId)),
        stats: {
            rootTeams: 1,
            totalTeams: metrics.totalTeams,
            totalMembers: collectTeamMembers(clonedTeam).length,
            staleWorkers: metrics.staleWorkers,
            stuckWorkers: metrics.stuckWorkers,
            soloInstances: 0,
            fenrusPresent: metrics.helperCount > 0,
        },
    };
}

function agentReason(member: AgentInfo): string {
    return [
        member.progress,
        member.current_task,
        member.waiting_on_type && member.waiting_on_target
            ? `${member.waiting_on_type}: ${member.waiting_on_target}`
            : member.waiting_on_type || '',
        member.dependency_note,
    ].filter(Boolean).join(' · ');
}

function agentNeedsAttention(member: AgentInfo, staleAfterMs: number): boolean {
    return member.status === 'stuck'
        || member.state === 'error'
        || isStaleAgent(member, Date.now(), staleAfterMs);
}

function launcherPreset(member: AgentInfo, startupProfile: TeamAppStartupProfile, override: LauncherOverride | undefined): string {
    if (override && override !== 'default') {
        return override;
    }
    const launchCommand = stringValue(member.launch_command);
    if (!launchCommand) {
        return startupProfile.launcherPreset;
    }
    const binary = launchCommand.trim().replace(/^"/, '').split(/\s+/)[0]?.replace(/"$/, '') || '';
    return binary || startupProfile.launcherPreset;
}

function commandForPreset(
    preset: string,
    commandOverride: string,
    fallback: string,
): string {
    const trimmedOverride = commandOverride.trim();
    if (trimmedOverride) {
        return trimmedOverride;
    }
    switch (preset) {
        case 'codex':
            return 'codex';
        case 'claude-code':
        case 'claude-legacy':
            return 'claude';
        case 'gemini':
            return 'gemini';
        case 'custom-legacy':
            return fallback;
        default:
            return preset || fallback;
    }
}

function launcherFamilyFromCommand(command: string): string {
    const trimmed = command.trim();
    if (!trimmed) {
        return '';
    }
    const unquoted = trimmed.startsWith('"')
        ? trimmed.slice(1).split('"', 1)[0]
        : trimmed.split(/\s+/, 1)[0];
    const normalized = unquoted.replace(/\\/g, '/').split('/').pop() || unquoted;
    return normalized.replace(/\.[^.]+$/, '').trim().toLowerCase();
}

function workerLaunchCommand(
    startupProfile: TeamAppStartupProfile,
    fallback: string,
): string {
    return commandForPreset(startupProfile.launcherPreset, startupProfile.command, fallback);
}

function agentModel(
    agentId: string,
    startupProfile: TeamAppStartupProfile,
    overrides: Record<string, string>,
): string {
    return stringValue(overrides[agentId]) || startupProfile.model;
}

function fenrusLaunchCommand(
    startupProfile: TeamAppStartupProfile,
    fallback: string,
): string {
    if (startupProfile.fenrusLauncherSelection === 'default') {
        return workerLaunchCommand(startupProfile, fallback);
    }
    return commandForPreset(startupProfile.fenrusLauncherSelection, '', fallback);
}

function processOutput(
    raw: string,
    showLowSignal: boolean,
): string {
    if (showLowSignal) {
        return raw;
    }
    return raw
        .split(/\r?\n/)
        .filter((line) => line.trim())
        .join('\n');
}

function codexStartupLine(line: string): boolean {
    const trimmed = line.trim();
    return trimmed === 'Reading additional input from stdin...'
        || trimmed.startsWith('OpenAI Codex ')
        || trimmed === '--------'
        || trimmed === 'user'
        || trimmed.startsWith('workdir: ')
        || trimmed.startsWith('model: ')
        || trimmed.startsWith('provider: ')
        || trimmed.startsWith('approval: ')
        || trimmed.startsWith('sandbox: ')
        || trimmed.startsWith('reasoning effort: ')
        || trimmed.startsWith('reasoning summaries: ')
        || trimmed.startsWith('session id: ');
}

function codexLowSignalWarningLine(line: string): boolean {
    return line.includes('WARN codex_core::shell_snapshot: Failed to delete shell snapshot')
        || line.includes('WARN codex_core::plugins::manifest: ignoring interface.defaultPrompt')
        || line.includes('WARN codex_core::plugins::manager: failed to warm featured plugin ids cache');
}

function codexProgressSeen(raw: string): boolean {
    const normalized = raw.toLowerCase();
    return normalized.includes('\ncodex\n')
        || normalized.includes('\nexec\n')
        || normalized.includes(' succeeded in ')
        || normalized.includes(' failed in ')
        || normalized.includes("\ni'm ")
        || normalized.includes('\ni’m ');
}

function filterCodexOutput(raw: string): string {
    const lines = raw.split(/\r?\n/);
    const kept: string[] = [];
    let skipPromptEcho = 0;
    let suppressPluginHtml = false;
    for (const line of lines) {
        if (skipPromptEcho > 0) {
            skipPromptEcho -= 1;
            continue;
        }
        if (line.trim() === 'user') {
            skipPromptEcho = 1;
            continue;
        }
        if (line.trim() === 'Operator follow-up:') {
            skipPromptEcho = 1;
            continue;
        }
        if (codexLowSignalWarningLine(line)) {
            suppressPluginHtml = line.includes('failed to warm featured plugin ids cache');
            continue;
        }
        if (suppressPluginHtml) {
            if (/^\d{4}-\d{2}-\d{2}T/.test(line)) {
                suppressPluginHtml = false;
            } else {
                continue;
            }
        }
        if (codexStartupLine(line)) {
            continue;
        }
        kept.push(line);
    }
    return processOutput(kept.join('\n'), false);
}

function analyzeEmbeddedProcessOutput(
    provider: string,
    process: EmbeddedWizardService['processRegistry']['get'] extends (id: string) => infer T ? T : never,
    showLowSignal: boolean,
    persistedOutput = '',
    now = Date.now(),
): EmbeddedProcessOutputAnalysis {
    const raw = process?.output || persistedOutput;
    const normalizedProvider = provider.trim().toLowerCase();
    const filtered = normalizedProvider === 'codex'
        ? filterCodexOutput(raw)
        : processOutput(raw, false);
    const hasMeaningfulProgress = normalizedProvider === 'codex'
        ? codexProgressSeen(raw) || filtered.length > 0
        : filtered.length > 0;
    const processStatus = String(process?.status || '').trim().toLowerCase();
    const processIsLive = Boolean(process) && processStatus !== 'done' && processStatus !== 'error' && processStatus !== 'stopped';
    const waitingForServer = processIsLive && !hasMeaningfulProgress;
    const serverWaitMs = waitingForServer && typeof process?.startedAt === 'number'
        ? Math.max(0, now - process.startedAt)
        : 0;
    let displayText = showLowSignal ? raw : filtered;
    if (!showLowSignal && waitingForServer && !displayText.trim()) {
        displayText = normalizedProvider === 'codex'
            ? 'Waiting for local Codex worker to report progress...\nStartup logs are hidden while trace filtering is on.'
            : 'Waiting for the local worker to report progress...';
    }
    return {
        displayText,
        hasMeaningfulProgress,
        waitingForServer,
        serverWaitMs,
    };
}

function agentLaunchCommand(
    member: AgentInfo,
    startupProfile: TeamAppStartupProfile,
    override: LauncherOverride | undefined,
    fallback: string,
): string {
    if (override && override !== 'default') {
        return commandForPreset(override, '', fallback);
    }
    const existing = stringValue(member.launch_command).trim();
    if (existing) {
        return existing;
    }
    return workerLaunchCommand(startupProfile, fallback);
}

function codexFollowUpPrompt(member: AgentInfo, text: string): string {
    const assignment = stringValue(member.subtask).trim();
    if (!assignment) {
        return text;
    }
    return `${assignment}\n\nOperator follow-up:\n${text}`;
}

function senderForEvent(event: TeamEvent): string {
    if (event.instance_id) {
        return event.instance_id;
    }
    if (event.source) {
        return event.source;
    }
    return 'Wizard';
}

function isFenrusAgentId(agentId: string): boolean {
    return /^fenrus(?:-|$)/i.test(agentId.trim());
}

function flattenAgentNodes(agents: TeamAppShellState['agents']): TeamAppShellState['agents'][number][] {
    const flattened: TeamAppShellState['agents'][number][] = [];
    const visit = (nodes: TeamAppShellState['agents']) => {
        for (const node of nodes) {
            flattened.push(node);
            visit(node.children);
        }
    };
    visit(agents);
    return flattened;
}

function selectedTerminalSnapshot(state: TeamAppShellState, agentId: string): AgentTerminalSnapshot {
    const node = flattenAgentNodes(state.agents).find((candidate) => candidate.id === agentId);
    const details = state.selectedAgentDetails?.agentId === agentId
        ? state.selectedAgentDetails
        : undefined;
    const title = details?.title || node?.title || agentId || 'Agent Terminal';
    const status = details?.status || node?.status || state.phase || 'idle';
    const output = state.terminalBody || '';
    return {
        agentId,
        title,
        role: '',
        subtask: details?.assignment || node?.assignment || '',
        mode: 'relay',
        modeLabel: 'Shell relay',
        tone: new Set(['blocked', 'error', 'failed']).has(status.trim().toLowerCase())
            ? 'attention'
            : new Set(['assigned', 'planning', 'reviewing', 'waiting']).has(status.trim().toLowerCase())
                ? 'watch'
                : output.trim()
                    ? 'healthy'
                    : 'idle',
        status,
        statusDetail: details?.statusReason || node?.statusReason || '',
        provider: details?.provider || node?.provider || '',
        backend: details?.backend || node?.backend || '',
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
        relayHint: 'This terminal follows the shell-selected lane. It can relay input, but stop/restart stay disabled when no live local process is attached.',
        emptyText: agentId
            ? 'No terminal transcript is available for this lane yet.'
            : 'Select an agent terminal before opening Agent Terminal.',
    };
}

function summaryText(team: TeamData | undefined, snapshot: TeamSnapshot, teamEvents: TeamEvent[]): string {
    if (!team) {
        if (snapshot.alerts.length > 0) {
            return snapshot.alerts.slice(0, 3).map((alert) => alert.message).join('\n');
        }
        return 'Start a session here to keep the full Wizard chat, summary, and terminal context inside VS Code.';
    }

    const parts: string[] = [];
    if (team.task) {
        parts.push(team.task);
    }
    const criticalPath = summarizeCriticalPath(team);
    if (criticalPath.length > 0) {
        parts.push(`Critical path: ${criticalPath.join(' -> ')}`);
    }
    const recentTeamEvents = teamEvents.slice(-3).map((event) => event.summary).filter(Boolean);
    if (recentTeamEvents.length > 0) {
        parts.push(`Recent activity: ${recentTeamEvents.join(' | ')}`);
    }
    const teamAlerts = snapshot.alerts
        .filter((alert) => !alert.teamId || alert.teamId === team.id)
        .slice(0, 3)
        .map((alert) => alert.message);
    if (teamAlerts.length > 0) {
        parts.push(`Attention: ${teamAlerts.join(' | ')}`);
    }
    return parts.filter(Boolean).join('\n\n');
}

function buildSyntheticActiveInstances(snapshot: TeamSnapshot, artifactRoot: string) {
    return snapshot.teams.map((team) => {
        const stem = sanitizeFileStem(team.id || team.name);
        return {
            runtime_mode: 'extension' as const,
            instance_id: team.id,
            session_id: team.id,
            automation_prefix: 'extension-local',
            pid: process.pid,
            hwnd: 0,
            phase: team.status || 'idle',
            cmd_path: path.join(artifactRoot, `${stem}.cmd.json`),
            resp_path: path.join(artifactRoot, `${stem}.resp.jsonl`),
            events_path: path.join(artifactRoot, `${stem}.events.jsonl`),
            artifact_dir: artifactRoot,
            run_artifact_dir: path.join(artifactRoot, 'runs'),
            run_log_path: path.join(artifactRoot, `${stem}.run.log`),
            restore_state_path: path.join(artifactRoot, `${stem}.restore.json`),
            heartbeat_ts: snapshot.generatedAt,
            last_activity_ts: latestTeamTimestamp(team) || snapshot.generatedAt,
        };
    });
}

function buildEmbeddedInspect(snapshot: TeamSnapshot, options: EmbeddedSnapshotOptions): EmbeddedBuildResult {
    const runtime = options.service.getRuntimeConfig();
    const flatTeams = flattenTeams(snapshot.teams);
    const currentTeam = findTeamById(snapshot.teams, options.selectedTeamId) || snapshot.teams[0];
    const currentTeamId = currentTeam?.id || '';
    const teamIds = currentTeam ? collectTeamIds(currentTeam) : new Set<string>();
    const teamMembers = currentTeam ? collectTeamMembers(currentTeam) : [];
    const staleAfterMs = runtime.recovery.staleMinutes * 60 * 1000;
    const erasmusAgent = teamMembers.find((member) => getAgentId(member) === 'erasmus');
    const teamEvents = snapshot.events
        .filter((event) => !currentTeam || teamIds.has(event.team_id))
        .sort((left, right) => left.created_at - right.created_at);

    const localChat = options.localChat;
    const eventChat: TeamAppChatLine[] = teamEvents.slice(-18).map((event) => ({
        sender: senderForEvent(event),
        text: event.summary,
        planRelated: /plan|review|task|bootstrap/i.test(event.event_type),
    }));
    const chat = [...eventChat, ...localChat].slice(-24);

    const selectedAgentId = options.selectedAgentId && teamMembers.some((member) => getAgentId(member) === options.selectedAgentId)
        ? options.selectedAgentId
        : (erasmusAgent ? getAgentId(erasmusAgent) : (teamMembers[0] ? getAgentId(teamMembers[0]) : ''));
    const selectedTerminalAgentId = options.selectedTerminalAgentId && teamMembers.some((member) => getAgentId(member) === options.selectedTerminalAgentId)
        ? options.selectedTerminalAgentId
        : selectedAgentId;

    const treeChildrenByAgent: Record<string, string[]> = {};
    const agentStatusByAgent: Record<string, string> = {};
    const agentStatusReasonByAgent: Record<string, string> = {};
    const agentNeedsAttentionByAgent: Record<string, boolean> = {};
    const agentAttentionSummaryByAgent: Record<string, string> = {};
    const activeProviderByAgent: Record<string, string> = {};
    const sessionBackendByAgent: Record<string, string> = {};
    const agentApprovalStateByAgent: Record<string, string> = {};
    const agentProtocolStateByAgent: Record<string, string> = {};
    const agentWaitingForServerByAgent: Record<string, boolean> = {};
    const agentServerWaitMsByAgent: Record<string, number> = {};
    const desiredLaunchProfileByAgent: Record<string, Record<string, unknown>> = {};
    const workerSubplanStates: Record<string, Record<string, unknown>> = {};
    const terminalsByAgent: Record<string, string> = {};
    const pendingResumeAgents: Array<Record<string, unknown>> = [];

    const erasmusChildren: string[] = [];
    const now = Date.now();
    for (const member of teamMembers) {
        const agentId = getAgentId(member);
        const needsAttention = agentNeedsAttention(member, staleAfterMs);
        const reason = agentReason(member);
        const latestEvent = [...teamEvents].reverse().find((event) => event.instance_id === agentId);
        const override = options.launcherOverrides[agentId];
        const preset = launcherPreset(member, options.startupProfile, override);
        const model = options.modelOverrides[agentId] || options.startupProfile.model;
        const localProcess = options.service.processRegistry.get(agentId);
        const outputAnalysis = analyzeEmbeddedProcessOutput(
            preset,
            localProcess,
            options.terminalShowLowSignal,
            stringValue(options.persistedTerminalsByAgent?.[agentId]),
            now,
        );
        treeChildrenByAgent[agentId] = [];
        agentStatusByAgent[agentId] = stringValue(member.status || member.state) || 'idle';
        agentStatusReasonByAgent[agentId] = reason || (
            outputAnalysis.waitingForServer
                ? 'Waiting for the local worker to report progress.'
                : ''
        );
        agentNeedsAttentionByAgent[agentId] = needsAttention;
        agentAttentionSummaryByAgent[agentId] = needsAttention ? (reason || 'Review this local agent before continuing.') : '';
        activeProviderByAgent[agentId] = preset;
        sessionBackendByAgent[agentId] = localProcess ? 'local-process' : 'stored-state';
        agentApprovalStateByAgent[agentId] = localProcess
            ? (outputAnalysis.waitingForServer ? 'starting locally' : 'running locally')
            : '';
        agentProtocolStateByAgent[agentId] = needsAttention
            ? 'needs attention'
            : (outputAnalysis.waitingForServer ? 'waiting for local progress' : (agentStatusByAgent[agentId] || ''));
        agentWaitingForServerByAgent[agentId] = outputAnalysis.waitingForServer;
        agentServerWaitMsByAgent[agentId] = outputAnalysis.serverWaitMs;
        desiredLaunchProfileByAgent[agentId] = {
            preset,
            model,
            reasoning_effort: options.startupProfile.reasoningEffort,
            use_default: !options.modelOverrides[agentId] && (!override || override === 'default'),
            follow_default_launcher: !override || override === 'default',
        };
        workerSubplanStates[agentId] = {
            assignment: stringValue(member.subtask),
            erasmus_review: latestEvent?.summary || '',
            fenrus_review: '',
        };
        terminalsByAgent[agentId] = outputAnalysis.displayText;
        if (needsAttention) {
            pendingResumeAgents.push({
                agent_id: agentId,
                wait_for_network: false,
                automatic_retry: false,
                resume_attempts: 0,
                detail: reason || 'This local agent looks stale and may need a resume nudge.',
            });
        }
        if (erasmusAgent
            && agentId !== getAgentId(erasmusAgent)
            && !isFenrusAgent(member, runtime.fenrus.projectName)
            && !isFenrusAgentId(agentId)) {
            erasmusChildren.push(agentId);
        }
    }
    if (erasmusAgent) {
        treeChildrenByAgent[getAgentId(erasmusAgent)] = erasmusChildren;
    }

    const openIncidentCount = pendingResumeAgents.length;
    const latestEvent = teamEvents.length > 0 ? teamEvents[teamEvents.length - 1] : undefined;
    const activeInstances = buildSyntheticActiveInstances(snapshot, options.artifactRoot);
    const inspect: TeamAppInspectResponse = {
        status: 'ok',
        chat,
        summary_text: summaryText(currentTeam, snapshot, teamEvents),
        terminals_by_agent: terminalsByAgent,
        snapshot: {
            session_title: currentTeam?.name || 'In-Editor Wizard Runtime',
            phase: currentTeam?.status || (flatTeams.length > 0 ? 'active' : 'idle'),
            prompt: currentTeam?.task || '',
            team_mode: options.startupProfile.teamMode,
            default_profile: {
                preset: options.startupProfile.launcherPreset,
                dangerous_mode: options.startupProfile.dangerousMode,
                command: options.startupProfile.command,
                model: options.startupProfile.model,
                reasoning_effort: options.startupProfile.reasoningEffort,
            },
            fenrus_launcher_selection: options.startupProfile.fenrusLauncherSelection,
            fenrus_launcher_follows_shared_profile: options.startupProfile.fenrusLauncherFollowsSharedProfile,
            selected_agent: selectedAgentId,
            selected_terminal_id: selectedTerminalAgentId,
            tree_children_by_agent: treeChildrenByAgent,
            agent_status_by_agent: agentStatusByAgent,
            agent_status_reason_by_agent: agentStatusReasonByAgent,
            agent_needs_attention_by_agent: agentNeedsAttentionByAgent,
            agent_attention_summary_by_agent: agentAttentionSummaryByAgent,
            active_provider_by_agent: activeProviderByAgent,
            session_backend_by_agent: sessionBackendByAgent,
            agent_approval_state_by_agent: agentApprovalStateByAgent,
            agent_protocol_state_by_agent: agentProtocolStateByAgent,
            agent_waiting_for_server_by_agent: agentWaitingForServerByAgent,
            agent_server_wait_ms_by_agent: agentServerWaitMsByAgent,
            desired_launch_profile_by_agent: desiredLaunchProfileByAgent,
            worker_subplan_states: workerSubplanStates,
            completion_review_states: {},
            recent_restore_sessions: options.recentRestoreEntries.map((entry) => ({
                state_path: entry.statePath,
                run_dir: entry.runDir,
                session_id: entry.sessionId,
                session_title: entry.sessionTitle,
                task_excerpt: entry.taskExcerpt,
                phase: entry.phase,
                saved_at: entry.savedAt,
                project_path: entry.projectPath,
                session_pid: entry.sessionPid,
                shutdown_state: entry.shutdownState,
            })),
            pending_resumes: pendingResumeAgents.length,
            pending_resume_agents: pendingResumeAgents,
            open_incident_count: openIncidentCount,
            network_available: true,
            watchdog_state: {
                state: openIncidentCount > 0 ? 'attention' : 'healthy',
                open_incident_count: openIncidentCount,
                network_available: true,
                network_probe_failures: 0,
                state_audit_running: false,
            },
            health: {
                network_available: true,
                network_probe_failures: 0,
                watchdog: {
                    state: openIncidentCount > 0 ? 'attention' : 'healthy',
                },
            },
            agents: teamMembers.length,
            automation_prefix: 'extension-local',
            recent_result_summary: teamEvents.slice(-1).map((event) => event.summary).join(''),
            project_summary: [
                `${snapshot.stats.totalTeams} teams`,
                `${snapshot.stats.totalMembers} tracked agents`,
                `${snapshot.stats.staleWorkers} stale`,
                `${snapshot.stats.stuckWorkers} stuck`,
            ].join(' · '),
            last_activity_event: latestEvent?.event_type || '',
            last_activity_detail: latestEvent?.summary || '',
            terminal_show_low_signal: options.terminalShowLowSignal,
            active_instance_count: activeInstances.length,
            instance_id: currentTeamId,
            session_id: currentTeamId,
        },
    };

    const state = withActiveInstances(shellStateFromInspect({
        repoRoot: options.repoRoot,
        runtimeMode: 'extension',
        runtimePath: options.runtimePath,
        automationPrefix: 'extension-local',
    }, inspect), activeInstances);

    return {
        state,
        currentTeamId,
        selectedAgentId: state.selectedAgentId,
        selectedTerminalAgentId: state.selectedTerminalAgentId,
        terminalsByAgent,
    };
}

export class EmbeddedWizardClient implements WizardShellClient {
    private readonly stateEmitter = new vscode.EventEmitter<TeamAppShellState>();
    private readonly localChatByTeam = new Map<string, TeamAppChatLine[]>();
    private readonly runtimePath: string;
    private currentState: TeamAppShellState;
    private selectedTeamId: string;
    private selectedAgentId: string;
    private selectedTerminalAgentId: string;
    private terminalShowLowSignal: boolean;
    private startupProfile: TeamAppStartupProfile;
    private modelOverrides: Record<string, string>;
    private launcherOverrides: Record<string, LauncherOverride>;
    private restoredSnapshot: TeamSnapshot | undefined;
    private restoredTerminalsByAgent: Record<string, string> = {};
    private lastSnapshot: TeamSnapshot | undefined;
    private lastTerminalsByAgent: Record<string, string> = {};
    private lastPersistedSignature = '';
    private activated = false;
    private manuallyDetached = false;

    constructor(
        private readonly context: vscode.ExtensionContext,
        private readonly output: vscode.OutputChannel,
        private readonly service: EmbeddedWizardService = new WizardService(context),
    ) {
        const runtime = this.service.getRuntimeConfig();
        this.runtimePath = context.extensionPath || runtime.projectRoot;
        this.selectedTeamId = context.workspaceState.get<string>(CURRENT_TEAM_KEY, '');
        this.selectedAgentId = context.workspaceState.get<string>(SELECTED_AGENT_KEY, '');
        this.selectedTerminalAgentId = context.workspaceState.get<string>(SELECTED_TERMINAL_AGENT_KEY, '');
        this.terminalShowLowSignal = context.workspaceState.get<boolean>(TERMINAL_TRACE_KEY, false);
        this.startupProfile = mergedStartupProfile(
            runtime,
            context.workspaceState.get<Partial<TeamAppStartupProfile> | undefined>(STARTUP_PROFILE_KEY, undefined),
        );
        this.modelOverrides = context.workspaceState.get<Record<string, string>>(MODEL_OVERRIDES_KEY, {});
        this.launcherOverrides = context.workspaceState.get<Record<string, LauncherOverride>>(LAUNCHER_OVERRIDES_KEY, {});
        this.currentState = disconnectedShellState(runtime.projectRoot, 'extension', this.runtimePath, 'Start the in-editor Wizard runtime to keep chat, summary, and terminals inside VS Code.');
    }

    readonly onDidChangeState = this.stateEmitter.event;

    dispose(): void {
        this.service.processRegistry.killAll();
        this.stateEmitter.dispose();
    }

    getState(): TeamAppShellState {
        return this.currentState;
    }

    private disconnectedEmbeddedState(
        runtime: ReturnType<EmbeddedWizardService['getRuntimeConfig']>,
        message: string,
    ): TeamAppShellState {
        const state = disconnectedShellState(
            runtime.projectRoot,
            'extension',
            this.runtimePath,
            message,
        );
        state.startupProfile = {
            ...this.startupProfile,
        };
        state.terminalShowLowSignal = this.terminalShowLowSignal;
        return state;
    }

    private async selectedTeamMember(agentId: string): Promise<AgentInfo | undefined> {
        const snapshot = await this.loadAvailableSnapshot();
        const team = findTeamById(snapshot.teams, this.selectedTeamId) || snapshot.teams[0];
        return team
            ? collectTeamMembers(team).find((candidate) => getAgentId(candidate) === agentId)
            : undefined;
    }

    private async buildAgentTerminalSession(state: TeamAppShellState): Promise<AgentTerminalSession | undefined> {
        const targetId = state.selectedTerminalAgentId || state.selectedAgentId;
        if (!targetId) {
            return {
                key: 'empty',
                snapshot: selectedTerminalSnapshot(state, ''),
                refresh: async () => {
                    await this.refresh({ autoLaunch: false });
                },
                toggleTrace: async (enabled: boolean) => {
                    await this.setTerminalLowSignal(enabled);
                },
            };
        }

        const process = this.service.processRegistry.get(targetId);
        if (process) {
            const snapshot = selectedTerminalSnapshot(state, targetId);
            const launchCommand = process.cli
                ? [process.cli, ...(Array.isArray(process.args) ? process.args : [])].join(' ').trim()
                : '';
            return {
                key: `local:${targetId}:${process.startedAt || 0}`,
                snapshot: {
                    ...snapshot,
                    mode: 'local-live',
                    modeLabel: 'Local live terminal',
                    tone: new Set(['error', 'failed', 'blocked', 'stopped']).has(String(process.status || '').trim().toLowerCase())
                        ? 'attention'
                        : new Set(['starting', 'assigned', 'reviewing']).has(String(process.status || '').trim().toLowerCase())
                            ? 'watch'
                            : 'healthy',
                    status: String(process.status || snapshot.status || 'running'),
                    statusDetail: snapshot.statusDetail || snapshot.subtask,
                    backend: snapshot.backend || 'local-process',
                    cwd: String(process.cwd || ''),
                    launchCommand,
                    output: process.output || '',
                    lineCount: typeof process.lineCount === 'number'
                        ? process.lineCount
                        : (process.output || '').trim()
                            ? (process.output || '').split(/\r?\n/).length
                            : 0,
                    canSendInput: String(process.status || '').trim().toLowerCase() === 'running',
                    canStop: new Set(['running', 'starting']).has(String(process.status || '').trim().toLowerCase()),
                    canRestart: true,
                    canRefresh: true,
                    canToggleTrace: true,
                    relayHint: '',
                    emptyText: 'Waiting for local agent output...',
                },
                onOutput: process.onOutput,
                onDidInvalidate: process.onStatusChange,
                sendInput: (text: string) => {
                    process.sendInput(text);
                },
                stop: () => {
                    process.kill();
                },
                restart: async () => {
                    const member = await this.selectedTeamMember(targetId);
                    if (!member) {
                        return;
                    }
                    const runtime = this.service.getRuntimeConfig();
                    const launchCommandForAgent = agentLaunchCommand(
                        member,
                        this.startupProfile,
                        this.launcherOverrides[targetId],
                        runtime.team.workerLaunchCommand || 'codex',
                    );
                    this.service.ensureLocalAgentProcess(member, {
                        forceRespawn: true,
                        launchCommand: launchCommandForAgent,
                        prompt: member.subtask || 'Report your current status.',
                        model: agentModel(targetId, this.startupProfile, this.modelOverrides),
                        reasoningEffort: this.startupProfile.reasoningEffort,
                        dangerousMode: this.startupProfile.dangerousMode,
                    });
                },
                refresh: async () => {
                    await this.refresh({ autoLaunch: false });
                },
                toggleTrace: async (enabled: boolean) => {
                    await this.setTerminalLowSignal(enabled);
                },
            };
        }

        const snapshot = selectedTerminalSnapshot(state, targetId);
        return {
            key: `relay:${targetId}:${state.terminalShowLowSignal ? 'trace' : 'filtered'}`,
            snapshot,
            sendInput: async (text: string) => {
                await this.sendTerminalText(text, targetId);
            },
            refresh: async () => {
                await this.refresh({ autoLaunch: false });
            },
            toggleTrace: async (enabled: boolean) => {
                await this.setTerminalLowSignal(enabled);
            },
        };
    }

    async launchRuntime(): Promise<TeamAppShellState> {
        this.activated = true;
        this.manuallyDetached = false;
        return this.refresh({ autoLaunch: false });
    }

    async launchInstance(_target?: string): Promise<TeamAppShellState> {
        return this.launchRuntime();
    }

    async attachToActiveInstance(instanceId?: string): Promise<TeamAppShellState> {
        if (instanceId) {
            this.selectedTeamId = instanceId;
            await this.context.workspaceState.update(CURRENT_TEAM_KEY, this.selectedTeamId);
        }
        this.manuallyDetached = false;
        this.activated = true;
        return this.refresh({ autoLaunch: false });
    }

    async closeRuntime(_force = false): Promise<TeamAppShellState> {
        await this.persistEmbeddedSession(this.currentState).catch(() => undefined);
        this.service.processRegistry.killAll();
        const runtime = this.service.getRuntimeConfig();
        this.manuallyDetached = true;
        this.activated = false;
        const disconnected = this.disconnectedEmbeddedState(
            runtime,
            'The in-editor Wizard runtime is paused. Start it again from the shell whenever you want to continue here.',
        );
        return this.updateState(disconnected);
    }

    async refresh(options: { autoLaunch?: boolean } = {}): Promise<TeamAppShellState> {
        if (options.autoLaunch) {
            this.activated = true;
            this.manuallyDetached = false;
        }
        const runtime = this.service.getRuntimeConfig();
        let liveSnapshot: TeamSnapshot;
        try {
            liveSnapshot = await this.service.loadSnapshot();
        } catch (error) {
            const fallback = this.disconnectedEmbeddedState(
                runtime,
                'The in-editor Wizard runtime could not refresh its local state.',
            );
            fallback.lastError = error instanceof Error ? error.message : String(error);
            return this.updateState(fallback);
        }
        const snapshot = this.snapshotForRefresh(liveSnapshot);
        const usingRestoredSnapshot = snapshot === this.restoredSnapshot;

        const activeInstances = buildSyntheticActiveInstances(
            snapshot,
            path.resolve(loadTeamAppSettings(this.context).artifactRoot || runtime.projectRoot),
        );
        const recentRestoreEntries = await this.readRecentRestoreEntries();
        const liveProcessCount = this.service.processRegistry.getAll().length;
        const hasEmbeddedState = snapshot.teams.length > 0 || liveProcessCount > 0;
        if (this.manuallyDetached && !options.autoLaunch) {
            return this.updateState(withActiveInstances(
                this.disconnectedEmbeddedState(
                    runtime,
                    'The in-editor Wizard runtime is paused. Start it again from the shell whenever you want to continue here.',
                ),
                activeInstances,
            ));
        }
        if (!this.activated && !hasEmbeddedState) {
            return this.updateState(withActiveInstances(
                this.disconnectedEmbeddedState(
                    runtime,
                    'Start the in-editor Wizard runtime to keep chat, summary, and terminals inside VS Code.',
                ),
                activeInstances,
            ));
        }
        if (this.activated
            && !usingRestoredSnapshot
            && !this.selectedTeamId
            && liveProcessCount == 0
            && snapshot.teams.length > 0) {
            return this.updateState(withActiveInstances(
                this.disconnectedEmbeddedState(
                    runtime,
                    'Start a new in-editor Wizard session or attach one of the available local sessions below.',
                ),
                activeInstances,
            ));
        }

        const currentTeam = findTeamById(snapshot.teams, this.selectedTeamId) || snapshot.teams[0];
        const localChat = currentTeam ? (this.localChatByTeam.get(currentTeam.id) || []) : [];
        const built = buildEmbeddedInspect(snapshot, {
            repoRoot: runtime.projectRoot,
            runtimePath: this.runtimePath,
            artifactRoot: path.resolve(loadTeamAppSettings(this.context).artifactRoot || runtime.projectRoot),
            startupProfile: this.startupProfile,
            selectedTeamId: this.selectedTeamId,
            selectedAgentId: this.selectedAgentId,
            selectedTerminalAgentId: this.selectedTerminalAgentId,
            terminalShowLowSignal: this.terminalShowLowSignal,
            modelOverrides: this.modelOverrides,
            launcherOverrides: this.launcherOverrides,
            localChat,
            recentRestoreEntries,
            persistedTerminalsByAgent: usingRestoredSnapshot ? this.restoredTerminalsByAgent : undefined,
            service: this.service,
        });
        this.lastSnapshot = snapshot;
        this.lastTerminalsByAgent = built.terminalsByAgent;
        this.selectedTeamId = built.currentTeamId;
        this.selectedAgentId = built.selectedAgentId;
        this.selectedTerminalAgentId = built.selectedTerminalAgentId;
        await Promise.all([
            this.context.workspaceState.update(CURRENT_TEAM_KEY, this.selectedTeamId || null),
            this.context.workspaceState.update(SELECTED_AGENT_KEY, this.selectedAgentId || null),
            this.context.workspaceState.update(SELECTED_TERMINAL_AGENT_KEY, this.selectedTerminalAgentId || null),
        ]);
        return this.updateState(built.state);
    }

    async submitInitialPrompt(prompt: string): Promise<TeamAppShellState> {
        this.activated = true;
        this.manuallyDetached = false;
        this.restoredSnapshot = undefined;
        this.restoredTerminalsByAgent = {};
        const runtime = this.service.getRuntimeConfig();
        const created = await this.service.createTeam(buildTeamName(prompt), prompt, {
            workerLaunchCommand: workerLaunchCommand(this.startupProfile, runtime.team.workerLaunchCommand || 'codex'),
            fenrusLaunchCommand: fenrusLaunchCommand(this.startupProfile, runtime.team.workerLaunchCommand || 'codex'),
            workerModel: this.startupProfile.model,
            workerReasoningEffort: this.startupProfile.reasoningEffort,
            dangerousMode: this.startupProfile.dangerousMode,
        });
        this.selectedTeamId = created.team_id;
        this.appendLocalChat(created.team_id, {
            sender: 'Operator',
            text: prompt,
            planRelated: true,
        });
        return this.refresh({ autoLaunch: false });
    }

    async submitFollowUp(prompt: string): Promise<TeamAppShellState> {
        const snapshot = await this.loadAvailableSnapshot();
        const team = findTeamById(snapshot.teams, this.selectedTeamId) || snapshot.teams[0];
        if (!team) {
            return this.submitInitialPrompt(prompt);
        }
        await this.service.sendTeamReminder(team, prompt);
        this.appendLocalChat(team.id, {
            sender: 'Operator',
            text: prompt,
            planRelated: true,
        });
        return this.refresh({ autoLaunch: false });
    }

    async restoreSession(_statePath: string): Promise<TeamAppShellState> {
        await this.restoreEmbeddedSession(_statePath);
        this.activated = true;
        this.manuallyDetached = false;
        return this.refresh({ autoLaunch: false });
    }

    async selectAgent(agentId: string, switchToTerminal = true): Promise<TeamAppShellState> {
        this.selectedAgentId = agentId;
        if (switchToTerminal) {
            this.selectedTerminalAgentId = agentId;
        }
        await Promise.all([
            this.context.workspaceState.update(SELECTED_AGENT_KEY, this.selectedAgentId),
            this.context.workspaceState.update(SELECTED_TERMINAL_AGENT_KEY, this.selectedTerminalAgentId),
        ]);
        return this.refresh({ autoLaunch: false });
    }

    async selectTerminalAgent(agentId: string): Promise<TeamAppShellState> {
        this.selectedTerminalAgentId = agentId;
        await this.context.workspaceState.update(SELECTED_TERMINAL_AGENT_KEY, this.selectedTerminalAgentId);
        return this.refresh({ autoLaunch: false });
    }

    async openAgentTerminal(agentId?: string): Promise<TeamAppShellState> {
        const targetId = agentId || this.selectedTerminalAgentId || this.selectedAgentId;
        if (!targetId) {
            throw new Error('Select an agent before opening the Agent Terminal.');
        }
        await this.selectAgent(targetId, true);
        const member = await this.selectedTeamMember(targetId);
        if (member && !this.service.processRegistry.get(targetId)) {
            const runtime = this.service.getRuntimeConfig();
            const launchCommand = agentLaunchCommand(
                member,
                this.startupProfile,
                this.launcherOverrides[targetId],
                runtime.team.workerLaunchCommand || 'codex',
            );
            this.service.ensureLocalAgentProcess(member, {
                launchCommand,
                prompt: member.subtask || 'Report your current status.',
                model: agentModel(targetId, this.startupProfile, this.modelOverrides),
                reasoningEffort: this.startupProfile.reasoningEffort,
                dangerousMode: this.startupProfile.dangerousMode,
            });
        }
        AgentOutputPanel.openShared(this.context, this, (state) => this.buildAgentTerminalSession(state));
        return this.getState();
    }

    async inspectAgentTerminal(_agentId?: string): Promise<Record<string, unknown>> {
        return AgentOutputPanel.inspect();
    }

    async sendTerminalText(text: string, agentId?: string): Promise<TeamAppShellState> {
        const targetId = agentId || this.selectedTerminalAgentId || this.selectedAgentId;
        if (!targetId) {
            throw new Error('Select a local agent before sending terminal input.');
        }
        const snapshot = await this.loadAvailableSnapshot();
        const team = findTeamById(snapshot.teams, this.selectedTeamId) || snapshot.teams[0];
        const member = team ? collectTeamMembers(team).find((candidate) => getAgentId(candidate) === targetId) : undefined;
        const runtime = this.service.getRuntimeConfig();
        const launchCommand = member
            ? agentLaunchCommand(
                member,
                this.startupProfile,
                this.launcherOverrides[targetId],
                runtime.team.workerLaunchCommand || 'codex',
            )
            : '';
        const launcherFamily = launcherFamilyFromCommand(launchCommand);
        if (member && launcherFamily === 'codex') {
            this.service.ensureLocalAgentProcess(member, {
                forceRespawn: true,
                launchCommand,
                prompt: codexFollowUpPrompt(member, text),
                model: agentModel(targetId, this.startupProfile, this.modelOverrides),
                reasoningEffort: this.startupProfile.reasoningEffort,
                dangerousMode: this.startupProfile.dangerousMode,
            });
            return this.refresh({ autoLaunch: false });
        }
        const process = this.service.processRegistry.get(targetId)
            || (member
                ? this.service.ensureLocalAgentProcess(member, {
                    launchCommand,
                    prompt: member.subtask || 'Report your current status.',
                    model: agentModel(targetId, this.startupProfile, this.modelOverrides),
                    reasoningEffort: this.startupProfile.reasoningEffort,
                    dangerousMode: this.startupProfile.dangerousMode,
                })
                : undefined);
        if (!process) {
            throw new Error(`No live local terminal is attached to "${targetId}" yet.`);
        }
        process.sendInput(text);
        return this.refresh({ autoLaunch: false });
    }

    async setAgentModelOverride(model: string, agentId?: string): Promise<TeamAppShellState> {
        const targetId = agentId || this.selectedAgentId || this.selectedTerminalAgentId;
        if (!targetId) {
            throw new Error('Select an agent before setting a model override.');
        }
        this.modelOverrides[targetId] = model;
        await this.context.workspaceState.update(MODEL_OVERRIDES_KEY, this.modelOverrides);
        return this.refresh({ autoLaunch: false });
    }

    async setTerminalLowSignal(enabled: boolean): Promise<TeamAppShellState> {
        this.terminalShowLowSignal = enabled;
        await this.context.workspaceState.update(TERMINAL_TRACE_KEY, enabled);
        return this.refresh({ autoLaunch: false });
    }

    async setStartupProfile(update: TeamAppStartupProfileUpdate): Promise<TeamAppShellState> {
        this.startupProfile = {
            ...this.startupProfile,
            ...update,
            fenrusLauncherFollowsSharedProfile:
                typeof update.fenrusLauncherSelection === 'string'
                    ? update.fenrusLauncherSelection === 'default'
                    : this.startupProfile.fenrusLauncherFollowsSharedProfile,
        };
        await this.context.workspaceState.update(STARTUP_PROFILE_KEY, this.startupProfile);
        return this.refresh({ autoLaunch: false });
    }

    async approvePendingTrust(): Promise<TeamAppShellState> {
        throw new Error('Project trust prompts are handled by the standalone Team App runtime, not the extension-local Wizard runtime.');
    }

    async requestProjectTrust(): Promise<TeamAppShellState> {
        throw new Error('Project trust prompts are handled by the standalone Team App runtime, not the extension-local Wizard runtime.');
    }

    async invokeRuntimeAction(action: string, _timeoutMs?: number): Promise<TeamAppShellState> {
        const snapshot = await this.loadAvailableSnapshot();
        const team = findTeamById(snapshot.teams, this.selectedTeamId) || snapshot.teams[0];
        const members = team ? collectTeamMembers(team) : [];

        switch (action) {
            case 'force_oversight':
                if (team) {
                    await this.service.sendTeamReminder(
                        team,
                        'Please perform a fresh oversight pass and summarize blockers, risks, and next steps for this session.',
                    );
                    this.appendLocalChat(team.id, {
                        sender: 'Operator',
                        text: 'Requested a fresh oversight pass.',
                    });
                }
                break;
            case 'health_check':
                await this.service.runHealthCheck();
                break;
            case 'resume_pending_agents':
                if (team) {
                    await this.resumePendingAgents(team, members);
                }
                break;
            case 'interrupt_selected_agent': {
                const targetId = this.selectedAgentId || this.selectedTerminalAgentId;
                if (!targetId) {
                    throw new Error('Select an agent before interrupting it.');
                }
                const process = this.service.processRegistry.get(targetId);
                if (!process) {
                    throw new Error(`No live local process is attached to "${targetId}".`);
                }
                process.kill();
                break;
            }
            case 'agent_use_default':
                await this.setLauncherOverride(this.selectedAgentId || this.selectedTerminalAgentId, 'default');
                break;
            case 'agent_force_codex':
                await this.setLauncherOverride(this.selectedAgentId || this.selectedTerminalAgentId, 'codex');
                break;
            case 'agent_force_claude':
                await this.setLauncherOverride(this.selectedAgentId || this.selectedTerminalAgentId, 'claude');
                break;
            case 'agent_force_claude_code':
                await this.setLauncherOverride(this.selectedAgentId || this.selectedTerminalAgentId, 'claude-code');
                break;
            case 'flush_snapshot':
                await this.persistEmbeddedSession(this.currentState);
                break;
            case 'restore_latest_session':
                {
                    const recent = await this.readRecentRestoreEntries();
                    if (recent.length === 0) {
                        throw new Error('No embedded Wizard session snapshots are available yet.');
                    }
                    await this.restoreEmbeddedSession(recent[0].statePath);
                    this.activated = true;
                    this.manuallyDetached = false;
                }
                break;
            default:
                this.output.appendLine(`[wizard-erasmus] embedded runtime ignored unsupported action "${action}"`);
                break;
        }

        return this.refresh({ autoLaunch: false });
    }

    async exportInspectPayload(): Promise<Record<string, unknown>> {
        const state = await this.refresh({ autoLaunch: false });
        const recentRestoreEntries = await this.readRecentRestoreEntries();
        return {
            mode: 'extension',
            state,
            inspect: state.rawInspect || {},
            snapshot: state.rawSnapshot || {},
            startupProfile: this.startupProfile,
            modelOverrides: this.modelOverrides,
            launcherOverrides: this.launcherOverrides,
            runtimeDiagnostics: {
                activated: this.activated,
                manuallyDetached: this.manuallyDetached,
                sessionStoreRoot: this.sessionStoreRoot(),
                processRegistryIds: this.service.processRegistry.getAll().map((entry) => entry.id),
                recentRestoreEntries,
                persistedSessionPaths: recentRestoreEntries.map((entry) => entry.statePath),
                selectedTeamId: this.selectedTeamId,
                selectedAgentId: this.selectedAgentId,
                selectedTerminalAgentId: this.selectedTerminalAgentId,
            },
        };
    }

    async runHealthCheck(): Promise<Record<string, unknown>> {
        const health = await this.service.runHealthCheck();
        const state = await this.refresh({ autoLaunch: false });
        return {
            state,
            health,
            mode: 'extension',
        };
    }

    async reconfigure(): Promise<void> {
        const runtime = this.service.getRuntimeConfig();
        this.startupProfile = mergedStartupProfile(
            runtime,
            this.context.workspaceState.get<Partial<TeamAppStartupProfile> | undefined>(STARTUP_PROFILE_KEY, undefined),
        );
        await this.refresh({ autoLaunch: false });
    }

    private async resumePendingAgents(team: TeamData, members: AgentInfo[]): Promise<void> {
        const runtime = this.service.getRuntimeConfig();
        for (const member of members) {
            if (!agentNeedsAttention(member, this.service.getRuntimeConfig().recovery.staleMinutes * 60 * 1000)) {
                continue;
            }
            const packet = await this.service.loadResumePacket(team, member).catch(() => undefined);
            const instruction = stringValue(packet?.instruction) || `Resume work on: ${stringValue(member.subtask) || 'your current assignment'}.`;
            const agentId = getAgentId(member);
            const launchCommand = agentLaunchCommand(
                member,
                this.startupProfile,
                this.launcherOverrides[agentId],
                runtime.team.workerLaunchCommand || 'codex',
            );
            const launcherFamily = launcherFamilyFromCommand(launchCommand);
            const existingProcess = this.service.processRegistry.get(agentId);
            if (existingProcess && launcherFamily !== 'codex') {
                existingProcess.sendInput(instruction);
                continue;
            }
            this.service.ensureLocalAgentProcess(member, {
                    forceRespawn: launcherFamily === 'codex',
                    launchCommand,
                    prompt: instruction,
                    model: agentModel(agentId, this.startupProfile, this.modelOverrides),
                    reasoningEffort: this.startupProfile.reasoningEffort,
                    dangerousMode: this.startupProfile.dangerousMode,
                });
        }
    }

    private async setLauncherOverride(agentId: string, value: LauncherOverride): Promise<void> {
        if (!agentId) {
            throw new Error('Select an agent before changing its launcher preference.');
        }
        this.launcherOverrides[agentId] = value;
        await this.context.workspaceState.update(LAUNCHER_OVERRIDES_KEY, this.launcherOverrides);
    }

    private appendLocalChat(teamId: string, line: TeamAppChatLine): void {
        const entries = this.localChatByTeam.get(teamId) || [];
        entries.push(line);
        this.localChatByTeam.set(teamId, entries.slice(-12));
    }

    private sessionStoreRoot(): string {
        const runtime = this.service.getRuntimeConfig();
        const artifactRoot = loadTeamAppSettings(this.context).artifactRoot;
        if (artifactRoot) {
            return path.join(path.resolve(artifactRoot), 'embedded-sessions');
        }
        if (this.context.globalStorageUri?.fsPath) {
            return path.join(this.context.globalStorageUri.fsPath, 'embedded-sessions');
        }
        return path.join(os.tmpdir(), 'wizard_vscode_shell', sanitizeFileStem(runtime.projectRoot));
    }

    private sessionSnapshotPath(sessionId: string): string {
        return path.join(this.sessionStoreRoot(), `${sanitizeFileStem(sessionId)}.json`);
    }

    private persistSignature(state: TeamAppShellState): string {
        return JSON.stringify({
            sessionTitle: state.sessionTitle,
            phase: state.phase,
            selectedTeamId: this.selectedTeamId,
            selectedAgentId: this.selectedAgentId,
            selectedTerminalAgentId: this.selectedTerminalAgentId,
            terminalShowLowSignal: this.terminalShowLowSignal,
            startupProfile: this.startupProfile,
            modelOverrides: this.modelOverrides,
            launcherOverrides: this.launcherOverrides,
            localChat: this.selectedTeamId ? (this.localChatByTeam.get(this.selectedTeamId) || []) : [],
        });
    }

    private async readRecentRestoreEntries(): Promise<TeamAppRecentRestoreEntry[]> {
        const root = this.sessionStoreRoot();
        if (!fs.existsSync(root)) {
            return [];
        }
        const results: TeamAppRecentRestoreEntry[] = [];
        for (const name of await fsp.readdir(root)) {
            if (!name.endsWith('.json')) {
                continue;
            }
            const filePath = path.join(root, name);
            try {
                const parsed = JSON.parse(await fsp.readFile(filePath, 'utf-8')) as PersistedEmbeddedSession;
                if (!parsed || parsed.version !== PERSISTED_SESSION_VERSION) {
                    continue;
                }
                results.push({
                    statePath: filePath,
                    runDir: root,
                    sessionId: parsed.sessionId,
                    sessionTitle: parsed.sessionTitle,
                    taskExcerpt: parsed.taskExcerpt,
                    phase: parsed.phase,
                    savedAt: parsed.savedAt,
                    projectPath: parsed.projectPath,
                    sessionPid: process.pid,
                    shutdownState: 'saved',
                });
            } catch {
                continue;
            }
        }
        return results.sort((left, right) => right.savedAt - left.savedAt).slice(0, 8);
    }

    private async persistEmbeddedSession(state: TeamAppShellState): Promise<void> {
        if (!state.connected || !this.selectedTeamId || !this.lastSnapshot) {
            return;
        }
        const signature = this.persistSignature(state);
        const targetPath = this.sessionSnapshotPath(this.selectedTeamId);
        if (signature === this.lastPersistedSignature && fs.existsSync(targetPath)) {
            return;
        }
        const root = this.sessionStoreRoot();
        await fsp.mkdir(root, { recursive: true });
        const staleAfterMs = this.service.getRuntimeConfig().recovery.staleMinutes * 60 * 1000;
        const payload: PersistedEmbeddedSession = {
            version: PERSISTED_SESSION_VERSION,
            savedAt: Date.now(),
            sessionId: this.selectedTeamId,
            sessionTitle: state.sessionTitle,
            taskExcerpt: state.promptText.slice(0, 240),
            phase: state.phase,
            projectPath: state.repoRoot,
            selectedTeamId: this.selectedTeamId,
            selectedAgentId: this.selectedAgentId,
            selectedTerminalAgentId: this.selectedTerminalAgentId,
            terminalShowLowSignal: this.terminalShowLowSignal,
            startupProfile: this.startupProfile,
            modelOverrides: this.modelOverrides,
            launcherOverrides: this.launcherOverrides,
            localChat: this.localChatByTeam.get(this.selectedTeamId) || [],
            snapshot: sliceSnapshotToTeam(this.lastSnapshot, this.selectedTeamId, staleAfterMs),
            terminalsByAgent: this.lastTerminalsByAgent,
        };
        await fsp.writeFile(targetPath, JSON.stringify(payload, null, 2), 'utf-8');
        this.lastPersistedSignature = signature;
    }

    private async restoreEmbeddedSession(statePath: string): Promise<void> {
        const parsed = JSON.parse(await fsp.readFile(statePath, 'utf-8')) as PersistedEmbeddedSession;
        if (!parsed || parsed.version !== PERSISTED_SESSION_VERSION) {
            throw new Error('Unsupported embedded Wizard session snapshot.');
        }
        this.selectedTeamId = parsed.selectedTeamId || parsed.sessionId;
        this.selectedAgentId = parsed.selectedAgentId || '';
        this.selectedTerminalAgentId = parsed.selectedTerminalAgentId || '';
        this.terminalShowLowSignal = Boolean(parsed.terminalShowLowSignal);
        this.startupProfile = mergedStartupProfile(this.service.getRuntimeConfig(), parsed.startupProfile);
        this.modelOverrides = parsed.modelOverrides || {};
        this.launcherOverrides = parsed.launcherOverrides || {};
        const staleAfterMs = this.service.getRuntimeConfig().recovery.staleMinutes * 60 * 1000;
        this.restoredSnapshot = sliceSnapshotToTeam(
            parsed.snapshot,
            parsed.selectedTeamId || parsed.sessionId,
            staleAfterMs,
        );
        this.restoredTerminalsByAgent = parsed.terminalsByAgent || {};
        this.lastSnapshot = this.restoredSnapshot;
        this.lastTerminalsByAgent = parsed.terminalsByAgent || {};
        if (this.selectedTeamId) {
            this.localChatByTeam.set(this.selectedTeamId, Array.isArray(parsed.localChat) ? parsed.localChat.slice(-12) : []);
        }
        await Promise.all([
            this.context.workspaceState.update(CURRENT_TEAM_KEY, this.selectedTeamId || null),
            this.context.workspaceState.update(SELECTED_AGENT_KEY, this.selectedAgentId || null),
            this.context.workspaceState.update(SELECTED_TERMINAL_AGENT_KEY, this.selectedTerminalAgentId || null),
            this.context.workspaceState.update(TERMINAL_TRACE_KEY, this.terminalShowLowSignal),
            this.context.workspaceState.update(STARTUP_PROFILE_KEY, this.startupProfile),
            this.context.workspaceState.update(MODEL_OVERRIDES_KEY, this.modelOverrides),
            this.context.workspaceState.update(LAUNCHER_OVERRIDES_KEY, this.launcherOverrides),
        ]);
    }

    private snapshotForRefresh(liveSnapshot: TeamSnapshot): TeamSnapshot {
        const staleAfterMs = this.service.getRuntimeConfig().recovery.staleMinutes * 60 * 1000;
        if (this.selectedTeamId) {
            const liveSelected = findTeamById(liveSnapshot.teams, this.selectedTeamId);
            if (liveSelected) {
                return sliceSnapshotToTeam(liveSnapshot, this.selectedTeamId, staleAfterMs);
            }
            if (this.restoredSnapshot?.teams.length && findTeamById(this.restoredSnapshot.teams, this.selectedTeamId)) {
                return sliceSnapshotToTeam(this.restoredSnapshot, this.selectedTeamId, staleAfterMs);
            }
        }
        if (liveSnapshot.teams.length > 0 || liveSnapshot.instances.length > 0 || liveSnapshot.soloInstances.length > 0) {
            return liveSnapshot;
        }
        if (this.restoredSnapshot?.teams.length) {
            return this.restoredSnapshot;
        }
        return liveSnapshot;
    }

    private async loadAvailableSnapshot(): Promise<TeamSnapshot> {
        return this.snapshotForRefresh(await this.service.loadSnapshot());
    }

    private updateState(next: TeamAppShellState): TeamAppShellState {
        this.currentState = next;
        this.stateEmitter.fire(next);
        void this.persistEmbeddedSession(next).catch((error) => {
            this.output.appendLine(`[wizard-erasmus] embedded session persistence failed: ${error instanceof Error ? error.message : String(error)}`);
        });
        return next;
    }
}
