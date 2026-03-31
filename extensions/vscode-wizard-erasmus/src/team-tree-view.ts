import * as vscode from 'vscode';

import { snapshotToState } from './cli-bridge';
import { collectTeamSubtasks } from './fenrus';
import { RecoveryTracker, describeRecoveryAction, fallbackActionForSuggestion, RecoveryObservationTarget, timeoutForSuggestion } from './recovery';
import { AgentInfo, formatAgentLabel, getAgentId, getTeamBelief, getTeamDependencies, isFenrusAgent, isStaleAgent, TeamData, TeamDependency, TeamEvent, TeamSnapshot } from './team-model';
import { RecoverySuggestion, WizardService } from './wizard-service';

// ── Node types ──────────────────────────────────────────────────────

type NodeKind = 'team' | 'member' | 'belief' | 'dependency' | 'empty' | 'error';

export interface TreeNode {
    kind: NodeKind;
    label: string;
    description?: string;
    tooltip?: string;
    team?: TeamData;
    member?: AgentInfo;
    dependency?: TeamDependency;
    children?: TreeNode[];
}

// ── Tree provider ───────────────────────────────────────────────────

export class TeamTreeProvider implements vscode.TreeDataProvider<TreeNode>, vscode.Disposable {
    private readonly onDidChangeEmitter = new vscode.EventEmitter<TreeNode | undefined>();
    readonly onDidChangeTreeData = this.onDidChangeEmitter.event;
    private readonly recoveryTracker = new RecoveryTracker();
    private readonly pendingRecoveries = new Map<string, { action: string; summary: string; timeoutAt: number }>();

    private roots: TreeNode[] = [];
    private snapshot: TeamSnapshot | undefined;
    private refreshTimer: NodeJS.Timeout | undefined;
    private reloading = false;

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

    // ── Internals ───────────────────────────────────────────────────

    private startRefreshLoop(): void {
        const runtime = this.service.getRuntimeConfig();
        this.refreshTimer = setInterval(() => {
            void this.reload();
        }, runtime.refreshIntervalMs);
    }

    private async reload(): Promise<void> {
        if (this.reloading) {
            return;
        }
        this.reloading = true;
        let errorMsg: string | undefined;
        try {
            this.snapshot = await this.service.loadSnapshot();
            this.rebuildRoots();
            const recoveryApplied = await this.runRecovery(this.snapshot);
            if (recoveryApplied) {
                this.snapshot = await this.service.loadSnapshot();
                this.rebuildRoots();
            }
        } catch (error) {
            errorMsg = error instanceof Error ? error.message : String(error);
            this.service.log(`Snapshot load failed: ${errorMsg}`);
            this.snapshot = undefined;
            this.roots = [{
                kind: 'error',
                label: 'Could not load team state',
                description: 'click to retry',
                tooltip: errorMsg,
            }];
        } finally {
            this.reloading = false;
        }

        // Dump state for CLI bridge (Claude reads .wizard-state.json)
        this.service.dumpCliBridgeState(snapshotToState(this.snapshot, errorMsg));

        this.onDidChangeEmitter.fire(undefined);
    }

    private rebuildRoots(): void {
        if (!this.snapshot) {
            this.roots = [];
            return;
        }

        // Only show the first active team (simplicity: 0 or 1 team per window)
        const team = this.snapshot.teams[0];
        if (!team) {
            // No team — the welcomeContent in package.json shows the Create button
            this.roots = [];
            return;
        }

        this.roots = [this.buildTeamNode(team)];
    }

    // ── Recovery ────────────────────────────────────────────────────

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

            // Auto-restart failed workers in autonomous mode (medium+ confidence)
            if (runtime.recovery.mode === 'autonomous' && suggestion.action === 'restart'
                && suggestion.confidence_level !== 'low') {
                this.service.log(`Auto-restarting ${formatAgentLabel(target.member)} (autonomous mode)`);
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
                    await this.service.replaceWorker(target.team, target.member, { autoApplied, stopOldInstance: false });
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
            // Log instead of popup — auto-recovery failures are expected for stale/unregistered instances
            this.service.log(`Recovery action failed: ${message}`);
        }

        if (applied) {
            void this.reload();
        }
        return applied;
    }

    // ── Tree building ───────────────────────────────────────────────

    private buildTeamNode(team: TeamData): TreeNode {
        const runtime = this.service.getRuntimeConfig();
        const children: TreeNode[] = [];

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
                });
            }

            for (const dependency of dependencies) {
                const targetMember = dependency.target_instance_id
                    ? (team.members || []).find((m) => getAgentId(m) === dependency.target_instance_id)
                    : undefined;
                const targetLabel = targetMember ? formatAgentLabel(targetMember) : dependency.target_instance_id;
                memberChildren.push({
                    kind: 'dependency',
                    label: dependency.dependency_kind === 'worker' && targetLabel
                        ? `Depends on ${targetLabel}`
                        : `${dependency.dependency_kind}: ${dependency.dependency_label}`,
                    description: dependency.status || (dependency.blocking ? 'blocking' : ''),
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

        // Sub-teams (recursive)
        for (const subTeam of team.sub_teams || []) {
            children.push(this.buildTeamNode(subTeam));
        }

        const workerCount = (team.members || []).length;
        const fenrusAttached = (team.members || []).some((m) => isFenrusAgent(m, runtime.fenrus.projectName));

        return {
            kind: 'team',
            label: team.name,
            description: `${team.status} · ${workerCount} agents${fenrusAttached ? ' · Fenrus' : ''}`,
            tooltip: team.task,
            team,
            children,
        };
    }

    // ── TreeDataProvider ────────────────────────────────────────────

    getTreeItem(node: TreeNode): vscode.TreeItem {
        const item = new vscode.TreeItem(node.label);
        item.description = node.description;
        item.tooltip = node.tooltip;

        switch (node.kind) {
            case 'team':
                item.collapsibleState = vscode.TreeItemCollapsibleState.Expanded;
                item.iconPath = new vscode.ThemeIcon('organization');
                item.contextValue = 'wizard-team';
                break;

            case 'member': {
                const member = node.member!;
                const runtime = this.service.getRuntimeConfig();
                const stale = isStaleAgent(member, Date.now(), runtime.recovery.staleMinutes * 60 * 1000);
                const engine = member.launch_command ? member.launch_command.trim().split(/\s/)[0] : '';

                item.iconPath = new vscode.ThemeIcon(
                    isFenrusAgent(member, runtime.fenrus.projectName) ? 'hubot' :
                    member.role === 'overseer' ? 'telescope' :
                    member.role === 'reviewer' ? 'eye' :
                    member.status === 'done' ? 'pass-filled' :
                    member.status === 'stuck' ? 'warning' :
                    member.status === 'working' ? 'sync~spin' : 'circle-outline'
                );

                const parts = [member.role || 'worker'];
                if (member.status && member.status !== 'assigned') {
                    parts.push(member.status);
                }
                if (engine) {
                    parts.push(engine);
                }
                if (stale) {
                    parts.push('stale');
                }
                item.description = parts.join(' \u00b7 ');

                item.tooltip = [
                    member.subtask ? `Task: ${member.subtask}` : '',
                    member.progress ? `Progress: ${member.progress}` : '',
                ].filter(Boolean).join('\n') || undefined;

                item.contextValue = 'wizard-member';
                item.collapsibleState = (node.children && node.children.length > 0)
                    ? vscode.TreeItemCollapsibleState.Collapsed
                    : vscode.TreeItemCollapsibleState.None;

                // Click → open terminal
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
                break;

            case 'dependency':
                item.collapsibleState = vscode.TreeItemCollapsibleState.None;
                item.iconPath = new vscode.ThemeIcon('link');
                break;

            case 'error':
                item.collapsibleState = vscode.TreeItemCollapsibleState.None;
                item.iconPath = new vscode.ThemeIcon('error');
                item.command = {
                    command: 'wizard-erasmus.refreshTeams',
                    title: 'Retry',
                };
                break;

            case 'empty':
                item.collapsibleState = vscode.TreeItemCollapsibleState.None;
                break;
        }

        return item;
    }

    getChildren(node?: TreeNode): TreeNode[] {
        return node ? node.children || [] : this.roots;
    }
}

// ── Quick team creation (single input) ──────────────────────────────

export async function promptCreateTeam(service: WizardService): Promise<string | null> {
    const task = await vscode.window.showInputBox({
        placeHolder: 'Refactor auth: split JWT, OAuth, and session handling into focused modules',
        prompt: 'Describe the task. Workers and subtasks are generated automatically.',
        ignoreFocusOut: true,
    });
    if (!task?.trim()) {
        return null;
    }

    // Auto-generate a short team name from the task
    const name = task.trim().substring(0, 30).replace(/[^a-zA-Z0-9 _-]/g, '').trim().replace(/\s+/g, '-').toLowerCase() || 'team';

    try {
        const created = await service.createTeam(name, task.trim());
        const workers = created.bootstrap?.workers?.length || 0;
        const subtasks = created.subtasks?.length || 0;
        const fenrus = created.fenrus?.attached ? ' + Fenrus' : '';
        await vscode.window.showInformationMessage(
            `Team "${name}" created: ${subtasks} subtasks, ${workers} workers launched${fenrus}.`
        );
        return created.team_id;
    } catch (error) {
        const message = error instanceof Error ? error.message : String(error);
        await vscode.window.showErrorMessage(`Failed to create team: ${message}`);
        return null;
    }
}
