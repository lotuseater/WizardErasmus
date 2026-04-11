import * as vscode from 'vscode';

import { TeamAppClient } from './team-app-client';
import { TeamAppActiveInstance, TeamAppAgentNode, TeamAppRecentRestoreEntry } from './team-app-types';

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
        public readonly sessionTitle: string,
        public readonly phase: string,
    ) {
        super(sessionTitle, vscode.TreeItemCollapsibleState.Expanded);
        this.description = phase;
        this.iconPath = new vscode.ThemeIcon('hubot');
        this.command = { command: 'wizard-erasmus.openMainView', title: 'Open Runtime Shell' };
        this.contextValue = 'wizard-session-root';
    }
}

class AgentSectionNode extends vscode.TreeItem {
    constructor(public readonly agents: TeamAppAgentNode[]) {
        super('Agents', vscode.TreeItemCollapsibleState.Expanded);
        this.description = `${agents.length}`;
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
        this.description = instance.phase || 'running';
        this.tooltip = `${instance.cmd_path}\npid ${instance.pid}`;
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
        this.description = restore.phase || 'saved';
        this.tooltip = restore.statePath;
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
                new SessionNode(state.sessionTitle, state.phase),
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
