import * as vscode from 'vscode';

import { TeamAppActiveInstance, TeamAppAgentNode, TeamAppPendingResumeAgent, TeamAppRecentRestoreEntry, TeamAppShellState } from './team-app-types';
import {
    countAgentProgress,
    flattenAgentTree,
    isBlockedAgentStatus,
    isCompletedAgentStatus,
} from './team-app-shell-metrics';

export interface TeamAppShellPresentation {
    sessionTitle: string;
    runtimeMode: string;
    runtimeModeLabel: string;
    prefersInEditorShell: boolean;
    primaryLaunchLabel: string;
    secondaryLaunchLabel: string;
    showsAttachLatestControl: boolean;
    selectedAgentId: string;
    selectedTerminalAgentId: string;
    selectedAgentTitle: string;
    selectedAgentNeedsAttention: boolean;
    selectedAgentAssignmentSnippet: string;
    selectedAgentReviewSnippet: string;
    hasTerminalSelector: boolean;
    terminalSelectableCount: number;
    hasStartupPanel: boolean;
    startupTeamMode: string;
    startupLauncherPreset: string;
    startupFenrusLauncherSelection: string;
    startupDangerousMode: boolean;
    startupCommandSnippet: string;
    hasRuntimeGuidance: boolean;
    guidanceSeverity: string;
    guidanceStatusSnippet: string;
    guidanceNextActionSnippet: string;
    guidanceRecoverySnippet: string;
    terminalTraceVisible: boolean;
    agentCount: number;
    activeInstanceCount: number;
    recentRestoreCount: number;
    hasChatPanel: boolean;
    chatLineCount: number;
    chatHasContent: boolean;
    chatPlaceholderVisible: boolean;
    latestChatSnippet: string;
    hasSummaryPanel: boolean;
    summaryHasContent: boolean;
    summaryPlaceholderVisible: boolean;
    summarySnippet: string;
    hasLiveProgressPanel: boolean;
    completedAgentCount: number;
    blockedAgentCount: number;
    waitingAgentCount: number;
    liveProgressSnippet: string;
    liveLaneCount: number;
    hasTerminalPanel: boolean;
    terminalHasContent: boolean;
    terminalPlaceholderVisible: boolean;
    terminalSnippet: string;
}

export interface TeamAppRenderedHtmlSummary {
    hasHeroSection: boolean;
    hasOverviewSection: boolean;
    hasRuntimeToolbar: boolean;
    hasRuntimeGuidanceSection: boolean;
    hasStartupDefaultsSection: boolean;
    hasStartupLauncherHelp: boolean;
    hasPromptSection: boolean;
    hasChatSection: boolean;
    hasSummarySection: boolean;
    hasHealthRecoverySection: boolean;
    hasRecoveryQueueDetail: boolean;
    hasLiveProgressSection: boolean;
    hasTerminalSection: boolean;
    hasPrimaryLaunchControl: boolean;
    hasSecondaryLaunchControl: boolean;
    hasAttachLatestControl: boolean;
    hasOverviewCards: boolean;
    overviewCardCount: number;
    hasTerminalSelectorControl: boolean;
    hasLiveLaneCards: boolean;
    liveLaneCardCount: number;
    hasLiveLaneFocusControls: boolean;
    liveLaneTerminalShortcutCount: number;
    hasRecoveryFocusControls: boolean;
    recoveryFocusControlCount: number;
    showsLiveLaneAssignments: boolean;
    showsRuntimeModeLabel: boolean;
    showsGuidanceStatusSnippet: boolean;
    showsGuidanceNextActionSnippet: boolean;
    showsGuidanceRecoverySnippet: boolean;
    showsSelectedTerminalAgent: boolean;
    showsLatestChatSnippet: boolean;
    showsSummarySnippet: boolean;
    showsLiveProgressSnippet: boolean;
    showsTerminalSnippet: boolean;
    showsSelectedAgentAssignmentSnippet: boolean;
    showsSelectedAgentReviewSnippet: boolean;
    contentEvidenceCount: number;
}

interface LiveProgressSnapshot {
    completedCount: number;
    blockedCount: number;
    waitingCount: number;
    laneCards: Array<{
        agentId: string;
        title: string;
        status: string;
        meta: string;
        assignmentSnippet: string;
        detailSnippet: string;
        needsAttention: boolean;
        waitingForServer: boolean;
    }>;
    completedEntries: ShellListEntry[];
    blockerEntries: ShellListEntry[];
    riskEntries: ShellListEntry[];
    latestVerifiedText: string;
    evidenceSnippet: string;
}

interface ShellListEntry {
    text: string;
    agentId?: string;
    terminalAgentId?: string;
    tone?: 'neutral' | 'watch' | 'attention';
}

interface RuntimeGuidance {
    severity: 'healthy' | 'watch' | 'attention';
    statusText: string;
    nextActionText: string;
    recoveryText: string;
    primaryAction?: {
        command: string;
        label: string;
    };
    secondaryAction?: {
        command: string;
        label: string;
    };
}

interface OverviewCard {
    label: string;
    value: string;
    detail: string;
    tone: 'neutral' | 'healthy' | 'watch' | 'attention';
}

function humanizeStatusToken(token: string): string {
    const trimmed = token.trim();
    if (!trimmed) {
        return '';
    }
    return trimmed.replace(/_/g, ' ');
}

function hasBlockingMcpStatus(status: string): boolean {
    return new Set([
        'missing_codex',
        'missing_claude',
        'missing_bridge',
        'query_timeout',
        'config_write_failed',
        'repair_failed',
        'repair_timeout',
        'add_failed',
        'add_timeout',
        'config_repair_failed',
    ]).has(status.trim().toLowerCase());
}

function environmentIssueLines(state: TeamAppShellState): string[] {
    const lines: string[] = [];
    if (state.trustStatus === 'prompt_required') {
        lines.push(
            state.pendingTrustProject
                ? `Project trust approval is still required for ${state.pendingTrustProject}.`
                : 'Project trust approval is still required before the runtime can continue.',
        );
    } else if (state.trustStatus === 'denied') {
        lines.push('Project trust was denied, so the runtime cannot continue with the current project.');
    } else if (state.trustStatus === 'write_failed') {
        lines.push('The runtime could not write the trusted-project entry, so trust approval is still blocked.');
    }

    if (hasBlockingMcpStatus(state.mcpStatus)) {
        const detail = state.mcpDetail.trim();
        lines.push(
            detail
                ? `MCP setup is blocked: ${detail}`
                : `MCP setup is blocked: ${humanizeStatusToken(state.mcpStatus)}.`,
        );
    } else if (state.mcpDetail.trim() && state.mcpStatus && state.mcpStatus !== 'ready' && state.mcpStatus !== 'ready_repaired') {
        lines.push(`MCP note: ${state.mcpDetail.trim()}`);
    }
    return lines;
}

function escapeHtml(value: string): string {
    return value
        .replace(/&/g, '&amp;')
        .replace(/</g, '&lt;')
        .replace(/>/g, '&gt;')
        .replace(/"/g, '&quot;')
        .replace(/'/g, '&#39;');
}

function selectOptions(
    options: Array<{ value: string; label: string }>,
    selectedValue: string,
): string {
    return options.map((option) => `
        <option value="${escapeHtml(option.value)}"${option.value === selectedValue ? ' selected' : ''}>
            ${escapeHtml(option.label)}
        </option>
    `).join('');
}

function agentButtons(agents: TeamAppAgentNode[]): string {
    const render = (agent: TeamAppAgentNode, depth = 0): string => {
        const indent = '&nbsp;'.repeat(depth * 4);
        return `
            <button class="agent-chip${agent.needsAttention ? ' attention' : ''}" data-command="select-agent" data-agent="${escapeHtml(agent.id)}">
                <span>${indent}${escapeHtml(agent.title)}</span>
                <span class="chip-meta">
                    <span class="chip-status">${escapeHtml(agent.status)}</span>
                    ${agent.needsAttention ? '<span class="attention-pill">Needs attention</span>' : ''}
                </span>
            </button>
            ${agent.children.map((child) => render(child, depth + 1)).join('')}
        `;
    };
    return agents.map((agent) => render(agent)).join('');
}

function isFenrusAgentId(agentId: string): boolean {
    return /^fenrus(?:-|$)/i.test(agentId.trim());
}

function terminalAgentButtons(state: TeamAppShellState): string {
    return flattenAgentTree(state.agents).map((agent) => `
        <button
            class="agent-chip${agent.id === state.selectedTerminalAgentId ? ' selected' : ''}${agent.needsAttention ? ' attention' : ''}"
            data-command="select-terminal-agent"
            data-agent="${escapeHtml(agent.id)}">
            <span>${escapeHtml(agent.title)}</span>
            <span class="chip-meta">
                <span class="chip-status">${escapeHtml(agent.status)}</span>
                ${agent.id === state.selectedTerminalAgentId ? '<span class="attention-pill">Terminal</span>' : ''}
            </span>
        </button>
    `).join('');
}

function restoreButtons(restores: TeamAppRecentRestoreEntry[]): string {
    return restores.slice(0, 6).map((entry) => `
        <button class="restore-chip" data-command="restore-path" data-path="${escapeHtml(entry.statePath)}">
            <span>${escapeHtml(entry.sessionTitle || 'Restored session')}</span>
            <span class="muted">${escapeHtml(entry.phase || 'saved')}</span>
        </button>
    `).join('');
}

function activeInstanceButtons(activeInstances: TeamAppActiveInstance[]): string {
    return activeInstances.slice(0, 8).map((entry) => `
        <button class="restore-chip" data-command="attach-instance" data-instance-id="${escapeHtml(entry.instance_id || entry.session_id)}">
            <span>${escapeHtml(entry.session_id || entry.instance_id || 'active-instance')}</span>
            <span class="muted">pid ${escapeHtml(String(entry.pid || 0))} · ${escapeHtml(entry.phase || 'unknown')}</span>
        </button>
    `).join('');
}

function chatRows(state: TeamAppShellState): string {
    if (state.chat.length === 0) {
        return '<p class="muted">No chat transcript is available yet.</p>';
    }
    return state.chat.slice(-24).map((line) => `
        <div class="chat-row">
            <div class="chat-sender">${escapeHtml(line.sender || 'Wizard')}</div>
            <pre class="chat-text">${escapeHtml(line.text || '')}</pre>
        </div>
    `).join('');
}

function focusActionButtons(
    entry: ShellListEntry,
    actionAttribute: string,
    options?: {
        focusLabel?: string;
        terminalLabel?: string;
    },
): string {
    const buttons: string[] = [];
    if (entry.agentId) {
        buttons.push(`
            <button
                class="btn btn-ghost btn-compact"
                data-command="select-agent"
                data-agent="${escapeHtml(entry.agentId)}"
                ${actionAttribute}="focus-lane">
                ${escapeHtml(options?.focusLabel || 'Focus Lane')}
            </button>
        `);
    }
    if (entry.terminalAgentId) {
        buttons.push(`
            <button
                class="btn btn-ghost btn-compact"
                data-command="open-agent-terminal"
                data-agent="${escapeHtml(entry.terminalAgentId)}"
                ${actionAttribute}="open-terminal">
                ${escapeHtml(options?.terminalLabel || 'Open Agent Terminal')}
            </button>
        `);
    }
    if (buttons.length === 0) {
        return '';
    }
    return `<div class="action-row wrap action-row-compact">${buttons.join('')}</div>`;
}

function pendingResumeEntries(entries: TeamAppPendingResumeAgent[]): ShellListEntry[] {
    return entries.slice(0, 6).map((entry) => ({
        text: [
            entry.waitForNetwork ? 'waiting for network' : '',
            entry.automaticRetry ? `auto-retry ${entry.resumeAttempts}` : '',
            entry.detail,
        ].filter(Boolean).join(' · '),
        agentId: entry.agentId,
        terminalAgentId: entry.agentId,
        tone: entry.automaticRetry || entry.waitForNetwork ? 'watch' : 'attention',
    }));
}

function pendingResumeRows(entries: TeamAppPendingResumeAgent[]): string {
    const focusableEntries = pendingResumeEntries(entries);
    if (focusableEntries.length === 0) {
        return '<p class="muted">No paused resumes are waiting right now.</p>';
    }
    return focusableEntries.map((entry) => `
        <div class="chat-row chat-row-${escapeHtml(entry.tone || 'neutral')}" data-shell-list-group="recovery">
            <div class="chat-sender">${escapeHtml(entry.agentId || 'Paused lane')}</div>
            <pre class="chat-text">${escapeHtml(entry.text)}</pre>
            ${focusActionButtons(entry, 'data-recovery-action', {
                focusLabel: 'Review Lane',
                terminalLabel: 'Review Terminal',
            })}
        </div>
    `).join('');
}

function launcherPresetLabel(preset: string): string {
    switch (preset) {
        case 'codex':
            return 'Codex';
        case 'claude-code':
            return 'Claude Code';
        case 'claude-legacy':
            return 'Claude (legacy)';
        case 'custom-legacy':
            return 'Custom (legacy)';
        case 'gemini':
            return 'Gemini';
        case 'default':
            return 'Default';
        default:
            return preset || 'the shared launcher';
    }
}

function healthBadges(state: TeamAppShellState): string {
    const badges = [
        `Watchdog: ${state.watchdogState || 'unknown'}`,
        `Incidents: ${state.openIncidentCount}`,
        `Pending resumes: ${state.pendingResumeCount}`,
        `MCP: ${humanizeStatusToken(state.mcpStatus || 'not_checked')}`,
        `Trust: ${humanizeStatusToken(state.trustStatus || 'not_checked')}`,
        state.networkAvailable ? 'Network: ok' : `Network: degraded (${state.networkProbeFailures})`,
        state.stateAuditRunning ? 'State audit: running' : 'State audit: idle',
    ];
    return badges.map((label) => `<span class="badge">${escapeHtml(label)}</span>`).join('');
}

function selectedAgentBadges(state: TeamAppShellState): string {
    const selected = state.selectedAgentDetails;
    if (!selected) {
        return '';
    }
    const badges = [
        `Status: ${selected.status}`,
        selected.approvalState ? `Approval: ${selected.approvalState}` : '',
        selected.protocolState ? `Protocol: ${selected.protocolState}` : '',
        selected.launcherPreset ? `Launcher: ${selected.launcherPreset}` : '',
        selected.model ? `Model: ${selected.model}` : '',
        selected.usesDefaultProfile ? 'Profile: shared default' : 'Profile: per-agent override',
        selected.followsDefaultLauncher ? 'Launcher follows shared profile' : '',
        selected.provider ? `Provider: ${selected.provider}` : '',
        selected.backend ? `Backend: ${selected.backend}` : '',
        selected.waitingForServer && selected.serverWaitMs > 0
            ? `Waiting: ${Math.round(selected.serverWaitMs / 100) / 10}s`
            : '',
    ].filter(Boolean);
    return badges.map((label) => `<span class="badge">${escapeHtml(label)}</span>`).join('');
}

function selectedAgentPanel(state: TeamAppShellState): string {
    const selected = state.selectedAgentDetails;
    if (!selected) {
        return '<p class="muted">Select an agent to see its current assignment and latest review context.</p>';
    }
    const assignment = selected.assignment
        ? `<pre class="content-block">${escapeHtml(selected.assignment)}</pre>`
        : '<p class="muted">No explicit assignment has been captured for this agent yet.</p>';
    const latestReview = selected.latestReview
        ? `<div><p class="muted"><strong>${escapeHtml(selected.latestReviewSource || 'Latest review')}:</strong></p><pre class="content-block">${escapeHtml(selected.latestReview)}</pre></div>`
        : '<p class="muted">No supervisor review note is captured for this agent yet.</p>';
    const reason = selected.statusReason
        ? `<p class="muted"><strong>Status reason:</strong> ${escapeHtml(selected.statusReason)}</p>`
        : '<p class="muted">No detailed status reason is currently available.</p>';
    const attention = selected.needsAttention
        ? `<p class="error-box"><strong>Needs attention:</strong> ${escapeHtml(selected.attentionSummary || selected.statusReason || 'This agent should be reviewed by the operator.')}</p>`
        : '';

    return `
        <p><strong>${escapeHtml(selected.title)}</strong> <span class="muted">(${escapeHtml(selected.agentId)})</span></p>
        <div class="chip-grid">${selectedAgentBadges(state)}</div>
        ${attention}
        ${reason}
        <p class="muted"><strong>Current assignment</strong></p>
        ${assignment}
        ${latestReview}
        <div class="action-row wrap">
            <button class="btn btn-secondary" data-command="set-selected-agent-model">Set Model</button>
            <button class="btn btn-secondary" data-command="interrupt-selected-agent">Interrupt Run</button>
            <button class="btn btn-secondary" data-command="open-agent-terminal" data-agent="${escapeHtml(selected.agentId)}">Open Agent Terminal</button>
            <button class="btn btn-ghost" data-command="selected-agent-default">Use Default</button>
            <button class="btn btn-ghost" data-command="selected-agent-codex">Force Codex</button>
            <button class="btn btn-ghost" data-command="selected-agent-claude">Force Claude</button>
            <button class="btn btn-ghost" data-command="selected-agent-claude-code">Force Claude Code</button>
        </div>
    `;
}

function overviewCards(state: TeamAppShellState, liveProgress: LiveProgressSnapshot): OverviewCard[] {
    const counts = countAgentProgress(state.agents);
    const healthTone: OverviewCard['tone'] = state.openIncidentCount > 0
        || state.pendingResumeCount > 0
        || state.trustStatus === 'prompt_required'
        || state.trustStatus === 'denied'
        || state.trustStatus === 'write_failed'
        || hasBlockingMcpStatus(state.mcpStatus)
        ? 'attention'
        : !state.networkAvailable || counts.waiting > 0
            ? 'watch'
            : 'healthy';
    const selectedTitle = state.selectedAgentDetails?.title
        || state.selectedAgentId
        || 'No agent selected';
    return [
        {
            label: 'Agents',
            value: String(counts.total),
            detail: `${counts.active} active · ${counts.blocked} blocked · ${counts.waiting} waiting`,
            tone: counts.blocked > 0 ? 'attention' : counts.active > 0 || counts.waiting > 0 ? 'watch' : 'neutral',
        },
        {
            label: 'Selected',
            value: selectedTitle,
            detail: state.selectedAgentDetails?.assignment
                ? snippet(state.selectedAgentDetails.assignment, 120)
                : 'Pick a lane to see assignment and terminal context.',
            tone: state.selectedAgentDetails?.needsAttention ? 'attention' : 'neutral',
        },
        {
            label: 'Runtime Health',
            value: state.openIncidentCount > 0 || state.pendingResumeCount > 0
                ? `${state.openIncidentCount} incidents · ${state.pendingResumeCount} pending`
                : state.networkAvailable
                    ? 'Healthy'
                    : 'Network degraded',
            detail: `Watchdog ${state.watchdogState || 'unknown'} · ${state.stateAuditRunning ? 'state audit running' : 'state audit idle'}`,
            tone: healthTone,
        },
        {
            label: 'Access & Restore',
            value: `MCP ${humanizeStatusToken(state.mcpStatus || 'not_checked')} · Trust ${humanizeStatusToken(state.trustStatus || 'not_checked')}`,
            detail: `${state.activeInstanceCount} active instance${state.activeInstanceCount === 1 ? '' : 's'} · ${state.recentRestoreSessions.length} restore point${state.recentRestoreSessions.length === 1 ? '' : 's'}`,
            tone: hasBlockingMcpStatus(state.mcpStatus) || ['prompt_required', 'denied', 'write_failed'].includes(state.trustStatus)
                ? 'attention'
                : 'neutral',
        },
        {
            label: 'Latest Evidence',
            value: liveProgress.latestVerifiedText ? 'Verified output' : 'Awaiting output',
            detail: liveProgress.evidenceSnippet || 'The shell will surface completed work, blockers, or verified output here.',
            tone: liveProgress.blockedCount > 0 ? 'attention' : liveProgress.waitingCount > 0 ? 'watch' : 'healthy',
        },
    ];
}

function snippet(value: string, maxLength = 140): string {
    const trimmed = value.replace(/\s+/g, ' ').trim();
    if (trimmed.length <= maxLength) {
        return trimmed;
    }
    return `${trimmed.slice(0, maxLength - 3)}...`;
}

function plainEntries(items: string[], tone: ShellListEntry['tone'] = 'neutral'): ShellListEntry[] {
    return items.map((text) => ({ text, tone }));
}

function listRows(items: ShellListEntry[], emptyText: string, actionAttribute = 'data-shell-list-action'): string {
    if (items.length === 0) {
        return `<p class="muted">${escapeHtml(emptyText)}</p>`;
    }
    return items.slice(0, 5).map((item) => `
        <div class="chat-row chat-row-${escapeHtml(item.tone || 'neutral')}">
            <pre class="content-block">${escapeHtml(item.text)}</pre>
            ${focusActionButtons(item, actionAttribute)}
        </div>
    `).join('');
}

function liveProgressLaneRows(
    lanes: LiveProgressSnapshot['laneCards'],
    selectedAgentId: string,
    selectedTerminalAgentId: string,
): string {
    if (lanes.length === 0) {
        return '<p class="muted">Worker lanes will appear here once the runtime has assigned them.</p>';
    }
    return lanes.map((lane) => `
        <div
            class="chat-row chat-row-${lane.needsAttention ? 'attention' : lane.waitingForServer ? 'watch' : 'neutral'}${lane.agentId === selectedAgentId ? ' selected' : ''}${lane.agentId === selectedTerminalAgentId ? ' terminal-selected' : ''}"
            data-live-progress-agent="${escapeHtml(lane.agentId)}">
            <div class="chat-sender">${escapeHtml(lane.title)}</div>
            <pre class="chat-text">${escapeHtml(
                [lane.status, lane.meta, lane.assignmentSnippet, lane.detailSnippet]
                    .filter(Boolean)
                    .join(' · '),
            )}</pre>
            ${focusActionButtons(
                {
                    text: lane.detailSnippet || lane.assignmentSnippet || lane.status,
                    agentId: lane.agentId,
                    terminalAgentId: lane.agentId,
                },
                'data-live-progress-action',
            )}
        </div>
    `).join('');
}

function buildLiveProgressSnapshot(state: TeamAppShellState): LiveProgressSnapshot {
    const agents = flattenAgentTree(state.agents);
    const workerAgents = agents.filter((agent) =>
        !new Set(['wizard-main', 'erasmus']).has(agent.id) && !isFenrusAgentId(agent.id));
    const completedAgents = agents.filter((agent) => isCompletedAgentStatus(agent.status));
    const blockedAgents = agents.filter((agent) => agent.needsAttention || isBlockedAgentStatus(agent.status));
    const waitingAgents = agents.filter((agent) => agent.waitingForServer);
    const pendingResumeAgentIds = new Set(state.pendingResumeAgents.map((entry) => entry.agentId));
    const laneCards = workerAgents.map((agent) => ({
        agentId: agent.id,
        title: agent.title,
        status: agent.status || 'idle',
        meta: [agent.provider, agent.backend, agent.waitingForServer ? `waiting ${Math.round(agent.serverWaitMs / 100) / 10}s` : '']
            .filter(Boolean)
            .join(' · '),
        assignmentSnippet: snippet(agent.assignment || '', 120),
        detailSnippet: snippet(agent.statusReason || agent.latestReview || '', 140),
        needsAttention: agent.needsAttention || isBlockedAgentStatus(agent.status),
        waitingForServer: agent.waitingForServer,
    }));
    const completedEntries = completedAgents.map((agent) => ({
        text: `${agent.title}: ${agent.statusReason || agent.status || 'completed'}`,
        agentId: agent.id,
        terminalAgentId: agent.id,
        tone: 'neutral' as const,
    }));
    const blockerEntries = [
        ...state.pendingResumeAgents.map((entry) =>
            ({
                text: `${entry.agentId}: ${[
                entry.waitForNetwork ? 'waiting for network' : '',
                entry.automaticRetry ? `auto-retry ${entry.resumeAttempts}` : '',
                entry.detail,
                ].filter(Boolean).join(' · ')}`,
                agentId: entry.agentId,
                terminalAgentId: entry.agentId,
                tone: entry.automaticRetry || entry.waitForNetwork ? 'watch' as const : 'attention' as const,
            })),
        ...blockedAgents
            .filter((agent) => !pendingResumeAgentIds.has(agent.id))
            .map((agent) => ({
                text: `${agent.title}: ${agent.statusReason || agent.status || 'needs attention'}`,
                agentId: agent.id,
                terminalAgentId: agent.id,
                tone: 'attention' as const,
            })),
    ];
    const riskEntries = [
        !state.networkAvailable
            ? {
                text: `Network is degraded${state.networkProbeFailures > 0 ? ` (${state.networkProbeFailures} failed probes)` : ''}.`,
                tone: 'watch' as const,
            }
            : '',
        state.openIncidentCount > 0
            ? {
                text: `${state.openIncidentCount} runtime incident${state.openIncidentCount === 1 ? '' : 's'} still need review.`,
                tone: 'attention' as const,
            }
            : '',
        ...waitingAgents.map((agent) => ({
            text: `${agent.title}: waiting${agent.serverWaitMs > 0 ? ` ${Math.round(agent.serverWaitMs / 100) / 10}s` : ''} on provider responses.`,
            agentId: agent.id,
            terminalAgentId: agent.id,
            tone: 'watch' as const,
        })),
        state.stateAuditRunning ? { text: 'State audit is still running.', tone: 'watch' as const } : '',
    ].filter(Boolean) as ShellListEntry[];
    const latestVerifiedText = snippet(
        state.recentResultSummary
        || state.selectedAgentDetails?.latestReview
        || state.summaryText,
        180,
    );
    const evidenceSnippet = blockerEntries[0]?.text
        || riskEntries[0]?.text
        || completedEntries[0]?.text
        || laneCards[0]?.detailSnippet
        || laneCards[0]?.assignmentSnippet
        || latestVerifiedText;
    return {
        completedCount: completedAgents.length,
        blockedCount: Math.max(blockerEntries.length, blockedAgents.length),
        waitingCount: waitingAgents.length,
        laneCards,
        completedEntries,
        blockerEntries,
        riskEntries,
        latestVerifiedText,
        evidenceSnippet,
    };
}

function buildRuntimeGuidance(state: TeamAppShellState, liveProgress: LiveProgressSnapshot): RuntimeGuidance {
    const agents = flattenAgentTree(state.agents);
    const blockedAgent = agents.find((agent) => agent.needsAttention || isBlockedAgentStatus(agent.status));
    const firstPendingResume = state.pendingResumeAgents[0];
    const environmentIssues = environmentIssueLines(state);

    if (state.trustStatus === 'prompt_required') {
        return {
            severity: 'attention',
            statusText: environmentIssues[0] || 'Project trust approval is still required before the runtime can continue.',
            nextActionText: 'Approve project trust from this shell, then refresh the session state if you still need to confirm the runtime moved forward.',
            recoveryText: 'Recovery is blocked until trust approval succeeds.',
            primaryAction: {
                command: 'approve-project-trust',
                label: 'Approve Project Trust',
            },
            secondaryAction: {
                command: 'refresh',
                label: 'Refresh',
            },
        };
    }

    if (state.trustStatus === 'denied' || state.trustStatus === 'write_failed') {
        return {
            severity: 'attention',
            statusText: environmentIssues[0] || 'Project trust is blocking the runtime.',
            nextActionText: 'Request project trust again from this shell, then refresh once the runtime is ready to continue.',
            recoveryText: 'Recovery is manual because the runtime cannot continue until trust is healthy.',
            primaryAction: {
                command: 'request-project-trust',
                label: 'Request Project Trust',
            },
            secondaryAction: {
                command: 'refresh',
                label: 'Refresh',
            },
        };
    }

    if (hasBlockingMcpStatus(state.mcpStatus)) {
        return {
            severity: 'attention',
            statusText: environmentIssues[0] || `MCP setup is blocked: ${humanizeStatusToken(state.mcpStatus)}.`,
            nextActionText: 'Repair the launcher or MCP bridge in the active runtime, then refresh this shell.',
            recoveryText: 'The runtime cannot launch affected agents until MCP setup is healthy.',
            primaryAction: {
                command: 'refresh',
                label: 'Refresh',
            },
            secondaryAction: {
                command: 'health-sweep',
                label: 'Run Health Sweep',
            },
        };
    }

    if (firstPendingResume) {
        const statusText = `${firstPendingResume.agentId} paused${firstPendingResume.detail ? `: ${firstPendingResume.detail}` : '.'}`;
        const automaticRecovery = firstPendingResume.automaticRetry || firstPendingResume.waitForNetwork;
        return {
            severity: automaticRecovery ? 'watch' : 'attention',
            statusText,
            nextActionText: automaticRecovery
                ? (firstPendingResume.waitForNetwork
                    ? 'No action is needed right now; this lane will auto-retry when the network recovers.'
                    : 'No action is needed right now; the runtime already has an automatic retry queued.')
                : 'Use Resume Paused Work to retry the blocked lane, then inspect the affected terminal if it pauses again.',
            recoveryText: automaticRecovery ? 'Recovery is automatic unless the same lane fails repeatedly.' : 'Recovery is manual until the paused lane resumes successfully.',
            primaryAction: {
                command: 'resume-pending',
                label: `Resume Paused Work${state.pendingResumeCount > 1 ? ` (${state.pendingResumeCount})` : ''}`,
            },
            secondaryAction: {
                command: 'health-sweep',
                label: 'Run Health Sweep',
            },
        };
    }

    if (blockedAgent) {
        return {
            severity: 'attention',
            statusText: `${blockedAgent.title} needs attention${blockedAgent.statusReason ? `: ${blockedAgent.statusReason}` : '.'}`,
            nextActionText: 'Open the blocked lane terminal or run Force Oversight before continuing the session.',
            recoveryText: 'Recovery is manual because the runtime has flagged a lane for operator review.',
            primaryAction: {
                command: 'force-oversight',
                label: 'Force Oversight',
            },
            secondaryAction: {
                command: 'health-sweep',
                label: 'Run Health Sweep',
            },
        };
    }

    if (state.openIncidentCount > 0) {
        return {
            severity: 'watch',
            statusText: `${state.openIncidentCount} runtime incident${state.openIncidentCount === 1 ? '' : 's'} need review.`,
            nextActionText: 'Run Health Sweep to refresh the recovery view and confirm whether the incidents can be auto-resolved.',
            recoveryText: 'Recovery is guided: the runtime can suggest repairs, but you should review the incident summary.',
            primaryAction: {
                command: 'health-sweep',
                label: 'Run Health Sweep',
            },
            secondaryAction: {
                command: 'force-oversight',
                label: 'Force Oversight',
            },
        };
    }

    if (!state.networkAvailable) {
        return {
            severity: 'watch',
            statusText: `Network is degraded${state.networkProbeFailures > 0 ? ` after ${state.networkProbeFailures} failed probe${state.networkProbeFailures === 1 ? '' : 's'}` : ''}.`,
            nextActionText: 'No action is needed right now; the runtime will keep waiting and retry once connectivity returns.',
            recoveryText: 'Recovery is automatic while the network stays degraded.',
            primaryAction: {
                command: 'refresh',
                label: 'Refresh',
            },
            secondaryAction: {
                command: 'health-sweep',
                label: 'Run Health Sweep',
            },
        };
    }

    if (liveProgress.waitingCount > 0) {
        return {
            severity: 'watch',
            statusText: `${liveProgress.waitingCount} lane${liveProgress.waitingCount === 1 ? ' is' : 's are'} waiting on provider responses.`,
            nextActionText: 'No action is needed right now; keep the shell open and inspect the active lane terminal only if it stalls.',
            recoveryText: 'Recovery is automatic while the runtime waits for provider responses.',
            primaryAction: {
                command: 'refresh',
                label: 'Refresh',
            },
        };
    }

    if (state.recentResultSummary.trim()) {
        return {
            severity: 'healthy',
            statusText: 'Latest verified output is available.',
            nextActionText: 'Review the live progress and send a follow-up when you want to steer the next step.',
            recoveryText: 'No recovery is needed right now.',
            primaryAction: {
                command: 'refresh',
                label: 'Refresh',
            },
            secondaryAction: {
                command: 'flush-snapshot',
                label: 'Flush Snapshot',
            },
        };
    }

    if (state.phase.trim().toLowerCase() === 'idle') {
        return {
            severity: 'healthy',
            statusText: 'The in-editor runtime is idle and ready for work.',
            nextActionText: 'Start Session to launch a new run in this shell.',
            recoveryText: 'No recovery is needed because the runtime is idle.',
            primaryAction: {
                command: 'start-session',
                label: 'Start Session',
            },
        };
    }

    return {
        severity: 'healthy',
        statusText: `${state.sessionTitle || 'Current session'} is active across ${Math.max(liveProgress.laneCards.length, 1)} lane${liveProgress.laneCards.length === 1 ? '' : 's'}.`,
        nextActionText: 'No action is needed right now; monitor the current lanes or send a follow-up to steer the run.',
        recoveryText: 'Recovery remains automatic unless a lane is flagged for attention.',
        primaryAction: {
            command: 'refresh',
            label: 'Refresh',
        },
    };
}

function runtimeModeLabel(runtimeMode: string): string {
    if (runtimeMode === 'extension') {
        return 'in-editor extension runtime';
    }
    if (runtimeMode === 'console') {
        return 'in-editor console runtime';
    }
    if (runtimeMode === 'standalone') {
        return 'standalone Wizard runtime window';
    }
    return runtimeMode || 'runtime unresolved';
}

function launchLabels(runtimeMode: string): { primary: string; secondary: string } {
    if (runtimeMode === 'extension') {
        return {
            primary: 'Start In-Editor Runtime',
            secondary: 'Attach Local Session',
        };
    }
    if (runtimeMode === 'console') {
        return {
            primary: 'Start In-Editor Runtime',
            secondary: 'Start Additional In-Editor Runtime',
        };
    }
    if (runtimeMode === 'standalone') {
        return {
            primary: 'Start Standalone Runtime',
            secondary: 'Start Additional Standalone Runtime',
        };
    }
    return {
        primary: 'Start Runtime',
        secondary: 'Start Additional Runtime',
    };
}

export function describeTeamAppShellPresentation(state: TeamAppShellState): TeamAppShellPresentation {
    const selectedAgentTitle = state.selectedAgentDetails?.title
        || state.agents[0]?.title
        || state.selectedAgentId
        || '';
    const selectedAgentAssignmentSnippet = state.selectedAgentDetails?.assignment
        ? snippet(state.selectedAgentDetails.assignment)
        : '';
    const selectedAgentReviewSnippet = state.selectedAgentDetails?.latestReview
        ? snippet(state.selectedAgentDetails.latestReview)
        : '';
    const flattenedAgents = flattenAgentTree(state.agents);
    const latestChatLine = state.chat.length > 0 ? state.chat[state.chat.length - 1] : undefined;
    const labels = launchLabels(state.runtimeMode);
    const liveProgress = buildLiveProgressSnapshot(state);
    const guidance = buildRuntimeGuidance(state, liveProgress);
    const counts = countAgentProgress(state.agents);
    return {
        sessionTitle: state.sessionTitle,
        runtimeMode: state.runtimeMode,
        runtimeModeLabel: runtimeModeLabel(state.runtimeMode),
        prefersInEditorShell: state.runtimeMode === 'console' || state.runtimeMode === 'extension',
        primaryLaunchLabel: labels.primary,
        secondaryLaunchLabel: labels.secondary,
        showsAttachLatestControl: state.runtimeMode !== 'extension',
        selectedAgentId: state.selectedAgentId,
        selectedTerminalAgentId: state.selectedTerminalAgentId,
        selectedAgentTitle,
        selectedAgentNeedsAttention: Boolean(state.selectedAgentDetails?.needsAttention),
        selectedAgentAssignmentSnippet,
        selectedAgentReviewSnippet,
        hasTerminalSelector: flattenedAgents.length > 0,
        terminalSelectableCount: flattenedAgents.length,
        hasStartupPanel: true,
        startupTeamMode: state.startupProfile.teamMode,
        startupLauncherPreset: state.startupProfile.launcherPreset,
        startupFenrusLauncherSelection: state.startupProfile.fenrusLauncherSelection,
        startupDangerousMode: state.startupProfile.dangerousMode,
        startupCommandSnippet: snippet(state.startupProfile.command, 80),
        hasRuntimeGuidance: true,
        guidanceSeverity: guidance.severity,
        guidanceStatusSnippet: snippet(guidance.statusText),
        guidanceNextActionSnippet: snippet(guidance.nextActionText),
        guidanceRecoverySnippet: snippet(guidance.recoveryText),
        terminalTraceVisible: state.terminalShowLowSignal,
        agentCount: counts.total,
        activeInstanceCount: state.activeInstances.length,
        recentRestoreCount: state.recentRestoreSessions.length,
        hasChatPanel: true,
        chatLineCount: state.chat.length,
        chatHasContent: state.chat.length > 0,
        chatPlaceholderVisible: state.chat.length === 0,
        latestChatSnippet: latestChatLine ? snippet(latestChatLine.text || '') : '',
        hasSummaryPanel: true,
        summaryHasContent: Boolean(state.summaryText.trim()),
        summaryPlaceholderVisible: !state.summaryText.trim(),
        summarySnippet: snippet(state.summaryText),
        hasLiveProgressPanel: true,
        completedAgentCount: liveProgress.completedCount,
        blockedAgentCount: liveProgress.blockedCount,
        waitingAgentCount: liveProgress.waitingCount,
        liveProgressSnippet: liveProgress.evidenceSnippet,
        liveLaneCount: liveProgress.laneCards.length,
        hasTerminalPanel: true,
        terminalHasContent: Boolean(state.terminalBody.trim()),
        terminalPlaceholderVisible: !state.terminalBody.trim(),
        terminalSnippet: snippet(state.terminalBody),
    };
}

function includesEscapedValue(html: string, value: string): boolean {
    return Boolean(value) && html.includes(escapeHtml(value));
}

export function summarizeRenderedTeamAppShell(
    html: string,
    presentation: TeamAppShellPresentation,
): TeamAppRenderedHtmlSummary {
    const contentEvidence = [
        includesEscapedValue(html, presentation.guidanceStatusSnippet),
        includesEscapedValue(html, presentation.guidanceNextActionSnippet),
        includesEscapedValue(html, presentation.guidanceRecoverySnippet),
        includesEscapedValue(html, presentation.latestChatSnippet),
        includesEscapedValue(html, presentation.summarySnippet),
        includesEscapedValue(html, presentation.liveProgressSnippet),
        includesEscapedValue(html, presentation.terminalSnippet),
        includesEscapedValue(html, presentation.selectedAgentAssignmentSnippet),
        includesEscapedValue(html, presentation.selectedAgentReviewSnippet),
    ];
    return {
        hasHeroSection: html.includes('data-shell-section="hero"'),
        hasOverviewSection: html.includes('data-shell-section="overview"'),
        hasRuntimeToolbar: html.includes('data-shell-section="runtime-toolbar"'),
        hasRuntimeGuidanceSection: html.includes('data-shell-section="runtime-guidance"'),
        hasStartupDefaultsSection: html.includes('data-shell-section="startup-defaults"'),
        hasStartupLauncherHelp: html.includes('data-shell-control="startup-launcher-help"'),
        hasPromptSection: html.includes('data-shell-section="prompt"'),
        hasChatSection: html.includes('data-shell-section="chat"'),
        hasSummarySection: html.includes('data-shell-section="summary"'),
        hasHealthRecoverySection: html.includes('data-shell-section="health-recovery"'),
        hasRecoveryQueueDetail: html.includes('data-shell-section="recovery-queue"'),
        hasLiveProgressSection: html.includes('data-shell-section="live-progress"'),
        hasTerminalSection: html.includes('data-shell-section="terminal"'),
        hasPrimaryLaunchControl: html.includes('data-shell-control="launch-primary"'),
        hasSecondaryLaunchControl: html.includes('data-shell-control="launch-secondary"'),
        hasAttachLatestControl: html.includes('data-shell-control="attach-latest"'),
        hasOverviewCards: html.includes('class="overview-card'),
        overviewCardCount: html.match(/class="overview-card/g)?.length ?? 0,
        hasTerminalSelectorControl: html.includes('data-shell-control="terminal-selector"'),
        hasLiveLaneCards: html.includes('data-live-progress-agent="'),
        liveLaneCardCount: html.match(/data-live-progress-agent="/g)?.length ?? 0,
        hasLiveLaneFocusControls: html.includes('data-live-progress-action="focus-lane"'),
        liveLaneTerminalShortcutCount: html.match(/data-live-progress-action="open-terminal"/g)?.length ?? 0,
        hasRecoveryFocusControls: html.includes('data-recovery-action="focus-lane"'),
        recoveryFocusControlCount: html.match(/data-recovery-action="/g)?.length ?? 0,
        showsLiveLaneAssignments: html.includes('data-live-progress-agent="') && html.includes('Current lanes'),
        showsRuntimeModeLabel: includesEscapedValue(html, presentation.runtimeModeLabel),
        showsGuidanceStatusSnippet: contentEvidence[0],
        showsGuidanceNextActionSnippet: contentEvidence[1],
        showsGuidanceRecoverySnippet: contentEvidence[2],
        showsSelectedTerminalAgent: Boolean(presentation.selectedTerminalAgentId)
            && html.includes(`data-agent="${escapeHtml(presentation.selectedTerminalAgentId)}"`),
        showsLatestChatSnippet: contentEvidence[3],
        showsSummarySnippet: contentEvidence[4],
        showsLiveProgressSnippet: contentEvidence[5],
        showsTerminalSnippet: contentEvidence[6],
        showsSelectedAgentAssignmentSnippet: contentEvidence[7],
        showsSelectedAgentReviewSnippet: contentEvidence[8],
        contentEvidenceCount: contentEvidence.filter(Boolean).length,
    };
}

export function renderTeamAppShell(
    state: TeamAppShellState,
    webview: vscode.Webview,
    extensionUri: vscode.Uri,
): string {
    const sharedCss = webview.asWebviewUri(vscode.Uri.joinPath(extensionUri, 'media', 'styles', 'shared.css'));
    const shellCss = webview.asWebviewUri(vscode.Uri.joinPath(extensionUri, 'media', 'styles', 'team-app-shell.css'));
    const nonce = String(Date.now());
    const liveProgress = buildLiveProgressSnapshot(state);
    const launcherOptions = [
        { value: 'codex', label: 'Codex' },
        { value: 'claude-code', label: 'Claude Code' },
        { value: 'claude-legacy', label: 'Claude (legacy)' },
        { value: 'custom-legacy', label: 'Custom (legacy)' },
        { value: 'gemini', label: 'Gemini' },
    ];
    const fenrusOptions = [
        { value: 'default', label: 'Default' },
        ...launcherOptions,
    ];
    const presentation = describeTeamAppShellPresentation(state);
    const guidance = buildRuntimeGuidance(state, liveProgress);
    const overview = overviewCards(state, liveProgress);
    const launcherHelpText = state.startupProfile.command.trim()
        ? 'Command override is active for new workers. The extension will try that command first when it launches or resumes local lanes.'
        : `The shell prefers ${launcherPresetLabel(state.startupProfile.launcherPreset)} for new workers. If that launcher is unavailable, the extension will try another installed launcher before failing.`;
    const environmentIssues = environmentIssueLines(state);
    const guidanceButtons = [guidance.primaryAction, guidance.secondaryAction]
        .filter((entry): entry is NonNullable<typeof entry> => Boolean(entry))
        .map((entry, index) => `
            <button class="btn${index === 0 ? '' : ' btn-secondary'}" data-command="${escapeHtml(entry.command)}">
                ${escapeHtml(entry.label)}
            </button>
        `)
        .join('');

    return `<!DOCTYPE html>
<html lang="en">
<head>
    <meta charset="UTF-8" />
    <meta http-equiv="Content-Security-Policy" content="default-src 'none'; img-src ${webview.cspSource} https: data:; style-src ${webview.cspSource} 'unsafe-inline'; script-src 'nonce-${nonce}';">
    <meta name="viewport" content="width=device-width, initial-scale=1.0" />
    <link href="${sharedCss}" rel="stylesheet" />
    <link href="${shellCss}" rel="stylesheet" />
    <title>Wizard Erasmus</title>
</head>
<body class="shell">
    <header class="hero card fade-in" data-shell-section="hero">
        <div>
            <p class="eyebrow">Wizard Erasmus</p>
            <h1>${escapeHtml(state.sessionTitle)}</h1>
            <p class="muted">${escapeHtml(state.statusLine)}</p>
        </div>
        <div class="hero-meta">
            <span class="badge">${escapeHtml(state.runtimeStatus)}</span>
            <span class="badge">${escapeHtml(state.runtimeMode)}</span>
            ${state.automationPrefix ? `<span class="badge">${escapeHtml(state.automationPrefix)}</span>` : ''}
        </div>
    </header>

    <section class="overview-grid fade-in" data-shell-section="overview">
        ${overview.map((card) => `
            <article class="overview-card overview-${escapeHtml(card.tone)}">
                <p class="eyebrow">${escapeHtml(card.label)}</p>
                <p class="overview-value">${escapeHtml(card.value)}</p>
                <p class="muted">${escapeHtml(card.detail)}</p>
            </article>
        `).join('')}
    </section>

    <section class="panel-section fade-in guidance-strip guidance-${escapeHtml(guidance.severity)}" data-shell-section="runtime-guidance">
        <p class="eyebrow">Runtime Guidance</p>
        <p><strong>${escapeHtml(guidance.statusText)}</strong></p>
        <p class="muted"><strong>Next action:</strong> ${escapeHtml(guidance.nextActionText)}</p>
        <p class="muted"><strong>Recovery:</strong> ${escapeHtml(guidance.recoveryText)}</p>
        ${guidanceButtons ? `<div class="action-row wrap">${guidanceButtons}</div>` : ''}
    </section>

    <section class="panel-section fade-in" data-shell-section="runtime-toolbar">
        <div class="toolbar responsive-grid responsive-2col">
            <button class="btn" data-command="launch" data-shell-control="launch-primary">${escapeHtml(presentation.primaryLaunchLabel)}</button>
            <button class="btn btn-secondary" data-command="launch-window" data-shell-control="launch-secondary">${escapeHtml(presentation.secondaryLaunchLabel)}</button>
            ${presentation.showsAttachLatestControl
                ? '<button class="btn btn-secondary" data-command="attach-latest" data-shell-control="attach-latest">Attach Latest</button>'
                : ''}
            <button class="btn btn-secondary" data-command="restore-latest">Restore Latest</button>
            <button class="btn btn-danger" data-command="close-runtime">Close Runtime</button>
            <button class="btn btn-secondary" data-command="refresh">Refresh</button>
            <button class="btn btn-secondary" data-command="export">Export Snapshot</button>
            <button class="btn btn-ghost" data-command="pick-restore">Restore Session</button>
        </div>
        <div class="runtime-note">
            <div><strong>Runtime:</strong> ${escapeHtml(state.runtimePath || 'unresolved')}</div>
            <div><strong>Repo:</strong> ${escapeHtml(state.repoRoot || 'unresolved')}</div>
            <div><strong>Active instances:</strong> ${escapeHtml(String(state.activeInstanceCount))}</div>
            <div><strong>Mode:</strong> ${escapeHtml(presentation.runtimeModeLabel)}</div>
        </div>
        ${presentation.prefersInEditorShell
            ? `<p class="muted">${
                state.runtimeMode === 'extension'
                    ? 'This shell stays inside VS Code and uses the extension-local Wizard runtime so chat, summary, and terminals remain in one place.'
                    : 'This shell stays inside VS Code and reuses the shared Wizard runtime contract without opening a separate window by default.'
            }</p>`
            : ''}
        ${state.lastError ? `<p class="error-box">${escapeHtml(state.lastError)}</p>` : ''}
    </section>

    <section class="panel-section fade-in" data-shell-section="startup-defaults">
        <h2>Startup Defaults</h2>
        <p class="muted">These mirror the shared Wizard runtime startup controls and apply to new or resumed work launched from this shell.</p>
        <div class="settings-grid responsive-grid responsive-2col">
            <label class="settings-field">
                <span class="muted">Team Mode</span>
                <select id="startupTeamMode" class="field">
                    ${selectOptions(
                        [
                            { value: 'simple', label: 'Simple' },
                            { value: 'full', label: 'Full' },
                        ],
                        state.startupProfile.teamMode,
                    )}
                </select>
            </label>
            <label class="settings-field">
                <span class="muted">Shared Launcher</span>
                <select id="startupLauncherPreset" class="field">
                    ${selectOptions(launcherOptions, state.startupProfile.launcherPreset)}
                </select>
            </label>
            <label class="settings-field">
                <span class="muted">Fenrus Launcher</span>
                <select id="startupFenrusLauncher" class="field">
                    ${selectOptions(fenrusOptions, state.startupProfile.fenrusLauncherSelection)}
                </select>
            </label>
            <label class="settings-field">
                <span class="muted">Command Override</span>
                <input id="startupCommand" class="field" value="${escapeHtml(state.startupProfile.command)}" placeholder="Optional launcher command override" />
            </label>
            <label class="settings-field">
                <span class="muted">Model Override</span>
                <input id="startupModel" class="field" value="${escapeHtml(state.startupProfile.model)}" placeholder="Leave blank for the launcher default" />
            </label>
            <label class="settings-field">
                <span class="muted">Reasoning Effort</span>
                <input id="startupReasoningEffort" class="field" value="${escapeHtml(state.startupProfile.reasoningEffort)}" placeholder="Leave blank for the launcher default" />
            </label>
        </div>
        <label class="checkbox-row">
            <input id="startupDangerousMode" type="checkbox"${state.startupProfile.dangerousMode ? ' checked' : ''} />
            <span>Dangerous mode for the shared launcher</span>
        </label>
        <p class="muted" data-shell-control="startup-launcher-help">${escapeHtml(launcherHelpText)}</p>
        <div class="action-row">
            <button class="btn btn-secondary" data-command="apply-startup-profile">Apply Startup Defaults</button>
        </div>
    </section>

    <section class="panel-section fade-in" data-shell-section="prompt">
        <h2>Prompt</h2>
        <p class="muted">Start a fresh Wizard session or continue the current one without dropping into the old worker-management flow.</p>
        <textarea id="startPrompt" class="field" placeholder="Describe the task for the Wizard runtime...">${escapeHtml(state.promptText)}</textarea>
        <div class="action-row">
            <button class="btn" data-command="start-session">Start Session</button>
        </div>
        <textarea id="followUpPrompt" class="field" placeholder="Send a follow-up to the current session..."></textarea>
        <div class="action-row">
            <button class="btn btn-secondary" data-command="send-follow-up">Send Follow-Up</button>
        </div>
    </section>

    <section class="grid responsive-grid responsive-2col fade-in">
        <div class="panel-section" data-shell-section="chat">
            <h2>Agents</h2>
            ${state.agents.length > 0 ? `<div class="chip-grid">${agentButtons(state.agents)}</div>` : '<p class="muted">No agent tree yet.</p>'}
        </div>
        <div class="panel-section" data-shell-section="summary">
            <h2>Active Instances</h2>
            ${state.activeInstances.length > 0 ? `<div class="chip-grid">${activeInstanceButtons(state.activeInstances)}</div>` : '<p class="muted">No active Wizard runtime instances are visible in the automation beacon right now.</p>'}
        </div>
        <div class="panel-section" data-shell-section="health-recovery">
            <h2>Recent Restores</h2>
            ${state.recentRestoreSessions.length > 0 ? `<div class="chip-grid">${restoreButtons(state.recentRestoreSessions)}</div>` : '<p class="muted">No saved sessions have been observed yet.</p>'}
        </div>
    </section>

    <section class="grid responsive-grid responsive-2col fade-in">
        <div class="panel-section">
            <h2>Chat</h2>
            <div class="scroll-panel">${chatRows(state)}</div>
        </div>
        <div class="panel-section">
            <h2>Summary</h2>
            <div class="content-block">${selectedAgentPanel(state)}</div>
            ${state.summaryText ? `<pre class="content-block">${escapeHtml(state.summaryText)}</pre>` : '<p class="muted">Summary becomes available after the Wizard runtime has something meaningful to report.</p>'}
            ${state.summaryDetail ? `<p class="muted">${escapeHtml(state.summaryDetail)}</p>` : ''}
        </div>
    </section>

    <section class="grid responsive-grid responsive-2col fade-in">
        <div class="panel-section">
            <h2>Health & Recovery</h2>
            <div class="chip-grid">${healthBadges(state)}</div>
            ${environmentIssues.length > 0
                ? `<div data-shell-section="environment-issues">${listRows(plainEntries(environmentIssues, 'attention'), '')}</div>`
                : ''}
            ${state.lastActivityEvent || state.lastActivityDetail ? `<p class="muted"><strong>Last activity:</strong> ${escapeHtml(
                [state.lastActivityEvent, state.lastActivityDetail].filter(Boolean).join(' · '),
            )}</p>` : ''}
            ${state.recentResultSummary ? `<pre class="content-block">${escapeHtml(state.recentResultSummary)}</pre>` : '<p class="muted">Recent result excerpts will appear here as the runtime progresses.</p>'}
            <div data-shell-section="recovery-queue">
                <p class="muted"><strong>Recovery queue</strong></p>
                ${pendingResumeRows(state.pendingResumeAgents)}
                <p class="muted"><strong>Needs attention</strong></p>
                ${listRows(liveProgress.blockerEntries, 'No blocked lanes are visible right now.', 'data-recovery-action')}
                <p class="muted"><strong>Open runtime risks</strong></p>
                ${listRows(liveProgress.riskEntries, 'No extra runtime risks are currently highlighted.')}
            </div>
            <div class="action-row">
                <button class="btn btn-secondary" data-command="force-oversight">Force Oversight</button>
                <button class="btn btn-secondary" data-command="health-sweep">Run Health Sweep</button>
                <button class="btn btn-secondary" data-command="resume-pending">Resume Paused Work${state.pendingResumeCount > 0 ? ` (${escapeHtml(String(state.pendingResumeCount))})` : ''}</button>
                <button class="btn btn-ghost" data-command="flush-snapshot">Flush Snapshot</button>
            </div>
        </div>
        <div class="panel-section" data-shell-section="live-progress">
            <h2>Live Progress</h2>
            <div class="chip-grid">
                <span class="badge">Completed: ${escapeHtml(String(liveProgress.completedCount))}</span>
                <span class="badge">Blocked: ${escapeHtml(String(liveProgress.blockedCount))}</span>
                <span class="badge">Waiting: ${escapeHtml(String(liveProgress.waitingCount))}</span>
            </div>
            <p class="muted"><strong>Current lanes</strong></p>
            ${liveProgressLaneRows(liveProgress.laneCards, state.selectedAgentId, state.selectedTerminalAgentId)}
            ${liveProgress.latestVerifiedText
                ? `<p class="muted"><strong>Latest verified output</strong></p><pre class="content-block">${escapeHtml(liveProgress.latestVerifiedText)}</pre>`
                : '<p class="muted">Verified output excerpts will appear here once the runtime has something concrete to report.</p>'}
            <p class="muted"><strong>Current blockers</strong></p>
            ${listRows(liveProgress.blockerEntries, 'No paused agents or blocking issues are visible right now.', 'data-live-progress-action')}
            <p class="muted"><strong>Completed recently</strong></p>
            ${listRows(liveProgress.completedEntries, 'Completed agent updates will appear here as work lands.', 'data-live-progress-action')}
            <p class="muted"><strong>Open risks</strong></p>
            ${listRows(liveProgress.riskEntries, 'No extra runtime risks are currently highlighted.', 'data-live-progress-action')}
        </div>
    </section>

    <section class="panel-section fade-in" data-shell-section="terminal">
        <h2>Shell Terminal</h2>
        <p class="muted">Keep the inline terminal here for quick steering, then pop the selected lane into the dedicated Agent Terminal when you need deeper output and controls.</p>
        <p><strong>${escapeHtml(state.terminalTitle)}</strong></p>
        ${state.terminalMeta ? `<p class="muted">${escapeHtml(state.terminalMeta)}</p>` : ''}
        ${state.agents.length > 0 ? `
            <div class="chip-grid terminal-selector" data-shell-control="terminal-selector">
                ${terminalAgentButtons(state)}
            </div>
        ` : ''}
        ${state.terminalBody ? `<pre class="content-block">${escapeHtml(state.terminalBody)}</pre>` : '<p class="muted">Select an agent to inspect its terminal transcript.</p>'}
        <textarea id="terminalPrompt" class="field" placeholder="Send terminal input to ${escapeHtml(state.selectedTerminalAgentId || 'the selected agent')}..."></textarea>
        <div class="action-row">
            <button class="btn btn-secondary" data-command="open-agent-terminal" data-agent="${escapeHtml(state.selectedTerminalAgentId)}" data-shell-control="open-agent-terminal">Open In Agent Terminal</button>
            <button class="btn btn-ghost" data-command="toggle-terminal-trace" data-enabled="${state.terminalShowLowSignal ? 'false' : 'true'}">${state.terminalShowLowSignal ? 'Hide Low-Signal Trace' : 'Show Low-Signal Trace'}</button>
            <button class="btn btn-secondary" data-command="send-terminal" data-agent="${escapeHtml(state.selectedTerminalAgentId)}">Send To Terminal</button>
        </div>
    </section>

    <script nonce="${nonce}">
        const vscode = acquireVsCodeApi();
        const valueFor = (id) => {
            const element = document.getElementById(id);
            return element && 'value' in element ? element.value : '';
        };
        const checkedFor = (id) => {
            const element = document.getElementById(id);
            return Boolean(element && 'checked' in element && element.checked);
        };
        document.body.addEventListener('click', (event) => {
            const target = event.target.closest('[data-command]');
            if (!target) {
                return;
            }
            const command = target.getAttribute('data-command');
            const payload = { command };
            if (command === 'apply-startup-profile') {
                payload.teamMode = valueFor('startupTeamMode');
                payload.launcherPreset = valueFor('startupLauncherPreset');
                payload.fenrusLauncherSelection = valueFor('startupFenrusLauncher');
                payload.commandText = valueFor('startupCommand');
                payload.model = valueFor('startupModel');
                payload.reasoningEffort = valueFor('startupReasoningEffort');
                payload.dangerousMode = checkedFor('startupDangerousMode');
            } else if (command === 'start-session') {
                payload.prompt = valueFor('startPrompt');
            } else if (command === 'send-follow-up') {
                payload.prompt = valueFor('followUpPrompt');
            } else if (command === 'select-agent') {
                payload.agentId = target.getAttribute('data-agent');
            } else if (command === 'select-terminal-agent') {
                payload.agentId = target.getAttribute('data-agent');
            } else if (command === 'open-agent-terminal') {
                payload.agentId = target.getAttribute('data-agent');
            } else if (command === 'send-terminal') {
                payload.agentId = target.getAttribute('data-agent');
                payload.text = valueFor('terminalPrompt');
            } else if (command === 'toggle-terminal-trace') {
                payload.enabled = target.getAttribute('data-enabled') === 'true';
            } else if (command === 'attach-instance') {
                payload.instanceId = target.getAttribute('data-instance-id');
            } else if (command === 'restore-path') {
                payload.path = target.getAttribute('data-path');
            }
            vscode.postMessage(payload);
        });
    </script>
</body>
</html>`;
}
