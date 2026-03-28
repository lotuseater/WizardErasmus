/**
 * Team Tree View — reads directly from SQLite, no bridge needed.
 * Click on agent → focus their VS Code window.
 */

import * as vscode from 'vscode';
import { loadTeamTrees, loadInstances, createTeam, TeamData, AgentInfo } from './db-reader';

type NodeKind = 'team' | 'member' | 'context-header' | 'context-item' | 'sub-teams-header' | 'instance';

interface TreeNode {
    kind: NodeKind;
    label: string;
    teamId?: string;
    team?: TeamData;
    member?: AgentInfo;
    contextItem?: { key: string; value: string; priority: string };
    instance?: AgentInfo;
    children?: TreeNode[];
}

export class TeamTreeProvider implements vscode.TreeDataProvider<TreeNode> {

    private _onDidChange = new vscode.EventEmitter<TreeNode | undefined>();
    readonly onDidChangeTreeData = this._onDidChange.event;

    private roots: TreeNode[] = [];
    private refreshTimer: NodeJS.Timeout | undefined;

    constructor() {
        this.reload();
        // Auto-refresh every 15 seconds
        this.refreshTimer = setInterval(() => this.reload(), 15000);
    }

    dispose() {
        if (this.refreshTimer) { clearInterval(this.refreshTimer); }
    }

    refresh(): void { this.reload(); }

    private async reload() {
        try {
            const trees = await loadTeamTrees();
            const instances = await loadInstances();

            this.roots = [];

            // Teams section
            for (const t of trees) {
                this.roots.push(this.buildTeamNode(t));
            }

            // Solo instances (not in any team)
            const teamInstanceIds = new Set<string>();
            const collectIds = (t: TeamData) => {
                for (const m of t.members || []) { teamInstanceIds.add(m.instance_id || ''); }
                for (const s of t.sub_teams || []) { collectIds(s); }
            };
            trees.forEach(collectIds);

            const soloInstances = instances.filter(i => !teamInstanceIds.has(i.id));
            if (soloInstances.length > 0) {
                for (const inst of soloInstances) {
                    this.roots.push({
                        kind: 'instance',
                        label: inst.project_name || inst.id,
                        instance: inst,
                    });
                }
            }

            this._onDidChange.fire(undefined);
        } catch {
            // DB not ready or Python not available
        }
    }

    private buildTeamNode(t: TeamData): TreeNode {
        const children: TreeNode[] = [];

        // Members
        for (const m of t.members || []) {
            children.push({
                kind: 'member',
                label: m.instance_id || '?',
                teamId: t.id,
                member: m,
            });
        }

        // Context (critical/high only)
        const ctx = (t.context || []).filter(c => c.priority === 'critical' || c.priority === 'high');
        if (ctx.length > 0) {
            children.push({
                kind: 'context-header',
                label: `Context (${t.context?.length || 0})`,
                teamId: t.id,
                children: (t.context || []).map(c => ({
                    kind: 'context-item' as NodeKind,
                    label: c.key,
                    contextItem: c,
                })),
            });
        }

        // Sub-teams (recursive)
        for (const sub of t.sub_teams || []) {
            children.push(this.buildTeamNode(sub));
        }

        return {
            kind: 'team',
            label: t.name,
            teamId: t.id,
            team: t,
            children,
        };
    }

    // ── TreeDataProvider ────────────────────────────────────────────

    getTreeItem(node: TreeNode): vscode.TreeItem {
        const item = new vscode.TreeItem(node.label);

        switch (node.kind) {
            case 'team': {
                const t = node.team!;
                item.collapsibleState = vscode.TreeItemCollapsibleState.Expanded;
                item.iconPath = new vscode.ThemeIcon(
                    t.status === 'active' ? 'pulse' :
                    t.status === 'completed' ? 'check' : 'gear');
                item.description = `${t.status} — ${(t.members || []).filter(m => m.role !== 'overseer').length} workers`;
                item.tooltip = t.task;
                break;
            }
            case 'member': {
                const m = node.member!;
                item.collapsibleState = vscode.TreeItemCollapsibleState.None;
                item.iconPath = new vscode.ThemeIcon(
                    m.role === 'overseer' ? 'telescope' :
                    m.status === 'stuck' ? 'warning' :
                    m.status === 'done' ? 'pass-filled' :
                    m.status === 'working' ? 'sync~spin' : 'circle-outline');
                const stale = m.last_checked && (Date.now() - m.last_checked > 300000);
                item.description = `${m.role} · ${m.status || 'assigned'}${stale ? ' !' : ''}`;
                item.tooltip = [
                    m.subtask ? `Task: ${m.subtask}` : '',
                    m.progress ? `Progress: ${m.progress}` : '',
                ].filter(Boolean).join('\n');
                // Click → focus window
                item.command = {
                    command: 'wizard-erasmus.focusAgent',
                    title: 'Focus Agent',
                    arguments: [m],
                };
                break;
            }
            case 'instance': {
                const inst = node.instance!;
                item.collapsibleState = vscode.TreeItemCollapsibleState.None;
                item.iconPath = new vscode.ThemeIcon(
                    inst.state === 'working' ? 'sync~spin' :
                    inst.state === 'idle' ? 'circle-filled' : 'circle-outline');
                item.description = inst.state || 'unknown';
                item.command = {
                    command: 'wizard-erasmus.focusAgent',
                    title: 'Focus Agent',
                    arguments: [inst],
                };
                break;
            }
            case 'context-header': {
                item.collapsibleState = vscode.TreeItemCollapsibleState.Collapsed;
                item.iconPath = new vscode.ThemeIcon('book');
                break;
            }
            case 'context-item': {
                const c = node.contextItem!;
                item.collapsibleState = vscode.TreeItemCollapsibleState.None;
                item.iconPath = new vscode.ThemeIcon(
                    c.priority === 'critical' ? 'error' :
                    c.priority === 'high' ? 'warning' : 'info');
                item.description = c.value.substring(0, 60);
                item.tooltip = `[${c.priority}] ${c.value}`;
                break;
            }
            case 'sub-teams-header': {
                item.collapsibleState = vscode.TreeItemCollapsibleState.Expanded;
                item.iconPath = new vscode.ThemeIcon('type-hierarchy');
                break;
            }
        }

        return item;
    }

    getChildren(node?: TreeNode): TreeNode[] {
        if (!node) { return this.roots; }
        return node.children || [];
    }
}

export async function promptCreateTeam(): Promise<string | null> {
    const name = await vscode.window.showInputBox({
        placeHolder: 'auth-refactor',
        prompt: 'Team name',
    });
    if (!name) { return null; }

    const task = await vscode.window.showInputBox({
        placeHolder: 'Refactor auth: split JWT, OAuth, session handling',
        prompt: 'Task description (subtasks auto-generated)',
    });
    if (!task) { return null; }

    try {
        const result = await createTeam(name, task);
        const info = JSON.parse(result);
        vscode.window.showInformationMessage(
            `Team "${name}" created (${info.complexity} complexity, ${info.subtasks?.length || 0} subtasks)`
        );
        return info.team_id;
    } catch (e: any) {
        vscode.window.showErrorMessage(`Failed: ${e.message}`);
        return null;
    }
}

export async function focusAgent(agent: AgentInfo) {
    const hwnd = agent.vscode_hwnd;
    if (hwnd && hwnd > 0) {
        // Focus the window via DAB
        try {
            const { exec } = require('child_process');
            exec(`python -c "
import sys; sys.path.insert(0, 'C:/Users/Oleh/Documents/GitHub/Wizard_Erasmus/src/mcp')
from wizard_mcp_server import tool_dab_focus
tool_dab_focus({'hwnd': ${hwnd}})
"`, { timeout: 5000 });
        } catch {}
    } else {
        // No hwnd — show info
        const id = agent.instance_id || agent.id || '?';
        vscode.window.showInformationMessage(
            `Agent ${id}: ${agent.subtask || agent.project_name || 'no info'}`
        );
    }
}
