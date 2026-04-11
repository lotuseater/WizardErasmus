import * as vscode from 'vscode';

import { TeamAppActiveInstance, TeamAppAgentNode, TeamAppRecentRestoreEntry, TeamAppShellState } from './team-app-types';
import { WizardShellClient } from './wizard-shell-client';

export type AgentTreeFilter = 'all' | 'active' | 'attention';

function flattenAgents(agents: TeamAppAgentNode[]): TeamAppAgentNode[] {
    const flattened: TeamAppAgentNode[] = [];
    const visit = (items: TeamAppAgentNode[]) => {
        for (const item of items) {
            flattened.push(item);
            visit(item.children);
        }
    };
    visit(agents);
    return flattened;
}

function normalizeStatus(status: string): string {
    return status.trim().toLowerCase();
}

function isCompletedStatus(status: string): boolean {
    return new Set(['done', 'completed', 'complete', 'finished']).has(normalizeStatus(status));
}

function isBlockedStatus(status: string): boolean {
    return new Set(['paused', 'error', 'blocked', 'stuck', 'failed']).has(normalizeStatus(status));
}

function isActiveStatus(status: string): boolean {
    return new Set(['working', 'running', 'reviewing', 'supervising', 'synthesizing', 'planning']).has(normalizeStatus(status));
}

function filterLabel(filter: AgentTreeFilter): string {
    if (filter === 'active') {
        return 'Active Agents';
    }
    if (filter === 'attention') {
        return 'Needs Attention';
    }
    return 'Agents';
}

function matchesAgentFilter(agent: TeamAppAgentNode, filter: AgentTreeFilter): boolean {
    if (filter === 'attention') {
        return agent.needsAttention || isBlockedStatus(agent.status);
    }
    if (filter === 'active') {
        return (
            isActiveStatus(agent.status)
            || agent.waitingForServer
            || agent.approvalState === 'starting locally'
            || normalizeStatus(agent.protocolState).includes('waiting')
            || normalizeStatus(agent.protocolState).includes('progress')
        );
    }
    return true;
}

function filterAgentTree(agents: TeamAppAgentNode[], filter: AgentTreeFilter): TeamAppAgentNode[] {
    if (filter === 'all') {
        return agents;
    }
    const filtered: TeamAppAgentNode[] = [];
    for (const agent of agents) {
        const childMatches = filterAgentTree(agent.children, filter);
        if (matchesAgentFilter(agent, filter) || childMatches.length > 0) {
            filtered.push({
                ...agent,
                children: childMatches,
            });
        }
    }
    return filtered;
}

function progressCounts(agents: TeamAppAgentNode[]) {
    const flattened = flattenAgents(agents);
    return {
        total: flattened.length,
        active: flattened.filter((agent) => isActiveStatus(agent.status)).length,
        blocked: flattened.filter((agent) => agent.needsAttention || isBlockedStatus(agent.status)).length,
        completed: flattened.filter((agent) => isCompletedStatus(agent.status)).length,
        waiting: flattened.filter((agent) => agent.waitingForServer).length,
    };
}

function summarizeSession(state: TeamAppShellState): string {
    const parts = [state.phase || 'idle'];
    const counts = progressCounts(state.agents);
    if (state.runtimeMode && state.runtimeMode !== 'unresolved') {
        parts.push(state.runtimeMode);
    }
    if (counts.active > 0) {
        parts.push(`${counts.active} active`);
    }
    if (counts.blocked > 0) {
        parts.push(`${counts.blocked} blocked`);
    }
    if (counts.completed > 0) {
        parts.push(`${counts.completed} done`);
    }
    if (counts.waiting > 0) {
        parts.push(`${counts.waiting} waiting`);
    }
    if (state.pendingResumeCount > 0) {
        parts.push(`${state.pendingResumeCount} pending`);
    }
    if (state.openIncidentCount > 0) {
        parts.push(`${state.openIncidentCount} incidents`);
    }
    return parts.join(' · ');
}

function agentDescription(agent: TeamAppAgentNode): string {
    const parts = [agent.status || 'idle'];
    if (agent.needsAttention) {
        parts.push('needs action');
    } else if (agent.waitingForServer) {
        const seconds = agent.serverWaitMs > 0 ? Math.round(agent.serverWaitMs / 100) / 10 : 0;
        parts.push(seconds > 0 ? `waiting ${seconds}s` : 'waiting');
    } else if (agent.approvalState) {
        parts.push(agent.approvalState);
    } else if (agent.protocolState && agent.protocolState !== agent.status) {
        parts.push(agent.protocolState);
    }
    return parts.filter(Boolean).join(' · ');
}

function agentTooltip(agent: TeamAppAgentNode): string {
    const lines = [
        agent.assignment ? `Assignment: ${agent.assignment}` : '',
        agent.statusReason ? `Status reason: ${agent.statusReason}` : '',
        agent.latestReview ? `${agent.latestReviewSource || 'Latest review'}: ${agent.latestReview}` : '',
        [agent.provider, agent.backend].filter(Boolean).join(' · '),
        agent.approvalState ? `Approval: ${agent.approvalState}` : '',
        agent.protocolState ? `Protocol: ${agent.protocolState}` : '',
        agent.waitingForServer && agent.serverWaitMs > 0
            ? `Provider wait: ${Math.round(agent.serverWaitMs / 100) / 10}s`
            : '',
    ].filter(Boolean);
    return lines.join('\n');
}

function sessionTooltip(state: TeamAppShellState): string {
    const counts = progressCounts(state.agents);
    return [
        `Runtime status: ${state.runtimeStatus || 'unknown'}`,
        `Mode: ${state.runtimeMode || 'unresolved'}`,
        `Runtime: ${state.runtimePath || 'unresolved'}`,
        `Selected agent: ${state.selectedAgentId || 'none'}`,
        `Terminal lane: ${state.selectedTerminalAgentId || 'none'}`,
        `Agents: ${counts.total}`,
        `Active agents: ${counts.active}`,
        `Blocked agents: ${counts.blocked}`,
        `Completed agents: ${counts.completed}`,
        `Waiting agents: ${counts.waiting}`,
        `Active instances: ${state.activeInstanceCount}`,
        `Pending resumes: ${state.pendingResumeCount}`,
        `Open incidents: ${state.openIncidentCount}`,
    ].join('\n');
}

function countAttention(agents: TeamAppAgentNode[]): number {
    let total = 0;
    const visit = (items: TeamAppAgentNode[]) => {
        for (const item of items) {
            if (item.needsAttention) {
                total += 1;
            }
            visit(item.children);
        }
    };
    visit(agents);
    return total;
}

function restoreDescription(entry: TeamAppRecentRestoreEntry): string {
    const parts = [];
    if (entry.phase) {
        parts.push(entry.phase);
    }
    if (entry.savedAt > 0) {
        parts.push(new Date(entry.savedAt).toLocaleString());
    }
    return parts.join(' · ');
}

type TreeNode =
    | SessionNode
    | ActiveInstanceSectionNode
    | ActiveInstanceNode
    | AgentSectionNode
    | AgentNode
    | RestoreSectionNode
    | RestoreNode;

interface TreeNodeSnapshot {
    label: string;
    description: string;
    contextValue: string;
    tooltip: string;
    command: string;
    commandTitle: string;
    commandArguments: string[];
    depth: number;
    childCount: number;
}

class SessionNode extends vscode.TreeItem {
    constructor(
        public readonly state: TeamAppShellState,
    ) {
        super(state.sessionTitle, vscode.TreeItemCollapsibleState.Expanded);
        this.description = summarizeSession(state);
        this.tooltip = sessionTooltip(state);
        this.iconPath = new vscode.ThemeIcon('hubot');
        this.command = { command: 'wizard-erasmus.openMainView', title: 'Open In-Editor Runtime Shell' };
        this.contextValue = 'wizard-session-root';
    }
}

class AgentSectionNode extends vscode.TreeItem {
    constructor(public readonly agents: TeamAppAgentNode[], public readonly filter: AgentTreeFilter) {
        super(filterLabel(filter), vscode.TreeItemCollapsibleState.Expanded);
        const attention = countAttention(agents);
        const counts = progressCounts(agents);
        const parts = [`${counts.total}`];
        if (attention > 0) {
            parts.push(`${attention} attention`);
        }
        if (counts.blocked > 0) {
            parts.push(`${counts.blocked} blocked`);
        }
        if (counts.active > 0) {
            parts.push(`${counts.active} active`);
        }
        if (counts.completed > 0) {
            parts.push(`${counts.completed} done`);
        }
        if (counts.waiting > 0) {
            parts.push(`${counts.waiting} waiting`);
        }
        if (filter !== 'all') {
            parts.push(filter === 'active' ? 'active only' : 'attention only');
        }
        this.description = parts.join(' · ');
        this.iconPath = new vscode.ThemeIcon('organization');
        this.contextValue = 'wizard-agent-section';
    }
}

class ActiveInstanceSectionNode extends vscode.TreeItem {
    constructor(public readonly instances: TeamAppActiveInstance[]) {
        super('Active Instances', vscode.TreeItemCollapsibleState.Collapsed);
        this.description = `${instances.length}`;
        this.iconPath = new vscode.ThemeIcon('broadcast');
        this.contextValue = 'wizard-active-instance-section';
    }
}

class ActiveInstanceNode extends vscode.TreeItem {
    constructor(public readonly instance: TeamAppActiveInstance) {
        super(instance.session_id || instance.instance_id || 'active-instance', vscode.TreeItemCollapsibleState.None);
        this.description = [instance.runtime_mode, instance.phase || 'running'].filter(Boolean).join(' · ');
        this.tooltip = [
            instance.cmd_path,
            `pid ${instance.pid}`,
            instance.restore_state_path ? `restore ${instance.restore_state_path}` : '',
            instance.artifact_dir ? `artifacts ${instance.artifact_dir}` : '',
        ].filter(Boolean).join('\n');
        this.iconPath = new vscode.ThemeIcon('vm-running');
        this.command = {
            command: 'wizard-erasmus.attachActiveInstance',
            title: 'Attach Active Instance',
            arguments: [instance.instance_id || instance.session_id],
        };
        this.contextValue = 'wizard-active-instance';
    }
}

class AgentNode extends vscode.TreeItem {
    constructor(public readonly agent: TeamAppAgentNode) {
        super(agent.title, agent.children.length > 0
            ? vscode.TreeItemCollapsibleState.Collapsed
            : vscode.TreeItemCollapsibleState.None);
        this.description = agentDescription(agent);
        this.tooltip = agentTooltip(agent);
        this.iconPath = new vscode.ThemeIcon(
            agent.needsAttention
                ? 'warning'
                : (agent.waitingForServer
                    ? 'sync~spin'
                    : (isCompletedStatus(agent.status)
                        ? 'pass'
                        : (isActiveStatus(agent.status) ? 'play' : 'terminal'))),
        );
        this.command = {
            command: 'wizard-erasmus.focusAgent',
            title: 'Focus Agent',
            arguments: [agent.id],
        };
        this.contextValue = 'wizard-agent';
    }
}

class RestoreSectionNode extends vscode.TreeItem {
    constructor(public readonly restores: TeamAppRecentRestoreEntry[]) {
        super('Recent Restores', vscode.TreeItemCollapsibleState.Collapsed);
        this.description = `${restores.length}`;
        this.iconPath = new vscode.ThemeIcon('history');
        this.contextValue = 'wizard-restore-section';
    }
}

class RestoreNode extends vscode.TreeItem {
    constructor(public readonly restore: TeamAppRecentRestoreEntry) {
        super(restore.sessionTitle || 'Restored Session', vscode.TreeItemCollapsibleState.None);
        this.description = restoreDescription(restore) || 'saved';
        this.tooltip = [
            restore.taskExcerpt,
            restore.statePath,
        ].filter(Boolean).join('\n');
        this.iconPath = new vscode.ThemeIcon('cloud-download');
        this.command = {
            command: 'wizard-erasmus.restoreSessionFromEntry',
            title: 'Restore Session',
            arguments: [restore.statePath],
        };
        this.contextValue = 'wizard-restore';
    }
}

export class TeamAppSessionTreeProvider implements vscode.TreeDataProvider<TreeNode>, vscode.Disposable {
    private readonly didChangeTreeData = new vscode.EventEmitter<TreeNode | undefined | void>();
    private readonly subscription: vscode.Disposable;
    private agentFilter: AgentTreeFilter;

    constructor(private readonly client: WizardShellClient, initialFilter: AgentTreeFilter = 'all') {
        this.agentFilter = initialFilter;
        this.subscription = client.onDidChangeState(() => this.refresh());
    }

    readonly onDidChangeTreeData = this.didChangeTreeData.event;

    dispose(): void {
        this.subscription.dispose();
        this.didChangeTreeData.dispose();
    }

    refresh(): void {
        this.didChangeTreeData.fire();
    }

    getAgentFilter(): AgentTreeFilter {
        return this.agentFilter;
    }

    setAgentFilter(filter: AgentTreeFilter): void {
        if (this.agentFilter === filter) {
            return;
        }
        this.agentFilter = filter;
        this.refresh();
    }

    getTreeItem(element: TreeNode): vscode.TreeItem {
        return element;
    }

    inspectSnapshot(): Record<string, unknown> {
        const rootItems = (this.getChildren() as TreeNode[]) || [];
        const snapshots = (items: TreeNode[], depth = 0, recurse = false): TreeNodeSnapshot[] => items.flatMap((item) => {
            const children = (this.getChildren(item) as TreeNode[]) || [];
            const current = {
                label: String(item.label || ''),
                description: String(item.description || ''),
                contextValue: String(item.contextValue || ''),
                tooltip: typeof item.tooltip === 'string'
                    ? item.tooltip
                        : item.tooltip && 'value' in item.tooltip
                            ? String((item.tooltip as { value?: unknown }).value || '')
                            : '',
                command: item.command?.command || '',
                commandTitle: item.command?.title || '',
                commandArguments: Array.isArray(item.command?.arguments)
                    ? item.command!.arguments.map((value) => String(value))
                    : [],
                depth,
                childCount: children.length,
            };
            return recurse ? [current, ...snapshots(children, depth + 1, true)] : [current];
        });
        const rootSnapshots = snapshots(rootItems);
        const sessionNode = rootItems.find((item): item is SessionNode => item instanceof SessionNode);
        const activeSection = rootItems.find((item): item is ActiveInstanceSectionNode => item instanceof ActiveInstanceSectionNode);
        const agentSection = rootItems.find((item): item is AgentSectionNode => item instanceof AgentSectionNode);
        const restoreSection = rootItems.find((item): item is RestoreSectionNode => item instanceof RestoreSectionNode);
        return {
            agentFilter: this.agentFilter,
            rootItems: rootSnapshots,
            session: sessionNode ? snapshots([sessionNode])[0] : null,
            activeInstances: activeSection ? snapshots((this.getChildren(activeSection) as TreeNode[]) || [], 0, true) : [],
            agents: agentSection ? snapshots((this.getChildren(agentSection) as TreeNode[]) || [], 0, true) : [],
            restores: restoreSection ? snapshots((this.getChildren(restoreSection) as TreeNode[]) || [], 0, true) : [],
        };
    }

    getChildren(element?: TreeNode): vscode.ProviderResult<TreeNode[]> {
        const state = this.client.getState();
        const filteredAgents = filterAgentTree(state.agents, this.agentFilter);
        if (!element) {
            const items: TreeNode[] = [
                new SessionNode(state),
            ];
            if (state.activeInstances.length > 0) {
                items.push(new ActiveInstanceSectionNode(state.activeInstances));
            }
            if (state.agents.length > 0) {
                items.push(new AgentSectionNode(filteredAgents, this.agentFilter));
            }
            if (state.recentRestoreSessions.length > 0) {
                items.push(new RestoreSectionNode(state.recentRestoreSessions.slice(0, 8)));
            }
            return items;
        }
        if (element instanceof SessionNode) {
            return [];
        }
        if (element instanceof ActiveInstanceSectionNode) {
            return element.instances.map((instance) => new ActiveInstanceNode(instance));
        }
        if (element instanceof AgentSectionNode) {
            return element.agents.map((agent) => new AgentNode(agent));
        }
        if (element instanceof AgentNode) {
            return element.agent.children.map((agent) => new AgentNode(agent));
        }
        if (element instanceof RestoreSectionNode) {
            return element.restores.map((entry) => new RestoreNode(entry));
        }
        return [];
    }
}
