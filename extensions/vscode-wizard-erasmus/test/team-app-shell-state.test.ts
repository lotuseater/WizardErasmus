import assert from 'node:assert/strict';
import { describe, it } from 'node:test';

const moduleCtor = require('module') as { _load: (...args: unknown[]) => unknown };
const moduleLoad = moduleCtor._load.bind(moduleCtor);

moduleCtor._load = function patchedLoad(request: unknown, parent: unknown, isMain: unknown) {
    if (request === 'vscode') {
        return {
            Uri: {
                joinPath: (...args: unknown[]) => ({
                    toString: () => args.join('/'),
                }),
            },
        };
    }
    return moduleLoad(request, parent, isMain);
};

import { disconnectedShellState, shellStateFromInspect } from '../src/team-app-shell-state';
import { describeTeamAppShellPresentation, renderTeamAppShell, summarizeRenderedTeamAppShell } from '../src/team-app-shell-render';

moduleCtor._load = moduleLoad;

describe('team-app shell state', () => {
    it('maps inspect payloads into Team App shell state', () => {
        const state = shellStateFromInspect(
            {
                repoRoot: '/repo',
                runtimeMode: 'standalone',
                runtimePath: '/repo/build-host/wizard_team_app',
                automationPrefix: '_test',
            },
            {
                snapshot: {
                    session_title: 'Session A',
                    phase: 'running',
                    team_mode: 'full',
                    default_profile: {
                        preset: 'codex',
                        dangerous_mode: false,
                        command: 'codex',
                        args: '--cd /repo',
                        model: 'gpt-5.3-codex',
                        reasoning_effort: 'high',
                    },
                    fenrus_launcher_selection: 'claude-code',
                    fenrus_launcher_follows_shared_profile: false,
                    prompt: 'Ship the feature',
                    terminal_show_low_signal: true,
                    open_incident_count: 2,
                    pending_resumes: 1,
                    network_available: false,
                    last_activity_event: 'prompt_completed',
                    last_activity_detail: 'worker-1 review completed',
                    recent_result_summary: 'Worker 1 review is complete and ready for the next step.',
                    pending_resume_agents: [
                        {
                            agent_id: 'worker-2',
                            wait_for_network: true,
                            automatic_retry: true,
                            resume_attempts: 2,
                            detail: 'Waiting for connectivity before retrying.',
                        },
                    ],
                    selected_agent: 'worker-1',
                    selected_terminal_id: 'worker-1',
                    active_provider_by_agent: { erasmus: 'codex', 'worker-1': 'claude' },
                    session_backend_by_agent: { erasmus: 'pty', 'worker-1': 'stream_json' },
                    agent_status_by_agent: { erasmus: 'running', 'worker-1': 'reviewing' },
                    agent_status_reason_by_agent: { 'worker-1': 'waiting on review' },
                    agent_needs_attention_by_agent: { 'worker-1': true },
                    agent_attention_summary_by_agent: { 'worker-1': 'waiting for operator intervention after a stalled review turn' },
                    agent_approval_state_by_agent: { 'worker-1': 'approved' },
                    agent_protocol_state_by_agent: { 'worker-1': 'response_in_progress' },
                    agent_waiting_for_server_by_agent: { 'worker-1': true },
                    agent_server_wait_ms_by_agent: { 'worker-1': 4200 },
                    desired_launch_profile_by_agent: {
                        'worker-1': {
                            preset: 'codex',
                            use_default: false,
                            follow_default_launcher: false,
                            model: 'gpt-5.3-codex',
                            reasoning_effort: 'high',
                        },
                    },
                    tree_children_by_agent: { erasmus: ['worker-1'], 'worker-1': [] },
                    worker_subplan_states: {
                        'worker-1': {
                            assignment: 'Review the launch profile defaults and verify the shared config path.',
                            erasmus_review: 'Tighten the repro steps before changing defaults.',
                            fenrus_review: 'Looks safe once the verification lane is explicit.',
                        },
                    },
                    completion_review_states: {
                        'worker-1': {
                            primary_reviewer: 'erasmus',
                            primary_review: 'Primary review says the worker can proceed.',
                        },
                    },
                    recent_restore_sessions: [
                        {
                            state_path: '/tmp/restore.json',
                            session_title: 'Restored Run',
                            phase: 'complete',
                            saved_at: 42,
                        },
                    ],
                    watchdog_state: {
                        state_audit_running: true,
                        network_probe_failures: 3,
                        open_incident_count: 2,
                    },
                },
                summary_text: '## Summary',
                terminals_by_agent: {
                    'worker-1': 'terminal output',
                },
                chat: [
                    { sender: 'Erasmus', text: 'Planning now.', plan_related: true },
                    { sender: 'Worker 1', text: 'Review is in progress.' },
                ],
            },
        );

        assert.equal(state.connected, true);
        assert.equal(state.sessionTitle, 'Session A');
        assert.equal(state.phase, 'running');
        assert.equal(state.selectedAgentId, 'worker-1');
        assert.equal(state.selectedTerminalAgentId, 'worker-1');
        assert.equal(state.terminalShowLowSignal, true);
        assert.equal(state.terminalBody, 'terminal output');
        assert.match(state.terminalMeta, /claude/);
        assert.match(state.terminalMeta, /trace shown/);
        assert.equal(state.chat.length, 2);
        assert.equal(state.agents.length, 1);
        assert.equal(state.agents[0].children[0].id, 'worker-1');
        assert.equal(state.agents[0].children[0].needsAttention, true);
        assert.equal(state.recentRestoreSessions[0].statePath, '/tmp/restore.json');
        assert.equal(state.openIncidentCount, 2);
        assert.equal(state.pendingResumeCount, 1);
        assert.equal(state.pendingResumeAgents[0]?.agentId, 'worker-2');
        assert.equal(state.networkAvailable, false);
        assert.equal(state.networkProbeFailures, 3);
        assert.equal(state.stateAuditRunning, true);
        assert.equal(state.lastActivityEvent, 'prompt_completed');
        assert.match(state.recentResultSummary, /review is complete/i);
        assert.match(state.statusLine, /Incidents: 2/);
        assert.equal(state.selectedAgentDetails?.agentId, 'worker-1');
        assert.equal(state.selectedAgentDetails?.needsAttention, true);
        assert.match(state.selectedAgentDetails?.attentionSummary || '', /operator intervention/i);
        assert.equal(state.selectedAgentDetails?.launcherPreset, 'codex');
        assert.equal(state.selectedAgentDetails?.model, 'gpt-5.3-codex');
        assert.equal(state.selectedAgentDetails?.usesDefaultProfile, false);
        assert.match(state.selectedAgentDetails?.assignment || '', /launch profile defaults/i);
        assert.match(state.selectedAgentDetails?.latestReview || '', /Primary review says/i);
        assert.equal(state.selectedAgentDetails?.latestReviewSource, 'erasmus');
        assert.equal(state.startupProfile.teamMode, 'full');
        assert.equal(state.startupProfile.launcherPreset, 'codex');
        assert.equal(state.startupProfile.fenrusLauncherSelection, 'claude-code');
        assert.equal(state.startupProfile.fenrusLauncherFollowsSharedProfile, false);
        assert.equal(state.startupProfile.dangerousMode, false);
        assert.equal(state.startupProfile.command, 'codex --cd /repo');
        assert.equal(state.startupProfile.model, 'gpt-5.3-codex');
        assert.equal(state.startupProfile.reasoningEffort, 'high');

        const presentation = describeTeamAppShellPresentation(state);

        assert.equal(presentation.hasRuntimeGuidance, true);
        assert.equal(presentation.guidanceSeverity, 'watch');
        assert.match(presentation.guidanceStatusSnippet, /worker-2 paused/i);
        assert.match(presentation.guidanceNextActionSnippet, /auto-retry|resume paused work/i);
        assert.match(presentation.guidanceRecoverySnippet, /automatic/i);

        const html = renderTeamAppShell(
            state,
            {
                asWebviewUri(uri: { toString(): string }) {
                    return { toString: () => uri.toString() };
                },
            } as never,
            {
                path: '/tmp/extension',
            } as never,
        );
        const renderedSummary = summarizeRenderedTeamAppShell(html, presentation);

        assert.match(html, /Recovery queue/i);
        assert.match(html, /waiting for network/i);
        assert.match(html, /Command override is active for new workers/i);
        assert.equal(renderedSummary.hasRecoveryFocusControls, true);
        assert.equal(renderedSummary.recoveryFocusControlCount >= 2, true);
        assert.match(html, /Review Lane/);
        assert.match(html, /Review Terminal/);
        assert.match(html, /Open In Agent Terminal/);
        assert.match(html, /Shell Terminal/);
    });

    it('builds a disconnected shell state with the runtime hint', () => {
        const state = disconnectedShellState('/repo', 'console', '/repo/build-host/wizard_team_app_console', 'Launch it');

        assert.equal(state.connected, false);
        assert.equal(state.repoRoot, '/repo');
        assert.equal(state.runtimeMode, 'console');
        assert.equal(state.runtimePath, '/repo/build-host/wizard_team_app_console');
        assert.match(state.statusLine, /Launch it/);
        assert.equal(state.startupProfile.launcherPreset, 'codex');
    });

    it('describes shell presentation from the mapped shell state', () => {
        const state = shellStateFromInspect(
            {
                repoRoot: '/repo',
                runtimeMode: 'console',
                runtimePath: '/repo/build-host/wizard_team_app_console',
                automationPrefix: '_test',
            },
            {
                snapshot: {
                    session_title: 'Session B',
                    phase: 'running',
                    team_mode: 'simple',
                    default_profile: {
                        preset: 'claude-code',
                        dangerous_mode: true,
                        command: 'claude',
                        model: 'best',
                        reasoning_effort: 'max',
                    },
                    fenrus_launcher_selection: 'default',
                    selected_agent: 'worker-1',
                    selected_terminal_id: 'worker-1',
                    terminal_show_low_signal: false,
                    active_provider_by_agent: { 'worker-1': 'codex' },
                    session_backend_by_agent: { 'worker-1': 'pty' },
                    agent_status_by_agent: { 'worker-1': 'running' },
                    tree_children_by_agent: { 'worker-1': [] },
                },
                summary_text: 'Summary body',
                terminals_by_agent: {
                    'worker-1': 'terminal output',
                },
                chat: [
                    { sender: 'Worker 1', text: 'hello from chat' },
                ],
            },
        );

        const presentation = describeTeamAppShellPresentation(state);

        assert.equal(presentation.sessionTitle, 'Session B');
        assert.equal(presentation.runtimeMode, 'console');
        assert.equal(presentation.showsAttachLatestControl, true);
        assert.equal(presentation.hasLiveProgressPanel, true);
        assert.equal(presentation.completedAgentCount, 0);
        assert.equal(presentation.blockedAgentCount, 0);
        assert.equal(presentation.waitingAgentCount, 0);
        assert.equal(presentation.liveProgressSnippet, 'Summary body');
        assert.equal(presentation.liveLaneCount, 1);
        assert.equal(presentation.hasTerminalSelector, true);
        assert.equal(presentation.terminalSelectableCount, 1);
        assert.equal(presentation.hasStartupPanel, true);
        assert.equal(presentation.startupTeamMode, 'simple');
        assert.equal(presentation.startupLauncherPreset, 'claude-code');
        assert.equal(presentation.startupFenrusLauncherSelection, 'default');
        assert.equal(presentation.startupDangerousMode, true);
        assert.match(presentation.startupCommandSnippet, /claude/);
        assert.equal(presentation.hasRuntimeGuidance, true);
        assert.equal(presentation.guidanceSeverity, 'healthy');
        assert.match(presentation.guidanceStatusSnippet, /latest verified output|session b is active/i);
        assert.match(presentation.guidanceNextActionSnippet, /follow-up|no action is needed/i);
        assert.match(presentation.guidanceRecoverySnippet, /no recovery|automatic/i);
        assert.equal(presentation.chatHasContent, true);
        assert.equal(presentation.summaryHasContent, true);
        assert.equal(presentation.terminalHasContent, true);
        assert.equal(presentation.terminalTraceVisible, false);
        assert.match(presentation.latestChatSnippet, /hello from chat/);
        assert.match(presentation.summarySnippet, /Summary body/);
        assert.match(presentation.terminalSnippet, /terminal output/);

        const html = renderTeamAppShell(
            state,
            {
                asWebviewUri(uri: { toString(): string }) {
                    return { toString: () => uri.toString() };
                },
            } as never,
            {
                path: '/tmp/extension',
            } as never,
        );
        const renderedSummary = summarizeRenderedTeamAppShell(html, presentation);

        assert.equal(renderedSummary.hasHeroSection, true);
        assert.equal(renderedSummary.hasOverviewSection, true);
        assert.equal(renderedSummary.hasRuntimeToolbar, true);
        assert.equal(renderedSummary.hasRuntimeGuidanceSection, true);
        assert.equal(renderedSummary.hasStartupDefaultsSection, true);
        assert.equal(renderedSummary.hasStartupLauncherHelp, true);
        assert.equal(renderedSummary.hasPromptSection, true);
        assert.equal(renderedSummary.hasChatSection, true);
        assert.equal(renderedSummary.hasSummarySection, true);
        assert.equal(renderedSummary.hasHealthRecoverySection, true);
        assert.equal(renderedSummary.hasRecoveryQueueDetail, true);
        assert.equal(renderedSummary.hasLiveProgressSection, true);
        assert.equal(renderedSummary.hasTerminalSection, true);
        assert.equal(renderedSummary.hasPrimaryLaunchControl, true);
        assert.equal(renderedSummary.hasSecondaryLaunchControl, true);
        assert.equal(renderedSummary.hasAttachLatestControl, true);
        assert.equal(renderedSummary.hasOverviewCards, true);
        assert.equal(renderedSummary.overviewCardCount, 5);
        assert.equal(renderedSummary.hasTerminalSelectorControl, true);
        assert.equal(renderedSummary.hasLiveLaneCards, true);
        assert.equal(renderedSummary.liveLaneCardCount, 1);
        assert.equal(renderedSummary.hasLiveLaneFocusControls, true);
        assert.equal(renderedSummary.liveLaneTerminalShortcutCount >= 1, true);
        assert.equal(renderedSummary.hasRecoveryFocusControls, false);
        assert.equal(renderedSummary.recoveryFocusControlCount, 0);
        assert.equal(renderedSummary.showsLiveLaneAssignments, true);
        assert.equal(renderedSummary.showsRuntimeModeLabel, true);
        assert.equal(renderedSummary.showsGuidanceStatusSnippet, true);
        assert.equal(renderedSummary.showsGuidanceNextActionSnippet, true);
        assert.equal(renderedSummary.showsGuidanceRecoverySnippet, true);
        assert.equal(renderedSummary.showsSelectedTerminalAgent, true);
        assert.equal(renderedSummary.showsLatestChatSnippet, true);
        assert.equal(renderedSummary.showsSummarySnippet, true);
        assert.equal(renderedSummary.showsLiveProgressSnippet, true);
        assert.equal(renderedSummary.showsTerminalSnippet, true);
        assert.equal(renderedSummary.contentEvidenceCount >= 3, true);
        assert.match(html, /Focus Lane/);
        assert.match(html, /Open Agent Terminal/);
    });

    it('hides the redundant attach-latest control in extension mode', () => {
        const state = disconnectedShellState('/repo', 'extension', '/repo/extensions/vscode-wizard-erasmus', 'Start it');
        const presentation = describeTeamAppShellPresentation(state);

        const html = renderTeamAppShell(
            state,
            {
                asWebviewUri(uri: { toString(): string }) {
                    return { toString: () => uri.toString() };
                },
            } as never,
            {
                path: '/tmp/extension',
            } as never,
        );
        const renderedSummary = summarizeRenderedTeamAppShell(html, presentation);

        assert.equal(presentation.showsAttachLatestControl, false);
        assert.equal(presentation.liveLaneCount, 0);
        assert.equal(presentation.hasRuntimeGuidance, true);
        assert.equal(renderedSummary.hasAttachLatestControl, false);
        assert.equal(renderedSummary.hasOverviewSection, true);
        assert.equal(renderedSummary.hasOverviewCards, true);
        assert.equal(renderedSummary.hasRuntimeGuidanceSection, true);
        assert.equal(renderedSummary.hasLiveLaneCards, false);
        assert.equal(renderedSummary.liveLaneCardCount, 0);
        assert.equal(renderedSummary.hasLiveLaneFocusControls, false);
        assert.equal(renderedSummary.liveLaneTerminalShortcutCount, 0);
        assert.equal(renderedSummary.hasRecoveryFocusControls, false);
        assert.equal(renderedSummary.recoveryFocusControlCount, 0);
        assert.equal(renderedSummary.showsLiveLaneAssignments, false);
        assert.doesNotMatch(html, /Attach Latest/);
    });

    it('surfaces trust and mcp blockers in the shell guidance', () => {
        const state = shellStateFromInspect(
            {
                repoRoot: '/repo',
                runtimeMode: 'standalone',
                runtimePath: '/repo/build-host/wizard_team_app',
                automationPrefix: '_test',
            },
            {
                snapshot: {
                    session_title: 'Blocked Session',
                    phase: 'planning',
                    team_mode: 'full',
                    default_profile: {
                        preset: 'codex',
                        dangerous_mode: true,
                        command: 'codex',
                    },
                    mcp_status: 'missing_bridge',
                    mcp_detail: 'wizard-codex bridge executable was not found.',
                    trust_status: 'prompt_required',
                    pending_trust_project: '/repo',
                    selected_agent: '',
                    selected_terminal_id: '',
                    tree_children_by_agent: {},
                },
                summary_text: '',
            },
        );

        assert.equal(state.mcpStatus, 'missing_bridge');
        assert.match(state.mcpDetail, /bridge executable/i);
        assert.equal(state.trustStatus, 'prompt_required');
        assert.equal(state.pendingTrustProject, '/repo');
        assert.match(state.statusLine, /Trust: prompt_required/);
        assert.match(state.statusLine, /MCP: missing_bridge/);

        const presentation = describeTeamAppShellPresentation(state);
        assert.equal(presentation.guidanceSeverity, 'attention');
        assert.match(presentation.guidanceStatusSnippet, /trust approval/i);
        assert.match(presentation.guidanceNextActionSnippet, /approve project trust from this shell/i);
        assert.match(presentation.guidanceRecoverySnippet, /blocked until trust approval/i);

        const html = renderTeamAppShell(
            state,
            {
                asWebviewUri(uri: { toString(): string }) {
                    return { toString: () => uri.toString() };
                },
            } as never,
            {
                path: '/tmp/extension',
            } as never,
        );

        assert.match(html, /MCP: missing bridge/i);
        assert.match(html, /Trust: prompt required/i);
        assert.match(html, /Project trust approval is still required for \/repo/i);
        assert.match(html, /wizard-codex bridge executable was not found/i);
        assert.match(html, /Approve Project Trust/i);
    });

    it('offers a trust re-request action when trust was denied', () => {
        const state = shellStateFromInspect(
            {
                repoRoot: '/repo',
                runtimeMode: 'standalone',
                runtimePath: '/repo/build-host/wizard_team_app',
                automationPrefix: '_test',
            },
            {
                snapshot: {
                    session_title: 'Denied Session',
                    phase: 'planning',
                    team_mode: 'full',
                    default_profile: {
                        preset: 'codex',
                        dangerous_mode: true,
                        command: 'codex',
                    },
                    trust_status: 'denied',
                    pending_trust_project: '/repo',
                    selected_agent: '',
                    selected_terminal_id: '',
                    tree_children_by_agent: {},
                },
                summary_text: '',
            },
        );

        const presentation = describeTeamAppShellPresentation(state);
        assert.equal(presentation.guidanceSeverity, 'attention');
        assert.match(presentation.guidanceStatusSnippet, /project trust/i);
        assert.match(presentation.guidanceNextActionSnippet, /request project trust again from this shell/i);

        const html = renderTeamAppShell(
            state,
            {
                asWebviewUri(uri: { toString(): string }) {
                    return { toString: () => uri.toString() };
                },
            } as never,
            {
                path: '/tmp/extension',
            } as never,
        );

        assert.match(html, /Request Project Trust/i);
        assert.match(html, /Refresh/i);
    });

    it('treats team-scoped fenrus ids as Fenrus instead of a worker lane', () => {
        const state = shellStateFromInspect(
            {
                repoRoot: '/repo',
                runtimeMode: 'extension',
                runtimePath: '/repo/extensions/vscode-wizard-erasmus',
                automationPrefix: 'extension-local',
            },
            {
                snapshot: {
                    session_title: 'Fenrus Session',
                    phase: 'running',
                    team_mode: 'full',
                    default_profile: {
                        preset: 'codex',
                        dangerous_mode: true,
                        command: 'codex',
                    },
                    selected_agent: 'fenrus-team-1',
                    selected_terminal_id: 'fenrus-team-1',
                    active_provider_by_agent: {
                        erasmus: 'codex',
                        'fenrus-team-1': 'codex',
                        'worker-1': 'codex',
                    },
                    session_backend_by_agent: {
                        erasmus: 'stored-state',
                        'fenrus-team-1': 'local-process',
                        'worker-1': 'local-process',
                    },
                    agent_status_by_agent: {
                        erasmus: 'running',
                        'fenrus-team-1': 'reviewing',
                        'worker-1': 'working',
                    },
                    tree_children_by_agent: {
                        erasmus: ['worker-1'],
                        'fenrus-team-1': [],
                        'worker-1': [],
                    },
                },
                summary_text: 'Summary body',
                terminals_by_agent: {
                    'fenrus-team-1': 'fenrus terminal',
                    'worker-1': 'worker terminal',
                },
            },
        );

        assert.equal(state.terminalTitle, 'Fenrus Terminal');
        assert.equal(state.agents.some((agent) => agent.title === 'Fenrus'), true);

        const presentation = describeTeamAppShellPresentation(state);
        assert.equal(presentation.liveLaneCount, 1);
        assert.equal(presentation.selectedAgentTitle, 'Fenrus');
    });
});
