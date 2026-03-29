import * as vscode from 'vscode';

import { renderAutomationPanel, AutomationPanelState } from './automation-panel-render';
import { isFenrusAgent, TeamData, TeamSnapshot } from './team-model';
import { TeamTreeProvider } from './team-tree-view';
import { WizardService } from './wizard-service';

interface PanelMessage {
    action?: string;
    teamId?: string;
    name?: string;
    task?: string;
}

export class AutomationPanelController implements vscode.Disposable {
    private panel: vscode.WebviewPanel | undefined;
    private lastMessage: string | undefined;

    constructor(
        private readonly service: WizardService,
        private readonly treeProvider: TeamTreeProvider,
    ) {}

    dispose(): void {
        this.panel?.dispose();
    }

    async open(): Promise<void> {
        if (this.panel) {
            this.panel.reveal(vscode.ViewColumn.One);
            await this.refresh(true);
            return;
        }

        this.panel = vscode.window.createWebviewPanel(
            'wizard-erasmus.automationPanel',
            'Wizard Automation Panel',
            vscode.ViewColumn.One,
            {
                enableScripts: true,
                retainContextWhenHidden: true,
            },
        );
        this.panel.onDidDispose(() => {
            this.panel = undefined;
        });
        this.panel.webview.onDidReceiveMessage((message) => {
            void this.handleMessage(message as PanelMessage);
        });
        await this.refresh(true);
    }

    async refresh(forceReload = false): Promise<void> {
        if (!this.panel) {
            return;
        }

        const snapshot = await this.treeProvider.getSnapshot(forceReload);
        this.panel.webview.html = renderAutomationPanel(this.buildState(snapshot));
    }

    private buildState(snapshot: TeamSnapshot): AutomationPanelState {
        const runtime = snapshot.runtime;
        const flattenTeams = (teams: TeamData[]): TeamData[] => {
            const result: TeamData[] = [];
            for (const team of teams) {
                result.push(team);
                result.push(...flattenTeams(team.sub_teams || []));
            }
            return result;
        };

        const teams = flattenTeams(snapshot.teams || []);
        const workerCount = teams.reduce((count, team) => count + (team.members?.filter((member) => !isFenrusAgent(member) && member.instance_id !== 'wizard-main').length || 0), 0);

        return {
            generatedAt: new Date(snapshot.generatedAt).toLocaleString(),
            teamCount: teams.length,
            workerCount,
            fenrusAvailable: Boolean(runtime?.fenrusAvailable),
            recoveryEnabled: Boolean(runtime?.recoveryEnabled),
            lastMessage: this.lastMessage,
            teams: teams.map((team) => ({
                id: team.id,
                name: team.name,
                task: team.task,
                status: team.status,
                memberCount: team.members?.length || 0,
                workerCount: team.members?.filter((member) => member.instance_id !== 'wizard-main' && !isFenrusAgent(member)).length || 0,
                fenrusAttached: team.members?.some((member) => isFenrusAgent(member, this.service.getRuntimeConfig().fenrus.projectName)) || false,
            })),
        };
    }

    private async handleMessage(message: PanelMessage): Promise<void> {
        const action = message.action || '';
        try {
            switch (action) {
                case 'seedDemoTeam': {
                    const seeded = await this.service.seedAutomationDemoTeam();
                    this.lastMessage = `Seeded demo team "${seeded.name}" with ${seeded.workerCount} workers.`;
                    break;
                }
                case 'refresh':
                    this.lastMessage = 'Snapshot refreshed.';
                    break;
                case 'runHealthCheck': {
                    const health = await this.service.runHealthCheck();
                    this.lastMessage = `Health OK. Teams: ${health.snapshot.stats.totalTeams}, Fenrus available: ${health.fenrus.available ? 'yes' : 'no'}.`;
                    break;
                }
                case 'exportSnapshot': {
                    const snapshot = await this.treeProvider.getSnapshot(true);
                    await this.service.exportSnapshotDocument(snapshot);
                    this.lastMessage = 'Exported the current team snapshot.';
                    break;
                }
                case 'createRealTeam': {
                    const name = (message.name || '').trim();
                    const task = (message.task || '').trim();
                    if (!name || !task) {
                        this.lastMessage = 'Team name and task are required.';
                        break;
                    }
                    const created = await this.service.createTeam(name, task);
                    this.lastMessage = `Created "${name}" with ${created.subtasks?.length || 0} subtasks.`;
                    break;
                }
                case 'bootstrapTeam': {
                    const team = await this.resolveTeam(message.teamId);
                    if (!team) {
                        this.lastMessage = 'Team not found for bootstrap.';
                        break;
                    }
                    const result = await this.service.bootstrapTeam(team);
                    this.lastMessage = result.already_bootstrapped
                        ? `Team "${team.name}" already has workers.`
                        : `Bootstrapped ${result.workers?.length || 0} workers for "${team.name}".`;
                    break;
                }
                case 'addFenrus': {
                    const team = await this.resolveTeam(message.teamId);
                    if (!team) {
                        this.lastMessage = 'Team not found for Fenrus attach.';
                        break;
                    }
                    const result = await this.service.addFenrusHelper(team);
                    this.lastMessage = result.message;
                    break;
                }
                case 'applyProtocol': {
                    const team = await this.resolveTeam(message.teamId);
                    if (!team) {
                        this.lastMessage = 'Team not found for protocol apply.';
                        break;
                    }
                    const count = await this.service.applyTeamworkProtocol(team);
                    this.lastMessage = `Applied ${count} protocol entries to "${team.name}".`;
                    break;
                }
                default:
                    this.lastMessage = `Unknown panel action: ${action}`;
                    break;
            }
        } catch (error) {
            const text = error instanceof Error ? error.message : String(error);
            this.lastMessage = `Action failed: ${text}`;
            await vscode.window.showErrorMessage(text);
        }

        await this.treeProvider.refresh();
        await this.refresh(false);
    }

    private async resolveTeam(teamId: string | undefined): Promise<TeamData | undefined> {
        if (!teamId) {
            return undefined;
        }
        const snapshot = await this.treeProvider.getSnapshot(true);
        const queue = [...(snapshot.teams || [])];
        while (queue.length > 0) {
            const current = queue.shift();
            if (!current) {
                continue;
            }
            if (current.id === teamId) {
                return current;
            }
            queue.push(...(current.sub_teams || []));
        }
        return undefined;
    }
}
