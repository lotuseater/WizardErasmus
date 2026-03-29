import * as vscode from 'vscode';

import { collectTeamSubtasks } from './fenrus';
import { RecoveryTracker, describeRecoveryAction, fallbackActionForSuggestion, RecoveryObservationTarget, timeoutForSuggestion } from './recovery';
import { AgentInfo, formatAgentLabel, getAgentId, getTeamBelief, getTeamDependencies, isFenrusAgent, isStaleAgent, summarizeCriticalPath, summarizeTeam, TeamAlert, TeamData, TeamDependency, TeamEvent, TeamSnapshot } from './team-model';
import { RecoverySuggestion, WizardService } from './wizard-service';

type NodeKind = 'overview' | 'alert' | 'team' | 'member' | 'belief' | 'dependency' | 'context-header' | 'context-item' | 'instance' | 'error';

export interface TreeNode {
    kind: NodeKind;
    label: string;
    description?: string;
    tooltip?: string;
    team?: TeamData;
    member?: AgentInfo;
    instance?: AgentInfo;
    alert?: TeamAlert;
    contextItem?: { key: string; value: string; priority: string };
    dependency?: TeamDependency;
    children?: TreeNode[];
}

function buildOverviewNode(snapshot: TeamSnapshot): TreeNode {
    const children = snapshot.alerts.length > 0
        ? snapshot.alerts.map((alert) => ({
            kind: 'alert' as const,
            label: alert.message,
            description: alert.code,
            alert,
        }))
        : [{
            kind: 'alert' as const,
            label: 'No active team alerts.',
            description: 'healthy',
        }];

    return {
        kind: 'overview',
        label: 'Overview',
        description: `${snapshot.stats.rootTeams} teams · ${snapshot.stats.totalMembers} members · ${snapshot.alerts.length} alerts`,
        tooltip: [
            `Teams: ${snapshot.stats.totalTeams} total (${snapshot.stats.rootTeams} roots)`,
            `Members: ${snapshot.stats.totalMembers}`,
            `Stuck: ${snapshot.stats.stuckWorkers}`,
            `Stale: ${snapshot.stats.staleWorkers}`,
            `Solo instances: ${snapshot.stats.soloInstances}`,
            `Fenrus attached: ${snapshot.stats.fenrusPresent ? 'yes' : 'no'}`,
            snapshot.runtime ? `Fenrus launcher: ${snapshot.runtime.fenrusEnabled ? (snapshot.runtime.fenrusAvailable ? 'available' : 'unavailable') : 'disabled'}` : '',
            snapshot.runtime?.recoveryEnabled !== undefined ? `Recovery: ${snapshot.runtime.recoveryEnabled ? snapshot.runtime.recoveryMode || 'enabled' : 'disabled'}` : '',
        ].filter(Boolean).join('\n'),
        children,
    };
}

function latestTeamEvent(snapshot: TeamSnapshot | undefined, teamId: string, instanceId?: string): TeamEvent | undefined {
    return (snapshot?.events || []).find((event) => event.team_id === teamId && (!instanceId || event.instance_id === instanceId));
}

function formatEventLine(event: TeamEvent | undefined): string | undefined {
    if (!event) {
        return undefined;
    }

    const action = event.event_type.replace(/_/g, ' ');
    const mode = event.auto_applied ? 'auto' : 'manual';
    const details = typeof event.details_json === 'string'
        ? (() => {
            try {
                return JSON.parse(event.details_json) as Record<string, unknown>;
            } catch {
                return undefined;
            }
        })()
        : event.details as Record<string, unknown> | undefined;
    const resumeReady = details && typeof details === 'object' && details.resume_packet ? ' · resume packet ready' : '';
    return `Recovery: ${action} (${mode})${resumeReady} - ${event.summary}`;
}

function formatDependencyLine(team: TeamData, dependency: TeamDependency): string {
    const targetMember = dependency.target_instance_id
        ? (team.members || []).find((member) => getAgentId(member) === dependency.target_instance_id)
        : undefined;
    const targetLabel = targetMember ? formatAgentLabel(targetMember) : dependency.target_instance_id;
    if (dependency.dependency_kind === 'worker' && targetLabel) {
        return `Depends on ${targetLabel}: ${dependency.dependency_label}`;
    }
    return `${dependency.dependency_kind}: ${dependency.dependency_label}`;
}

export class TeamTreeProvider implements vscode.TreeDataProvider<TreeNode>, vscode.Disposable {
    private readonly onDidChangeEmitter = new vscode.EventEmitter<TreeNode | undefined>();
    readonly onDidChangeTreeData = this.onDidChangeEmitter.event;
    private readonly recoveryTracker = new RecoveryTracker();
    private readonly pendingRecoveries = new Map<string, { action: string; summary: string; timeoutAt: number }>();

    private roots: TreeNode[] = [];
    private snapshot: TeamSnapshot | undefined;
    private refreshTimer: NodeJS.Timeout | undefined;

    constructor(private readonly service: WizardService) {
        this.startRefreshLoop();
        void this.reload();
    }

    dispose(): void {
        if (this.refreshTimer) {
            clearInterval(this.refreshTimer);
        }
    }

    resetRefreshLoop(): void {
        if (this.refreshTimer) {
            clearInterval(this.refreshTimer);
        }
        this.startRefreshLoop();
        void this.reload();
    }

    async refresh(): Promise<void> {
        await this.reload();
    }

    async getSnapshot(forceReload = false): Promise<TeamSnapshot> {
        if (!this.snapshot || forceReload) {
            await this.reload();
        }

        if (!this.snapshot) {
            throw new Error('Wizard Erasmus snapshot is unavailable.');
        }

        return this.snapshot;
    }

    getTeams(): TeamData[] {
        return this.snapshot?.teams || [];
    }

    private startRefreshLoop(): void {
        const runtime = this.service.getRuntimeConfig();
        this.refreshTimer = setInterval(() => {
            void this.reload();
        }, runtime.refreshIntervalMs);
    }

    private async reload(): Promise<void> {
        try {
            this.snapshot = await this.service.loadSnapshot();
            this.rebuildRoots();
            const recoveryApplied = await this.runRecovery(this.snapshot);
            if (recoveryApplied) {
                this.snapshot = await this.service.loadSnapshot();
                this.rebuildRoots();
            }
        } catch (error) {
            const message = error instanceof Error ? error.message : String(error);
            this.snapshot = undefined;
            this.roots = [{
                kind: 'error',
                label: 'Wizard Erasmus unavailable',
                description: 'health check recommended',
                tooltip: message,
            }];
        }

        this.onDidChangeEmitter.fire(undefined);
    }

    private rebuildRoots(): void {
        if (!this.snapshot) {
            this.roots = [];
            return;
        }

        const roots: TreeNode[] = [buildOverviewNode(this.snapshot)];

        for (const team of this.snapshot.teams) {
            roots.push(this.buildTeamNode(team));
        }

        for (const instance of this.snapshot.soloInstances) {
            roots.push({
                kind: 'instance',
                label: formatAgentLabel(instance),
                description: instance.state || 'unknown',
                instance,
            });
        }

        this.roots = roots;
    }

    private async runRecovery(snapshot: TeamSnapshot): Promise<boolean> {
        const runtime = this.service.getRuntimeConfig();
        if (!runtime.recovery.enabled) {
            return false;
        }

        let changed = false;
        const targets = this.recoveryTracker.observe(snapshot, runtime.recovery);
        for (const target of targets) {
            if (this.pendingRecoveries.has(target.key)) {
                continue;
            }

            const suggestion = await this.service.suggestRecovery(target.team, target.member, target.observation);
            if (!suggestion) {
                continue;
            }

            if (!runtime.recovery.autoReplaceAfterFailedRestart
                && suggestion.action === 'replace'
                && suggestion.reason === 'restart_failed_or_no_progress') {
                suggestion.action = 'escalate';
                suggestion.summary = 'Restart failed, but auto-replace is disabled. Escalating instead.';
                suggestion.confidence = 0.7;
                suggestion.confidence_level = 'medium';
                suggestion.auto_apply = false;
            }

            if (runtime.recovery.mode !== 'manual' && suggestion.confidence_level === 'high' && suggestion.auto_apply) {
                const applied = await this.applyRecoverySuggestion(target, suggestion, true);
                changed = changed || applied;
                continue;
            }

            this.queueRecoveryDecision(target, suggestion, runtime.recovery.mode !== 'manual');
        }

        return changed;
    }

    private queueRecoveryDecision(target: RecoveryObservationTarget, suggestion: RecoverySuggestion, allowTimeoutApply: boolean): void {
        const runtime = this.service.getRuntimeConfig();
        const timeoutMs = timeoutForSuggestion(runtime.recovery, suggestion);
        this.pendingRecoveries.set(target.key, {
            action: suggestion.action,
            summary: suggestion.summary,
            timeoutAt: Date.now() + timeoutMs,
        });
        this.onDidChangeEmitter.fire(undefined);

        const label = formatAgentLabel(target.member);
        const choices = ['Apply', 'Inspect', 'Skip'] as const;
        const message = `${label}: ${suggestion.summary}`;
        const timeoutPromise = new Promise<'timeout'>((resolve) => {
            setTimeout(() => resolve('timeout'), timeoutMs);
        });

        void (async () => {
            const selection = await Promise.race([
                vscode.window.showWarningMessage(message, ...choices),
                timeoutPromise,
            ]);

            if (!this.pendingRecoveries.has(target.key)) {
                return;
            }

            this.pendingRecoveries.delete(target.key);
            this.onDidChangeEmitter.fire(undefined);

            if (selection === 'timeout' && !allowTimeoutApply) {
                return;
            }

            if (selection === 'Inspect') {
                await this.inspectRecoveryTarget(target, suggestion);
                return;
            }

            if (selection === 'Skip') {
                return;
            }

            const action = selection === 'timeout'
                ? fallbackActionForSuggestion(suggestion)
                : suggestion.action;
            const appliedSuggestion: RecoverySuggestion = {
                ...suggestion,
                action,
            };
            await this.applyRecoverySuggestion(target, appliedSuggestion, selection === 'timeout' || selection === 'Apply');
        })();
    }

    private async inspectRecoveryTarget(target: RecoveryObservationTarget, suggestion: RecoverySuggestion): Promise<void> {
        const packet = await this.service.loadResumePacket(target.team, target.member);
        const document = await vscode.workspace.openTextDocument({
            language: 'json',
            content: JSON.stringify({
                team: target.team.name,
                member: formatAgentLabel(target.member),
                suggestion,
                observation: target.observation,
                resumePacket: packet || null,
            }, null, 2),
        });
        await vscode.window.showTextDocument(document, { preview: false });
    }

    private async applyRecoverySuggestion(target: RecoveryObservationTarget, suggestion: RecoverySuggestion, autoApplied: boolean): Promise<boolean> {
        let applied = false;
        try {
            switch (suggestion.action) {
                case 'read_output': {
                    const result = await this.service.readWorkerOutput(target.team, target.member, autoApplied);
                    if (result.result?.raw_text) {
                        const document = await vscode.workspace.openTextDocument({
                            language: 'text',
                            content: result.result.raw_text,
                        });
                        await vscode.window.showTextDocument(document, { preview: true, preserveFocus: true });
                    }
                    applied = true;
                    break;
                }
                case 'remind':
                    await this.service.sendWorkerReminder(target.team, target.member, undefined, autoApplied);
                    applied = true;
                    break;
                case 'restart':
                    await this.service.restartWorker(target.team, target.member, autoApplied);
                    applied = true;
                    break;
                case 'replace':
                    await this.service.replaceWorker(target.team, target.member, {
                        autoApplied,
                        stopOldInstance: false,
                    });
                    applied = true;
                    break;
                case 'request_evidence':
                    await this.service.requestWorkerEvidence(target.team, target.member, autoApplied);
                    applied = true;
                    break;
                case 'pause':
                    await this.service.pauseWorkerRecovery(target.team, target.member);
                    applied = true;
                    break;
                case 'escalate':
                    await this.service.escalateWorker(target.team, target.member, undefined, autoApplied);
                    applied = true;
                    break;
            }
        } catch (error) {
            const message = error instanceof Error ? error.message : String(error);
            await vscode.window.showErrorMessage(`Recovery action failed: ${message}`);
        }

        if (applied) {
            void this.reload();
        }
        return applied;
    }

    private buildTeamNode(team: TeamData): TreeNode {
        const runtime = this.service.getRuntimeConfig();
        const metrics = summarizeTeam(team, {
            fenrusName: runtime.fenrus.projectName,
            expectFenrus: runtime.fenrus.enabled,
            staleAfterMs: runtime.recovery.staleMinutes * 60 * 1000,
        });
        const children: TreeNode[] = [];
        const latestEvent = latestTeamEvent(this.snapshot, team.id);
        const pausedMembers = (team.members || []).filter((member) => member.status === 'paused').length;
        const recoveringMembers = (team.members || []).filter((member) => member.status === 'recovering').length;
        const criticalPathIds = summarizeCriticalPath(team);
        const criticalPathLabels = criticalPathIds.map((instanceId) => {
            const member = (team.members || []).find((item) => getAgentId(item) === instanceId);
            return member ? formatAgentLabel(member) : instanceId;
        });

        for (const member of team.members || []) {
            const memberId = getAgentId(member);
            const belief = getTeamBelief(team, memberId);
            const dependencies = getTeamDependencies(team, memberId);
            const memberChildren: TreeNode[] = [];
            if (belief) {
                memberChildren.push({
                    kind: 'belief',
                    label: belief.belief_summary,
                    description: belief.believed_state || belief.current_focus,
                    tooltip: [
                        belief.current_focus ? `Current focus: ${belief.current_focus}` : '',
                        belief.believed_state ? `Believed state: ${belief.believed_state}` : '',
                        belief.blocker ? `Blocker: ${belief.blocker}` : '',
                        belief.next_step ? `Next step: ${belief.next_step}` : '',
                        belief.confidence !== undefined ? `Confidence: ${belief.confidence}` : '',
                    ].filter(Boolean).join('\n'),
                });
            }
            for (const dependency of dependencies) {
                memberChildren.push({
                    kind: 'dependency',
                    label: formatDependencyLine(team, dependency),
                    description: dependency.status || (dependency.blocking ? 'blocking' : 'non-blocking'),
                    tooltip: [
                        `Type: ${dependency.dependency_kind}`,
                        dependency.target_instance_id ? `Target: ${dependency.target_instance_id}` : '',
                        dependency.source ? `Source: ${dependency.source}` : '',
                    ].filter(Boolean).join('\n'),
                    dependency,
                });
            }
            children.push({
                kind: 'member',
                label: formatAgentLabel(member),
                team,
                member,
                children: memberChildren,
            });
        }

        if ((team.context || []).length > 0) {
            children.push({
                kind: 'context-header',
                label: `Context (${team.context.length})`,
                children: team.context.map((contextItem) => ({
                    kind: 'context-item',
                    label: contextItem.key,
                    contextItem,
                    description: contextItem.value.substring(0, 60),
                    tooltip: `[${contextItem.priority}] ${contextItem.value}`,
                })),
            });
        }

        for (const subTeam of team.sub_teams || []) {
            children.push(this.buildTeamNode(subTeam));
        }

        const detailParts = [`${team.status}`, `${metrics.workerCount} members`];
        if (metrics.stuckWorkers > 0) {
            detailParts.push(`${metrics.stuckWorkers} stuck`);
        }
        if (metrics.staleWorkers > 0) {
            detailParts.push(`${metrics.staleWorkers} stale`);
        }
        if (metrics.helperCount > 0) {
            detailParts.push(`${metrics.helperCount} helper`);
        }
        if (pausedMembers > 0) {
            detailParts.push(`${pausedMembers} paused`);
        }
        if (recoveringMembers > 0) {
            detailParts.push(`${recoveringMembers} recovering`);
        }
        if (criticalPathLabels.length > 1) {
            detailParts.push(`critical path ${criticalPathLabels.length}`);
        }

        return {
            kind: 'team',
            label: team.name,
            description: detailParts.join(' · '),
            tooltip: [
                team.task,
                criticalPathLabels.length > 1 ? `Critical path: ${criticalPathLabels.join(' -> ')}` : '',
                buildFenrusTooltip(team),
                formatEventLine(latestEvent),
            ].filter(Boolean).join('\n\n'),
            team,
            children,
        };
    }

    getTreeItem(node: TreeNode): vscode.TreeItem {
        const item = new vscode.TreeItem(node.label);
        item.description = node.description;
        item.tooltip = node.tooltip;

        switch (node.kind) {
            case 'overview':
                item.collapsibleState = vscode.TreeItemCollapsibleState.Expanded;
                item.iconPath = new vscode.ThemeIcon('dashboard');
                item.contextValue = 'wizard-overview';
                break;
            case 'alert':
                item.collapsibleState = vscode.TreeItemCollapsibleState.None;
                item.iconPath = new vscode.ThemeIcon(
                    node.alert?.severity === 'error' ? 'error' :
                    node.alert?.severity === 'warning' ? 'warning' : 'info'
                );
                break;
            case 'team':
                item.collapsibleState = vscode.TreeItemCollapsibleState.Expanded;
                item.iconPath = new vscode.ThemeIcon(
                    node.team?.status === 'active' ? 'pulse' :
                    node.team?.status === 'completed' ? 'check' : 'organization'
                );
                item.contextValue = 'wizard-team';
                break;
            case 'member': {
                const member = node.member!;
                const runtime = this.service.getRuntimeConfig();
                const memberKey = `${node.team?.id || ''}:${getAgentId(member)}`;
                const pendingRecovery = this.pendingRecoveries.get(memberKey);
                const memberEvent = node.team ? latestTeamEvent(this.snapshot, node.team.id, getAgentId(member)) : undefined;
                const stale = isStaleAgent(member, Date.now(), runtime.recovery.staleMinutes * 60 * 1000);
                const belief = node.team ? getTeamBelief(node.team, getAgentId(member)) : undefined;
                const dependencies = node.team ? getTeamDependencies(node.team, getAgentId(member)) : [];
                item.collapsibleState = vscode.TreeItemCollapsibleState.None;
                item.iconPath = new vscode.ThemeIcon(
                    isFenrusAgent(member, runtime.fenrus.projectName) ? 'hubot' :
                    member.role === 'overseer' ? 'telescope' :
                    member.role === 'reviewer' ? 'eye' :
                    member.role === 'tester' ? 'beaker' :
                    member.status === 'paused' ? 'debug-pause' :
                    member.status === 'recovering' ? 'sync~spin' :
                    member.status === 'blocked' ? 'error' :
                    member.status === 'replaced' ? 'discard' :
                    member.status === 'stuck' ? 'warning' :
                    member.status === 'done' ? 'pass-filled' :
                    member.status === 'working' ? 'sync~spin' : 'circle-outline'
                );
                item.description = `${member.role || 'member'} · ${member.status || member.state || 'assigned'}${member.waiting_on_target ? ` · waiting on ${member.waiting_on_target}` : ''}${stale ? ' · stale' : ''}${pendingRecovery ? ` · pending ${describeRecoveryAction(pendingRecovery.action as RecoverySuggestion['action']).toLowerCase()}` : ''}`;
                item.tooltip = [
                    member.subtask ? `Task: ${member.subtask}` : '',
                    member.progress ? `Progress: ${member.progress}` : '',
                    member.project_path ? `Path: ${member.project_path}` : '',
                    member.current_task ? `Current task: ${member.current_task}` : '',
                    belief?.belief_summary ? `Belief: ${belief.belief_summary}` : '',
                    belief?.blocker ? `Belief blocker: ${belief.blocker}` : '',
                    dependencies.length > 0 ? `Dependencies:\n${dependencies.map((dependency) => `- ${formatDependencyLine(node.team!, dependency)}`).join('\n')}` : '',
                    member.status === 'paused' ? 'Recovery paused' : '',
                    formatEventLine(memberEvent),
                    pendingRecovery ? `Pending recovery: ${describeRecoveryAction(pendingRecovery.action as RecoverySuggestion['action'])}` : '',
                ].filter(Boolean).join('\n');
                item.contextValue = 'wizard-member';
                item.collapsibleState = (node.children && node.children.length > 0)
                    ? vscode.TreeItemCollapsibleState.Collapsed
                    : vscode.TreeItemCollapsibleState.None;
                item.command = {
                    command: 'wizard-erasmus.focusAgent',
                    title: 'Focus Agent',
                    arguments: [member],
                };
                break;
            }
            case 'belief':
                item.collapsibleState = vscode.TreeItemCollapsibleState.None;
                item.iconPath = new vscode.ThemeIcon('comment-discussion');
                item.contextValue = 'wizard-belief';
                break;
            case 'dependency':
                item.collapsibleState = vscode.TreeItemCollapsibleState.None;
                item.iconPath = new vscode.ThemeIcon('link');
                item.contextValue = 'wizard-dependency';
                break;
            case 'instance': {
                const instance = node.instance!;
                const runtime = this.service.getRuntimeConfig();
                item.collapsibleState = vscode.TreeItemCollapsibleState.None;
                item.iconPath = new vscode.ThemeIcon(
                    isFenrusAgent(instance, runtime.fenrus.projectName) ? 'hubot' :
                    instance.state === 'working' ? 'sync~spin' :
                    instance.state === 'idle' ? 'circle-filled' : 'circle-outline'
                );
                item.contextValue = 'wizard-instance';
                item.command = {
                    command: 'wizard-erasmus.focusAgent',
                    title: 'Focus Agent',
                    arguments: [instance],
                };
                break;
            }
            case 'context-header':
                item.collapsibleState = vscode.TreeItemCollapsibleState.Collapsed;
                item.iconPath = new vscode.ThemeIcon('book');
                break;
            case 'context-item':
                item.collapsibleState = vscode.TreeItemCollapsibleState.None;
                item.iconPath = new vscode.ThemeIcon(
                    node.contextItem?.priority === 'critical' ? 'error' :
                    node.contextItem?.priority === 'high' ? 'warning' : 'info'
                );
                break;
            case 'error':
                item.collapsibleState = vscode.TreeItemCollapsibleState.None;
                item.iconPath = new vscode.ThemeIcon('error');
                item.contextValue = 'wizard-error';
                break;
        }

        return item;
    }

    getChildren(node?: TreeNode): TreeNode[] {
        return node ? node.children || [] : this.roots;
    }
}

function buildFenrusTooltip(team: TeamData): string | undefined {
    const subtasks = collectTeamSubtasks(team);
    if (subtasks.length === 0) {
        return undefined;
    }

    return `Subtasks:\n${subtasks.map((subtask, index) => `${index + 1}. ${subtask}`).join('\n')}`;
}

export async function promptCreateTeam(service: WizardService): Promise<string | null> {
    const name = await vscode.window.showInputBox({
        placeHolder: 'auth-refactor',
        prompt: 'Team name',
    });
    if (!name) {
        return null;
    }

    const task = await vscode.window.showInputBox({
        placeHolder: 'Refactor auth: split JWT, OAuth, session handling',
        prompt: 'Task description (subtasks auto-generated)',
    });
    if (!task) {
        return null;
    }

    try {
        const created = await service.createTeam(name, task);
        const summaryParts = [`Team "${name}" created (${created.subtasks?.length || 0} subtasks)`];
        if (created.protocolContextCount) {
            summaryParts.push(`${created.protocolContextCount} teamwork protocol rules attached`);
        }
        if (created.auto_decomposition) {
            const decompositionSummary = `${created.auto_decomposition.complexity || 'unknown'} complexity`
                + (created.auto_decomposition.domains?.length ? ` across ${created.auto_decomposition.domains.join(', ')}` : '');
            summaryParts.push(decompositionSummary);
        }
        if (created.fenrus) {
            summaryParts.push(created.fenrus.attached ? created.fenrus.message : `Fenrus skipped: ${created.fenrus.message}`);
        }
        if (created.bootstrap) {
            const launched = created.bootstrap.workers?.length || 0;
            const failures = created.bootstrap.failures?.length || 0;
            const approvers = created.bootstrap.approved_by?.join(' + ');
            summaryParts.push(created.bootstrap.already_bootstrapped
                ? 'Workers were already running for this team'
                : `${launched} workers launched${approvers ? ` after ${approvers} approved the plan` : ''}`);
            if (failures > 0) {
                summaryParts.push(`${failures} worker launches failed`);
            }
        }
        await vscode.window.showInformationMessage(
            `${summaryParts.join('. ')}.`
        );
        return created.team_id;
    } catch (error) {
        const message = error instanceof Error ? error.message : String(error);
        await vscode.window.showErrorMessage(`Failed to create team: ${message}`);
        return null;
    }
}
