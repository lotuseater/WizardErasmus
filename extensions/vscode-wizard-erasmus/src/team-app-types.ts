export type TeamAppModeSetting = 'extension' | 'auto' | 'standalone' | 'console';
export type TeamAppRuntimeMode = 'extension' | 'standalone' | 'console';

export interface TeamAppResolvedRuntime {
    repoRoot: string;
    mode: TeamAppRuntimeMode;
    executablePath: string;
    standalonePath?: string;
    consolePath?: string;
    artifactRoot?: string;
}

export interface TeamAppAutomationPaths {
    automationPrefix: string;
    rootDir: string;
    artifactDir: string;
    runArtifactDir: string;
    sharedRunArtifactRoot: string;
    cmdPath: string;
    respPath: string;
    eventsPath: string;
}

export interface TeamAppStoredConnection extends TeamAppAutomationPaths {
    repoRoot: string;
    runtimeMode: TeamAppRuntimeMode;
    runtimePath: string;
    pid?: number;
    instanceId?: string;
}

export interface TeamAppActiveInstance {
    runtime_mode: TeamAppRuntimeMode;
    instance_id: string;
    session_id: string;
    automation_prefix: string;
    pid: number;
    hwnd: number;
    phase: string;
    cmd_path: string;
    resp_path: string;
    events_path: string;
    artifact_dir: string;
    run_artifact_dir: string;
    run_log_path: string;
    restore_state_path: string;
    heartbeat_ts: number;
    last_activity_ts: number;
}

export interface TeamAppChatLine {
    sender: string;
    text: string;
    planRelated?: boolean;
    plan_related?: boolean;
}

export interface TeamAppPendingResumeAgent {
    agentId: string;
    waitForNetwork: boolean;
    automaticRetry: boolean;
    resumeAttempts: number;
    detail: string;
}

export interface TeamAppSelectedAgentDetails {
    agentId: string;
    title: string;
    status: string;
    statusReason: string;
    needsAttention: boolean;
    attentionSummary: string;
    provider: string;
    backend: string;
    approvalState: string;
    protocolState: string;
    waitingForServer: boolean;
    serverWaitMs: number;
    launcherPreset: string;
    model: string;
    reasoningEffort: string;
    usesDefaultProfile: boolean;
    followsDefaultLauncher: boolean;
    assignment: string;
    latestReview: string;
    latestReviewSource: string;
}

export interface TeamAppStartupProfile {
    teamMode: string;
    launcherPreset: string;
    fenrusLauncherSelection: string;
    fenrusLauncherFollowsSharedProfile: boolean;
    dangerousMode: boolean;
    command: string;
    model: string;
    reasoningEffort: string;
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

export interface TeamAppRecentRestoreEntry {
    statePath: string;
    runDir: string;
    sessionId: string;
    sessionTitle: string;
    taskExcerpt: string;
    phase: string;
    savedAt: number;
    projectPath: string;
    sessionPid: number;
    shutdownState: string;
}

export interface TeamAppAgentNode {
    id: string;
    title: string;
    status: string;
    statusReason: string;
    assignment?: string;
    latestReview?: string;
    latestReviewSource?: string;
    needsAttention: boolean;
    provider: string;
    backend: string;
    approvalState: string;
    protocolState: string;
    waitingForServer: boolean;
    serverWaitMs: number;
    children: TeamAppAgentNode[];
}

export interface TeamAppSnapshot {
    [key: string]: unknown;
}

export interface TeamAppInspectResponse {
    status?: string;
    snapshot?: TeamAppSnapshot;
    chat?: TeamAppChatLine[];
    summary_text?: string;
    terminals_by_agent?: Record<string, string>;
    [key: string]: unknown;
}

export interface TeamAppShellState {
    connected: boolean;
    canLaunch: boolean;
    runtimeStatus: string;
    runtimeMode: string;
    runtimePath: string;
    repoRoot: string;
    automationPrefix: string;
    sessionTitle: string;
    phase: string;
    promptText: string;
    teamMode: string;
    startupProfile: TeamAppStartupProfile;
    statusLine: string;
    summaryText: string;
    summaryDetail: string;
    chat: TeamAppChatLine[];
    agents: TeamAppAgentNode[];
    selectedAgentId: string;
    selectedTerminalAgentId: string;
    terminalShowLowSignal: boolean;
    terminalTitle: string;
    terminalMeta: string;
    terminalBody: string;
    selectedAgentDetails?: TeamAppSelectedAgentDetails;
    openIncidentCount: number;
    pendingResumeCount: number;
    pendingResumeAgents: TeamAppPendingResumeAgent[];
    mcpStatus: string;
    mcpDetail: string;
    trustStatus: string;
    pendingTrustProject: string;
    networkAvailable: boolean;
    networkProbeFailures: number;
    stateAuditRunning: boolean;
    watchdogState: string;
    lastActivityEvent: string;
    lastActivityDetail: string;
    recentResultSummary: string;
    recentRestoreSessions: TeamAppRecentRestoreEntry[];
    activeInstances: TeamAppActiveInstance[];
    activeInstanceCount: number;
    rawSnapshot?: TeamAppSnapshot;
    rawInspect?: TeamAppInspectResponse;
    lastError?: string;
}

export const EMPTY_SHELL_STATE: TeamAppShellState = {
    connected: false,
    canLaunch: true,
    runtimeStatus: 'Idle',
    runtimeMode: 'unresolved',
    runtimePath: '',
    repoRoot: '',
    automationPrefix: '',
    sessionTitle: 'No Wizard session',
    phase: 'idle',
    promptText: '',
    teamMode: 'full',
    startupProfile: {
        teamMode: 'full',
        launcherPreset: 'codex',
        fenrusLauncherSelection: 'default',
        fenrusLauncherFollowsSharedProfile: true,
        dangerousMode: true,
        command: '',
        model: '',
        reasoningEffort: '',
    },
    statusLine: 'Attach to an existing Wizard runtime session or launch a new one.',
    summaryText: '',
    summaryDetail: '',
    chat: [],
    agents: [],
    selectedAgentId: '',
    selectedTerminalAgentId: '',
    terminalShowLowSignal: false,
    terminalTitle: 'Terminal',
    terminalMeta: '',
    terminalBody: '',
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
    watchdogState: 'unknown',
    lastActivityEvent: '',
    lastActivityDetail: '',
    recentResultSummary: '',
    recentRestoreSessions: [],
    activeInstances: [],
    activeInstanceCount: 0,
};
