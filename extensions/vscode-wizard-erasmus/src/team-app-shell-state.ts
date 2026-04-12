import {
    TeamAppActiveInstance,
    EMPTY_SHELL_STATE,
    TeamAppAgentNode,
    TeamAppChatLine,
    TeamAppInspectResponse,
    TeamAppPendingResumeAgent,
    TeamAppRecentRestoreEntry,
    TeamAppSelectedAgentDetails,
    TeamAppShellState,
    TeamAppSnapshot,
    TeamAppStoredConnection,
} from './team-app-types';

function stringValue(value: unknown, fallback = ''): string {
    return typeof value === 'string' ? value : fallback;
}

function numberValue(value: unknown, fallback = 0): number {
    return typeof value === 'number' && Number.isFinite(value) ? value : fallback;
}

function booleanValue(value: unknown, fallback = false): boolean {
    return typeof value === 'boolean' ? value : fallback;
}

function objectValue(value: unknown): Record<string, unknown> {
    return value && typeof value === 'object' && !Array.isArray(value)
        ? value as Record<string, unknown>
        : {};
}

function objectOfStrings(value: unknown): Record<string, string> {
    const raw = objectValue(value);
    const result: Record<string, string> = {};
    for (const [key, entry] of Object.entries(raw)) {
        if (typeof entry === 'string') {
            result[key] = entry;
        }
    }
    return result;
}

function objectOfBooleans(value: unknown): Record<string, boolean> {
    const raw = objectValue(value);
    const result: Record<string, boolean> = {};
    for (const [key, entry] of Object.entries(raw)) {
        if (typeof entry === 'boolean') {
            result[key] = entry;
        }
    }
    return result;
}

function objectOfNumbers(value: unknown): Record<string, number> {
    const raw = objectValue(value);
    const result: Record<string, number> = {};
    for (const [key, entry] of Object.entries(raw)) {
        if (typeof entry === 'number' && Number.isFinite(entry)) {
            result[key] = entry;
        }
    }
    return result;
}

function isFenrusAgentId(agentId: string): boolean {
    return /^fenrus(?:-|$)/i.test(agentId.trim());
}

function arrayValue<T>(value: unknown, map: (entry: unknown) => T | undefined): T[] {
    if (!Array.isArray(value)) {
        return [];
    }
    const result: T[] = [];
    for (const entry of value) {
        const mapped = map(entry);
        if (mapped !== undefined) {
            result.push(mapped);
        }
    }
    return result;
}

function chatLinesFromInspect(inspect: TeamAppInspectResponse): TeamAppChatLine[] {
    return arrayValue(inspect.chat, (entry) => {
        const row = objectValue(entry);
        const sender = stringValue(row.sender, stringValue(row.role, 'Wizard'));
        const text = stringValue(row.text);
        if (!text) {
            return undefined;
        }
        return {
            sender,
            text,
            planRelated: typeof row.plan_related === 'boolean' ? row.plan_related : undefined,
        };
    });
}

function restoreEntries(snapshot: TeamAppSnapshot): TeamAppRecentRestoreEntry[] {
    return arrayValue(snapshot.recent_restore_sessions, (entry) => {
        const row = objectValue(entry);
        const statePath = stringValue(row.state_path);
        if (!statePath) {
            return undefined;
        }
        return {
            statePath,
            runDir: stringValue(row.run_dir),
            sessionId: stringValue(row.session_id),
            sessionTitle: stringValue(row.session_title, 'Restored session'),
            taskExcerpt: stringValue(row.task_excerpt),
            phase: stringValue(row.phase),
            savedAt: numberValue(row.saved_at),
            projectPath: stringValue(row.project_path),
            sessionPid: numberValue(row.session_pid),
            shutdownState: stringValue(row.shutdown_state),
        };
    });
}

function pendingResumeEntries(snapshot: TeamAppSnapshot): TeamAppPendingResumeAgent[] {
    return arrayValue(snapshot.pending_resume_agents, (entry) => {
        const row = objectValue(entry);
        const agentId = stringValue(row.agent_id);
        if (!agentId) {
            return undefined;
        }
        return {
            agentId,
            waitForNetwork: booleanValue(row.wait_for_network),
            automaticRetry: booleanValue(row.automatic_retry),
            resumeAttempts: numberValue(row.resume_attempts),
            detail: stringValue(row.detail),
        };
    });
}

function buildAgentTree(snapshot: TeamAppSnapshot): TeamAppAgentNode[] {
    const childrenByAgent = objectValue(snapshot.tree_children_by_agent);
    const statuses = objectOfStrings(snapshot.agent_status_by_agent);
    const statusReasons = objectOfStrings(snapshot.agent_status_reason_by_agent);
    const needsAttention = objectOfBooleans(snapshot.agent_needs_attention_by_agent);
    const providers = objectOfStrings(snapshot.active_provider_by_agent);
    const backends = objectOfStrings(snapshot.session_backend_by_agent);
    const approvals = objectOfStrings(snapshot.agent_approval_state_by_agent);
    const protocols = objectOfStrings(snapshot.agent_protocol_state_by_agent);
    const waits = objectOfBooleans(snapshot.agent_waiting_for_server_by_agent);
    const waitMs = objectOfNumbers(snapshot.agent_server_wait_ms_by_agent);
    const workerSubplans = objectValue(snapshot.worker_subplan_states);
    const completionReviews = objectValue(snapshot.completion_review_states);

    const latestReviewForAgent = (agentId: string): { text: string; source: string } => {
        const subplan = objectValue(workerSubplans[agentId]);
        const completion = objectValue(completionReviews[agentId]);
        const reviewCandidates = [
            {
                text: stringValue(completion.secondary_review),
                source: stringValue(completion.secondary_reviewer, 'secondary review'),
            },
            {
                text: stringValue(completion.primary_review),
                source: stringValue(completion.primary_reviewer, 'primary review'),
            },
            {
                text: stringValue(subplan.fenrus_review),
                source: 'Fenrus review',
            },
            {
                text: stringValue(subplan.erasmus_review),
                source: 'Erasmus review',
            },
        ];
        const latestReview = reviewCandidates.find((candidate) => candidate.text.trim());
        return {
            text: latestReview?.text || '',
            source: latestReview?.source || '',
        };
    };

    const allIds = new Set<string>([
        ...Object.keys(statuses),
        ...Object.keys(childrenByAgent),
    ]);
    const childIds = new Set<string>();
    for (const value of Object.values(childrenByAgent)) {
        if (Array.isArray(value)) {
            for (const child of value) {
                if (typeof child === 'string') {
                    childIds.add(child);
                    allIds.add(child);
                }
            }
        }
    }

    const buildNode = (agentId: string): TeamAppAgentNode => {
        const childIdsForAgent = Array.isArray(childrenByAgent[agentId])
            ? (childrenByAgent[agentId] as unknown[]).filter((value): value is string => typeof value === 'string')
            : [];
        const subplan = objectValue(workerSubplans[agentId]);
        const latestReview = latestReviewForAgent(agentId);
        return {
            id: agentId,
            title: agentId === 'erasmus'
                ? 'Erasmus'
                : isFenrusAgentId(agentId)
                    ? 'Fenrus'
                    : agentId.replace(/[-_]/g, ' '),
            status: statuses[agentId] || 'idle',
            statusReason: statusReasons[agentId] || '',
            assignment: stringValue(subplan.assignment),
            latestReview: latestReview.text,
            latestReviewSource: latestReview.source,
            needsAttention: needsAttention[agentId] || false,
            provider: providers[agentId] || '',
            backend: backends[agentId] || '',
            approvalState: approvals[agentId] || '',
            protocolState: protocols[agentId] || '',
            waitingForServer: waits[agentId] || false,
            serverWaitMs: waitMs[agentId] || 0,
            children: childIdsForAgent.map(buildNode),
        };
    };

    const roots = [...allIds].filter((agentId) => !childIds.has(agentId)).sort();
    return roots.map(buildNode);
}

function firstAgentId(nodes: TeamAppAgentNode[]): string {
    if (nodes.length === 0) {
        return '';
    }
    if (nodes[0].id) {
        return nodes[0].id;
    }
    return firstAgentId(nodes[0].children);
}

function findAgentNode(nodes: TeamAppAgentNode[], agentId: string): TeamAppAgentNode | undefined {
    for (const node of nodes) {
        if (node.id === agentId) {
            return node;
        }
        const child = findAgentNode(node.children, agentId);
        if (child) {
            return child;
        }
    }
    return undefined;
}

function buildSelectedAgentDetails(
    snapshot: TeamAppSnapshot,
    agents: TeamAppAgentNode[],
    selectedAgentId: string,
): TeamAppSelectedAgentDetails | undefined {
    if (!selectedAgentId) {
        return undefined;
    }
    const agent = findAgentNode(agents, selectedAgentId);
    if (!agent) {
        return undefined;
    }
    const workerSubplans = objectValue(snapshot.worker_subplan_states);
    const subplan = objectValue(workerSubplans[selectedAgentId]);
    const completionReviews = objectValue(snapshot.completion_review_states);
    const completion = objectValue(completionReviews[selectedAgentId]);
    const attentionSummaries = objectOfStrings(snapshot.agent_attention_summary_by_agent);
    const needsAttention = objectOfBooleans(snapshot.agent_needs_attention_by_agent);
    const desiredProfiles = objectValue(snapshot.desired_launch_profile_by_agent);
    const desiredProfile = objectValue(desiredProfiles[selectedAgentId]);
    const reviewCandidates = [
        {
            text: stringValue(completion.secondary_review),
            source: stringValue(completion.secondary_reviewer, 'secondary review'),
        },
        {
            text: stringValue(completion.primary_review),
            source: stringValue(completion.primary_reviewer, 'primary review'),
        },
        {
            text: stringValue(subplan.fenrus_review),
            source: 'Fenrus review',
        },
        {
            text: stringValue(subplan.erasmus_review),
            source: 'Erasmus review',
        },
    ];
    const latestReview = reviewCandidates.find((candidate) => candidate.text.trim());

    return {
        agentId: agent.id,
        title: agent.title,
        status: agent.status,
        statusReason: agent.statusReason,
        needsAttention: needsAttention[selectedAgentId] || false,
        attentionSummary: attentionSummaries[selectedAgentId] || '',
        provider: agent.provider,
        backend: agent.backend,
        approvalState: agent.approvalState,
        protocolState: agent.protocolState,
        waitingForServer: agent.waitingForServer,
        serverWaitMs: agent.serverWaitMs,
        launcherPreset: stringValue(desiredProfile.preset),
        model: stringValue(desiredProfile.model),
        reasoningEffort: stringValue(desiredProfile.reasoning_effort),
        usesDefaultProfile: booleanValue(desiredProfile.use_default, true),
        followsDefaultLauncher: booleanValue(desiredProfile.follow_default_launcher),
        assignment: agent.assignment || stringValue(subplan.assignment),
        latestReview: agent.latestReview || latestReview?.text || '',
        latestReviewSource: agent.latestReviewSource || latestReview?.source || '',
    };
}

function terminalMeta(snapshot: TeamAppSnapshot, selectedId: string, showLowSignal: boolean): string {
    if (!selectedId) {
        return '';
    }
    const providers = objectOfStrings(snapshot.active_provider_by_agent);
    const backends = objectOfStrings(snapshot.session_backend_by_agent);
    const protocols = objectOfStrings(snapshot.agent_protocol_state_by_agent);
    const waits = objectOfNumbers(snapshot.agent_server_wait_ms_by_agent);
    const parts = [
        providers[selectedId],
        backends[selectedId],
        protocols[selectedId],
    ].filter(Boolean);
    if (waits[selectedId] > 0) {
        parts.push(`wait ${Math.round(waits[selectedId] / 100) / 10}s`);
    }
    parts.push(showLowSignal ? 'trace shown' : 'trace filtered');
    return parts.join(' · ');
}

function terminalTitle(selectedId: string): string {
    if (!selectedId) {
        return 'Terminal';
    }
    return selectedId === 'erasmus'
        ? 'Erasmus Terminal'
        : isFenrusAgentId(selectedId)
            ? 'Fenrus Terminal'
            : `${selectedId} Terminal`;
}

function combinedCommand(defaultProfile: Record<string, unknown>): string {
    const command = stringValue(defaultProfile.command);
    const args = stringValue(defaultProfile.args);
    return [command, args].filter(Boolean).join(' ').trim();
}

function statusLine(snapshot: TeamAppSnapshot, agents: TeamAppAgentNode[]): string {
    const phase = stringValue(snapshot.phase, stringValue(objectValue(snapshot.task_state).phase, 'idle'));
    const teamMode = stringValue(snapshot.team_mode, stringValue(objectValue(snapshot.task_state).team_mode, 'full'));
    const pendingResumes = numberValue(snapshot.pending_resumes, numberValue(objectValue(snapshot.task_state).pending_resumes));
    const openIncidents = numberValue(snapshot.open_incident_count, numberValue(objectValue(snapshot.watchdog_state).open_incident_count));
    const mcpStatus = stringValue(snapshot.mcp_status, 'not_checked');
    const trustStatus = stringValue(snapshot.trust_status, 'not_checked');
    const networkAvailable = booleanValue(
        snapshot.network_available,
        booleanValue(objectValue(snapshot.watchdog_state).network_available, true),
    );
    const details = [
        `Phase: ${phase}`,
        `Mode: ${teamMode}`,
        `Agents: ${numberValue(snapshot.agents, agents.length)}`,
    ];
    if (pendingResumes > 0) {
        details.push(`Pending resumes: ${pendingResumes}`);
    }
    if (openIncidents > 0) {
        details.push(`Incidents: ${openIncidents}`);
    }
    if (mcpStatus && mcpStatus !== 'ready' && mcpStatus !== 'ready_repaired' && mcpStatus !== 'not_checked') {
        details.push(`MCP: ${mcpStatus}`);
    }
    if (trustStatus && trustStatus !== 'trusted' && trustStatus !== 'not_checked') {
        details.push(`Trust: ${trustStatus}`);
    }
    if (!networkAvailable) {
        details.push('Network degraded');
    }
    return details.join(' · ');
}

export function disconnectedShellState(
    repoRoot: string,
    runtimeMode: string,
    runtimePath: string,
    message: string,
): TeamAppShellState {
    return {
        ...EMPTY_SHELL_STATE,
        repoRoot,
        runtimeMode,
        runtimePath,
        statusLine: message,
        runtimeStatus: 'Disconnected',
    };
}

export function withActiveInstances(
    state: TeamAppShellState,
    activeInstances: TeamAppActiveInstance[],
): TeamAppShellState {
    return {
        ...state,
        activeInstances,
        activeInstanceCount: activeInstances.length > 0
            ? activeInstances.length
            : state.activeInstanceCount,
    };
}

export function shellStateFromInspect(
    connection: Partial<TeamAppStoredConnection> | undefined,
    inspect: TeamAppInspectResponse,
): TeamAppShellState {
    const snapshot = objectValue(inspect.snapshot);
    const defaultProfile = objectValue(snapshot.default_profile);
    const agents = buildAgentTree(snapshot);
    const selectedAgentId = stringValue(snapshot.selected_agent, firstAgentId(agents));
    const selectedTerminalAgentId = stringValue(
        snapshot.selected_terminal_id,
        selectedAgentId || firstAgentId(agents),
    );
    const terminalsByAgent = inspect.terminals_by_agent && typeof inspect.terminals_by_agent === 'object'
        ? inspect.terminals_by_agent
        : {};
    const terminalBody = typeof terminalsByAgent[selectedTerminalAgentId] === 'string'
        ? terminalsByAgent[selectedTerminalAgentId]
        : '';
    const summaryText = stringValue(
        inspect.summary_text,
        stringValue(snapshot.recent_result_summary, stringValue(objectValue(snapshot.result_summary).short_text)),
    );
    const watchdogState = objectValue(snapshot.watchdog_state);
    const health = objectValue(snapshot.health);
    const healthWatchdog = objectValue(health.watchdog);
    const pendingResumeCount = numberValue(snapshot.pending_resumes, numberValue(objectValue(snapshot.task_state).pending_resumes));
    const pendingResumeAgents = pendingResumeEntries(snapshot);
    const openIncidentCount = numberValue(snapshot.open_incident_count, numberValue(watchdogState.open_incident_count));
    const networkAvailable = booleanValue(
        snapshot.network_available,
        booleanValue(watchdogState.network_available, booleanValue(health.network_available, true)),
    );
    const networkProbeFailures = numberValue(
        watchdogState.network_probe_failures,
        numberValue(health.network_probe_failures),
    );
    const stateAuditRunning = booleanValue(watchdogState.state_audit_running);
    const recentResultSummary = stringValue(
        snapshot.recent_result_summary,
        stringValue(objectValue(snapshot.result_summary).short_text),
    );
    const lastActivityEvent = stringValue(snapshot.last_activity_event);
    const lastActivityDetail = stringValue(snapshot.last_activity_detail);
    const terminalShowLowSignal = booleanValue(snapshot.terminal_show_low_signal);
    const mcpStatus = stringValue(snapshot.mcp_status, 'not_checked');
    const mcpDetail = stringValue(snapshot.mcp_detail);
    const trustStatus = stringValue(snapshot.trust_status, 'not_checked');
    const pendingTrustProject = stringValue(snapshot.pending_trust_project);

    return {
        connected: true,
        canLaunch: true,
        runtimeStatus: 'Connected',
        runtimeMode: connection?.runtimeMode || 'unknown',
        runtimePath: connection?.runtimePath || '',
        repoRoot: connection?.repoRoot || '',
        automationPrefix: connection?.automationPrefix || stringValue(snapshot.automation_prefix),
        sessionTitle: stringValue(snapshot.session_title, 'Wizard Session'),
        phase: stringValue(snapshot.phase, stringValue(objectValue(snapshot.task_state).phase, 'idle')),
        promptText: stringValue(snapshot.prompt, stringValue(snapshot.task)),
        teamMode: stringValue(snapshot.team_mode, stringValue(objectValue(snapshot.task_state).team_mode, 'full')),
        startupProfile: {
            teamMode: stringValue(
                snapshot.team_mode,
                stringValue(objectValue(snapshot.task_state).team_mode, 'full'),
            ),
            launcherPreset: stringValue(
                defaultProfile.preset,
                stringValue(snapshot.default_provider, 'claude-code'),
            ),
            fenrusLauncherSelection: stringValue(snapshot.fenrus_launcher_selection, 'default'),
            fenrusLauncherFollowsSharedProfile: booleanValue(
                snapshot.fenrus_launcher_follows_shared_profile,
                stringValue(snapshot.fenrus_launcher_selection, 'default') === 'default',
            ),
            dangerousMode: booleanValue(defaultProfile.dangerous_mode, true),
            command: combinedCommand(defaultProfile),
            model: stringValue(defaultProfile.model),
            reasoningEffort: stringValue(defaultProfile.reasoning_effort),
        },
        statusLine: statusLine(snapshot, agents),
        summaryText,
        summaryDetail: stringValue(snapshot.project_summary),
        chat: chatLinesFromInspect(inspect),
        agents,
        selectedAgentId,
        selectedTerminalAgentId,
        terminalShowLowSignal,
        terminalTitle: terminalTitle(selectedTerminalAgentId),
        terminalMeta: terminalMeta(snapshot, selectedTerminalAgentId, terminalShowLowSignal),
        terminalBody,
        selectedAgentDetails: buildSelectedAgentDetails(snapshot, agents, selectedAgentId),
        openIncidentCount,
        pendingResumeCount,
        pendingResumeAgents,
        mcpStatus,
        mcpDetail,
        trustStatus,
        pendingTrustProject,
        networkAvailable,
        networkProbeFailures,
        stateAuditRunning,
        watchdogState: stringValue(
            healthWatchdog.state,
            stringValue(watchdogState.state, networkAvailable ? 'healthy' : 'degraded'),
        ),
        lastActivityEvent,
        lastActivityDetail,
        recentResultSummary,
        recentRestoreSessions: restoreEntries(snapshot),
        activeInstances: [],
        activeInstanceCount: numberValue(snapshot.active_instance_count),
        rawSnapshot: snapshot,
        rawInspect: inspect,
    };
}
