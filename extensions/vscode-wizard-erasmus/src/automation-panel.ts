import * as vscode from 'vscode';

import { renderAutomationPanel, AutomationPanelState } from './automation-panel-render';
import { resolveStyleUris, StyleUris } from './html-utils';
import { isFenrusAgent, TeamData, TeamSnapshot } from './team-model';
import { TeamTreeProvider } from './team-tree-view';
import { WizardService } from './wizard-service';

interface PanelMessage {
    action?: string;
    teamId?: string;
    name?: string;
    task?: string;
    visible?: boolean;
}

export const AUTOMATION_VIEW_ID = 'wizard-erasmus.automation';
export const WIZARD_CONTAINER_COMMAND = 'workbench.view.extension.wizard-erasmus';
export const AUTOMATION_VIEW_FOCUS_COMMAND = `${AUTOMATION_VIEW_ID}.focus`;

export class AutomationPanelController implements vscode.Disposable, vscode.WebviewViewProvider {
    private view: vscode.WebviewView | undefined;
    private viewDisposables: vscode.Disposable[] = [];
    private pendingReveal = false;
    private lastMessage = 'Ready. Use the docked automation view for fast OCR-safe actions.';

    constructor(
        private readonly service: WizardService,
        private readonly treeProvider: TeamTreeProvider,
        private readonly extensionUri?: vscode.Uri,
    ) {}

    dispose(): void {
        this.disposeViewBindings();
    }

    async resolveWebviewView(webviewView: vscode.WebviewView): Promise<void> {
        this.disposeViewBindings();
        this.view = webviewView;
        const localResourceRoots = this.extensionUri
            ? [vscode.Uri.joinPath(this.extensionUri, 'media')]
            : [];
        webviewView.webview.options = {
            enableScripts: true,
            localResourceRoots,
        };
        this.viewDisposables = [
            webviewView.onDidDispose(() => {
                if (this.view === webviewView) {
                    this.view = undefined;
                }
                this.disposeViewBindings();
            }),
            webviewView.onDidChangeVisibility(() => {
                if (webviewView.visible) {
                    void this.refresh(false);
                }
            }),
            webviewView.webview.onDidReceiveMessage((message) => {
                void this.handleMessage(message as PanelMessage);
            }),
        ];

        await this.refresh(false);
        if (this.pendingReveal) {
            this.pendingReveal = false;
            webviewView.show(false);
        }
    }

    async open(): Promise<void> {
        this.pendingReveal = true;
        await vscode.commands.executeCommand(WIZARD_CONTAINER_COMMAND);
        try {
            await vscode.commands.executeCommand(AUTOMATION_VIEW_FOCUS_COMMAND);
        } catch {
            // Older VS Code builds may not expose an auto-generated focus command for the view.
        }
        if (this.view) {
            this.pendingReveal = false;
            this.view.show(false);
            await this.refresh(false);
        }
    }

    async refresh(forceReload = false): Promise<void> {
        if (!this.view) {
            return;
        }

        try {
            const snapshot = await this.treeProvider.getSnapshot(forceReload);
            const styleUris = this.getStyleUris(this.view.webview);
            this.view.webview.html = renderAutomationPanel(this.buildState(snapshot), styleUris);
        } catch {
            // Snapshot unavailable — keep current HTML, update status message only
            this.lastMessage = 'Snapshot unavailable. Click Refresh to retry.';
        }
    }

    private getStyleUris(webview: vscode.Webview): StyleUris | undefined {
        if (!this.extensionUri) {
            return undefined;
        }
        return resolveStyleUris(webview, this.extensionUri, 'automation-panel.css');
    }

    async seedDemoTeam(): Promise<void> {
        const seeded = await this.service.seedAutomationDemoTeam();
        this.lastMessage = `Seeded demo team "${seeded.name}" with ${seeded.workerCount} workers.`;
        await this.treeProvider.refresh();
        await this.refresh(false);
    }

    async toggleHints(visible?: boolean): Promise<boolean> {
        const next = typeof visible === 'boolean'
            ? (await this.service.setAutomationHintsVisible(visible), visible)
            : await this.service.toggleAutomationHintsVisible();
        this.lastMessage = `Automation hints ${next ? 'enabled' : 'hidden'}.`;
        await this.refresh(false);
        return next;
    }

    private buildState(snapshot: TeamSnapshot): AutomationPanelState {
        const runtime = snapshot.runtime;
        const config = this.service.getRuntimeConfig();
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
            overlayEnabled: config.automation.overlayEnabled,
            hintsVisible: config.automation.hintsVisible,
            extensionVersion: this.service.getExtensionVersion(),
            lastMessage: this.lastMessage,
            teams: teams.map((team) => ({
                id: team.id,
                name: team.name,
                task: team.task,
                status: team.status,
                memberCount: team.members?.length || 0,
                workerCount: team.members?.filter((member) => member.instance_id !== 'wizard-main' && !isFenrusAgent(member)).length || 0,
                fenrusAttached: team.members?.some((member) => isFenrusAgent(member, config.fenrus.projectName)) || false,
            })),
        };
    }

    private async handleMessage(message: PanelMessage): Promise<void> {
        const action = message.action || '';
        try {
            switch (action) {
                case 'seedDemoTeam':
                    await this.seedDemoTeam();
                    return;
                case 'refresh':
                    await this.treeProvider.refresh();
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
                case 'toggleHints':
                    await this.toggleHints(message.visible);
                    return;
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

    private disposeViewBindings(): void {
        for (const disposable of this.viewDisposables) {
            try {
                disposable.dispose();
            } catch {
                // Ignore disposal errors for transient webview bindings.
            }
        }
        this.viewDisposables = [];
    }
}
