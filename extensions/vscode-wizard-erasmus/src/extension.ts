/**
 * Wizard Erasmus — VS Code Extension
 *
 * Pure DB-reader: shows team hierarchy from SQLite.
 * Click agent → focus their window. No bridge needed.
 */

import * as vscode from 'vscode';
import { TeamTreeProvider, promptCreateTeam, focusAgent } from './team-tree-view';

let treeProvider: TeamTreeProvider;

export function activate(context: vscode.ExtensionContext) {
    treeProvider = new TeamTreeProvider();

    context.subscriptions.push(
        vscode.window.createTreeView('wizard-erasmus.teams', {
            treeDataProvider: treeProvider,
            showCollapseAll: true,
        }),

        vscode.commands.registerCommand('wizard-erasmus.createTeam', async () => {
            const teamId = await promptCreateTeam();
            if (teamId) { treeProvider.refresh(); }
        }),

        vscode.commands.registerCommand('wizard-erasmus.refreshTeams', () => {
            treeProvider.refresh();
        }),

        vscode.commands.registerCommand('wizard-erasmus.focusAgent', (agent: any) => {
            focusAgent(agent);
        }),
    );
}

export function deactivate() {
    treeProvider?.dispose();
}
