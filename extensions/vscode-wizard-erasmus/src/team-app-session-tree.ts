import * as vscode from 'vscode';

import { TeamAppClient } from './team-app-client';
import { TeamAppActiveInstance, TeamAppAgentNode, TeamAppRecentRestoreEntry, TeamAppShellState } from './team-app-types';

function summarizeSession(state: TeamAppShellState): string {
    const parts = [state.phase || 'idle'];
    if (state.runtimeMode && state.runtimeMode !== 'unresolved') {
        parts.push(state.runtimeMode);
    }
    if (state.pendingResumeCount > 0) {
        parts.push(`${state.pendingResumeCount} pending`);
    }
    if (state.openIncidentCount > 0) {
        parts.push(`${state.openIncidentCount} incidents`);
    }
    return parts.join(' · ');
}

function sessionTooltip(state: TeamAppShellState): string {
    return [
        `Runtime status: ${state.runtimeStatus || 'unknown'}`,
        `Mode: ${state.runtimeMode || 'unresolved'}`,
        `Runtime: ${state.runtimePath || 'unresolved'}`,
        `Selected agent: ${state.selectedAgentId || 'none'}`,
        `Terminal lane: ${state.selectedTerminalAgentId || 'none'}`,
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
    constructor(public readonly agents: TeamAppAgentNode[]) {
        super('Agents', vscode.TreeItemCollapsibleState.Expanded);
        const attention = countAttention(agents);
        this.description = attention > 0 ? `${agents.length} · ${attention} attention` : `${agents.length}`;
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
        this.description = agent.needsAttention ? `${agent.status} · needs attention` : agent.status;
        this.tooltip = [agent.statusReason, agent.provider, agent.backend].filter(Boolean).join(' · ');
        this.iconPath = new vscode.ThemeIcon(
            agent.needsAttention
                ? 'warning'
                : (agent.waitingForServer ? 'sync~spin' : 'terminal'),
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

    constructor(private readonly client: TeamAppClient) {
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

    getTreeItem(element: TreeNode): vscode.TreeItem {
        return element;
    }

    getChildren(element?: TreeNode): vscode.ProviderResult<TreeNode[]> {
        const state = this.client.getState();
        if (!element) {
            const items: TreeNode[] = [
                new SessionNode(state),
            ];
            if (state.activeInstances.length > 0) {
                items.push(new ActiveInstanceSectionNode(state.activeInstances));
            }
            if (state.agents.length > 0) {
                items.push(new AgentSectionNode(state.agents));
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
