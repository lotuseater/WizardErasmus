import * as vscode from 'vscode';

import { buildClaudeInsightsMarkdown } from './claude-conversation-insights';
import { AgentInfo, TeamData } from './team-model';
import { promptCreateTeam, TeamTreeProvider, TreeNode } from './team-tree-view';
import { RecoveryActionResult, WizardService } from './wizard-service';

let treeProvider: TeamTreeProvider | undefined;

export function activate(context: vscode.ExtensionContext) {
    const service = new WizardService(context);
    treeProvider = new TeamTreeProvider(service);

    context.subscriptions.push(
        treeProvider,
        vscode.window.createTreeView('wizard-erasmus.teams', {
            treeDataProvider: treeProvider,
            showCollapseAll: true,
        }),
        vscode.workspace.onDidChangeConfiguration((event) => {
            if (event.affectsConfiguration('wizard-erasmus') || event.affectsConfiguration('python.defaultInterpreterPath')) {
                service.clearRuntimeCaches();
                treeProvider?.resetRefreshLoop();
            }
        }),

        // ── Core commands ───────────────────────────────────────
        vscode.commands.registerCommand('wizard-erasmus.createTeam', async () => {
            const teamId = await promptCreateTeam(service);
            if (teamId) {
                await treeProvider?.refresh();
            }
            return teamId;
        }),
        vscode.commands.registerCommand('wizard-erasmus.refreshTeams', async () => {
            await treeProvider?.refresh();
            return treeProvider?.getSnapshot();
        }),
        vscode.commands.registerCommand('wizard-erasmus.focusAgent', async (agent: AgentInfo) => {
            try {
                await service.focusAgent(agent);
            } catch (error) {
                const message = error instanceof Error ? error.message : String(error);
                await vscode.window.showErrorMessage(`Failed to focus agent: ${message}`);
            }
        }),
        vscode.commands.registerCommand('wizard-erasmus.runHealthCheck', async () => {
            try {
                const health = await service.runHealthCheck();
                const document = await vscode.workspace.openTextDocument({
                    language: 'json',
                    content: JSON.stringify(health, null, 2),
                });
                await vscode.window.showTextDocument(document, { preview: false });
                return health;
            } catch (error) {
                const message = error instanceof Error ? error.message : String(error);
                await vscode.window.showErrorMessage(`Health check failed: ${message}`);
                return undefined;
            }
        }),
        vscode.commands.registerCommand('wizard-erasmus.exportTeamSnapshot', async () => {
            try {
                const snapshot = await treeProvider?.getSnapshot(true);
                if (!snapshot) { return undefined; }
                return await service.exportSnapshotDocument(snapshot);
            } catch (error) {
                const message = error instanceof Error ? error.message : String(error);
                await vscode.window.showErrorMessage(`Failed to export snapshot: ${message}`);
                return undefined;
            }
        }),
        vscode.commands.registerCommand('wizard-erasmus.exportClaudeConversationInsights', async () => {
            try {
                const insights = await service.loadClaudeConversationInsights(true);
                const document = await vscode.workspace.openTextDocument({
                    language: 'markdown',
                    content: buildClaudeInsightsMarkdown(insights),
                });
                await vscode.window.showTextDocument(document, { preview: false });
                return insights;
            } catch (error) {
                const message = error instanceof Error ? error.message : String(error);
                await vscode.window.showErrorMessage(`Failed: ${message}`);
                return undefined;
            }
        }),

        // ── Team commands ───────────────────────────────────────
        vscode.commands.registerCommand('wizard-erasmus.applyTeamworkProtocol', async (node?: TreeNode) => {
            try {
                const team = node?.team || await pickTeam(treeProvider);
                if (!team) { return; }
                const updated = await service.applyTeamworkProtocol(team);
                await vscode.window.showInformationMessage(`Applied ${updated} protocol rules.`);
                await treeProvider?.refresh();
            } catch (error) {
                await vscode.window.showErrorMessage(`Failed: ${error instanceof Error ? error.message : String(error)}`);
            }
        }),
        vscode.commands.registerCommand('wizard-erasmus.addFenrusHelper', async (node?: TreeNode) => {
            try {
                const team = node?.team || await pickTeam(treeProvider);
                if (!team) { return; }
                const result = await service.addFenrusHelper(team);
                await (result.attached
                    ? vscode.window.showInformationMessage(result.message)
                    : vscode.window.showWarningMessage(result.message));
                await treeProvider?.refresh();
            } catch (error) {
                await vscode.window.showErrorMessage(`Failed: ${error instanceof Error ? error.message : String(error)}`);
            }
        }),
        vscode.commands.registerCommand('wizard-erasmus.bootstrapTeam', async (node?: TreeNode) => {
            try {
                const team = node?.team || await pickTeam(treeProvider);
                if (!team) { return; }
                const result = await service.bootstrapTeam(team);
                await vscode.window.showInformationMessage(
                    result.already_bootstrapped
                        ? `Team already has workers.`
                        : `${result.workers?.length || 0} workers launched.`
                );
                await treeProvider?.refresh();
            } catch (error) {
                await vscode.window.showErrorMessage(`Failed: ${error instanceof Error ? error.message : String(error)}`);
            }
        }),

        // ── Worker commands ─────────────────────────────────────
        vscode.commands.registerCommand('wizard-erasmus.readWorkerOutput', async (node?: TreeNode) => {
            try {
                const target = await pickWorkerTarget(treeProvider, node);
                if (!target) { return; }
                const result = await service.readWorkerOutput(target.team, target.member);
                await openRecoveryOutput(target.member, result);
                await treeProvider?.refresh();
            } catch (error) {
                await vscode.window.showErrorMessage(`Failed to read worker output: ${error instanceof Error ? error.message : String(error)}`);
            }
        }),
        vscode.commands.registerCommand('wizard-erasmus.sendReminder', async (node?: TreeNode) => {
            try {
                if (node?.member) {
                    const target = await pickWorkerTarget(treeProvider, node);
                    if (!target) { return; }
                    const msg = await vscode.window.showInputBox({ prompt: 'Reminder message (blank = auto)', ignoreFocusOut: true });
                    if (msg === undefined) { return; }
                    await service.sendWorkerReminder(target.team, target.member, msg.trim() || undefined);
                    await vscode.window.showInformationMessage('Reminder sent.');
                    await treeProvider?.refresh();
                    return;
                }
                const team = node?.team || await pickTeam(treeProvider);
                if (!team) { return; }
                const msg = await vscode.window.showInputBox({ prompt: 'Message for all workers', ignoreFocusOut: true });
                if (!msg?.trim()) { return; }
                await service.sendTeamReminder(team, msg.trim());
                await vscode.window.showInformationMessage('Reminder sent to team.');
                await treeProvider?.refresh();
            } catch (error) {
                await vscode.window.showErrorMessage(`Failed: ${error instanceof Error ? error.message : String(error)}`);
            }
        }),
        vscode.commands.registerCommand('wizard-erasmus.restartWorker', async (node?: TreeNode) => {
            const target = await pickWorkerTarget(treeProvider, node);
            if (!target) { return; }
            const ok = await vscode.window.showWarningMessage(`Restart ${formatName(target.member)}?`, { modal: true }, 'Restart');
            if (ok !== 'Restart') { return; }
            try {
                await service.restartWorker(target.team, target.member);
                await vscode.window.showInformationMessage('Restarted.');
                await treeProvider?.refresh();
            } catch (error) {
                await vscode.window.showErrorMessage(`Failed: ${error instanceof Error ? error.message : String(error)}`);
            }
        }),
        vscode.commands.registerCommand('wizard-erasmus.replaceWorker', async (node?: TreeNode) => {
            const target = await pickWorkerTarget(treeProvider, node);
            if (!target) { return; }
            const ok = await vscode.window.showWarningMessage(`Replace ${formatName(target.member)}?`, { modal: true }, 'Replace');
            if (ok !== 'Replace') { return; }
            try {
                await service.replaceWorker(target.team, target.member, { stopOldInstance: false });
                await vscode.window.showInformationMessage('Replaced.');
                await treeProvider?.refresh();
            } catch (error) {
                await vscode.window.showErrorMessage(`Failed: ${error instanceof Error ? error.message : String(error)}`);
            }
        }),
        vscode.commands.registerCommand('wizard-erasmus.reassignSubtask', async (node?: TreeNode) => {
            const target = await pickWorkerTarget(treeProvider, node);
            if (!target) { return; }
            const subtask = await vscode.window.showInputBox({ prompt: 'New subtask', value: target.member.subtask || '', ignoreFocusOut: true });
            if (!subtask?.trim()) { return; }
            try {
                await service.reassignWorker(target.team, target.member, subtask.trim());
                await vscode.window.showInformationMessage('Reassigned.');
                await treeProvider?.refresh();
            } catch (error) {
                await vscode.window.showErrorMessage(`Failed: ${error instanceof Error ? error.message : String(error)}`);
            }
        }),
        vscode.commands.registerCommand('wizard-erasmus.pauseRecovery', async (node?: TreeNode) => {
            const target = await pickWorkerTarget(treeProvider, node);
            if (!target) { return; }
            try {
                await service.pauseWorkerRecovery(target.team, target.member);
                await vscode.window.showInformationMessage('Recovery paused.');
                await treeProvider?.refresh();
            } catch (error) {
                await vscode.window.showErrorMessage(`Failed: ${error instanceof Error ? error.message : String(error)}`);
            }
        }),
        vscode.commands.registerCommand('wizard-erasmus.escalateToFenrus', async (node?: TreeNode) => {
            const target = await pickWorkerTarget(treeProvider, node);
            if (!target) { return; }
            try {
                await service.escalateWorker(target.team, target.member);
                await vscode.window.showInformationMessage('Escalated.');
                await treeProvider?.refresh();
            } catch (error) {
                await vscode.window.showErrorMessage(`Failed: ${error instanceof Error ? error.message : String(error)}`);
            }
        }),
        vscode.commands.registerCommand('wizard-erasmus.updateBeliefCard', async (node?: TreeNode) => {
            const target = await pickWorkerTarget(treeProvider, node);
            if (!target) { return; }
            const summary = await vscode.window.showInputBox({ prompt: 'Belief summary', ignoreFocusOut: true });
            if (!summary?.trim()) { return; }
            try {
                await service.updateBeliefCard(target.team, target.member, { beliefSummary: summary.trim() });
                await vscode.window.showInformationMessage('Belief updated.');
                await treeProvider?.refresh();
            } catch (error) {
                await vscode.window.showErrorMessage(`Failed: ${error instanceof Error ? error.message : String(error)}`);
            }
        }),
        vscode.commands.registerCommand('wizard-erasmus.setDependency', async () => { /* no-op for now */ }),

        // ── Stubs for removed commands (backward compat) ────────
        vscode.commands.registerCommand('wizard-erasmus.openAutomationPanel', () => {}),
        vscode.commands.registerCommand('wizard-erasmus.seedDemoTeam', () => {}),
        vscode.commands.registerCommand('wizard-erasmus.toggleAutomationHints', () => {}),
    );
}

export function deactivate() {
    treeProvider?.dispose();
    treeProvider = undefined;
}

// ── Helpers ─────────────────────────────────────────────────────────

function formatName(member: AgentInfo): string {
    return member.project_name || member.instance_id || member.id || 'worker';
}

function collectWorkerTargets(team: TeamData): Array<{ team: TeamData; member: AgentInfo }> {
    const workers: Array<{ team: TeamData; member: AgentInfo }> = [];
    const visit = (current: TeamData) => {
        for (const member of current.members || []) {
            workers.push({ team: current, member });
        }
        for (const subTeam of current.sub_teams || []) {
            visit(subTeam);
        }
    };
    visit(team);
    return workers;
}

async function pickWorkerTarget(provider?: TeamTreeProvider, node?: TreeNode): Promise<{ team: TeamData; member: AgentInfo } | undefined> {
    if (node?.team && node.member) {
        return { team: node.team, member: node.member };
    }
    const team = node?.team || await pickTeam(provider);
    if (!team) { return undefined; }
    const workers = collectWorkerTargets(team);
    if (workers.length === 0) {
        await vscode.window.showInformationMessage('No workers in this team.');
        return undefined;
    }
    if (workers.length === 1) { return workers[0]; }
    const selected = await vscode.window.showQuickPick(
        workers.map((t) => ({
            label: formatName(t.member),
            description: `${t.member.role || 'worker'} · ${t.member.status || 'assigned'}`,
            target: t,
        })),
        { placeHolder: 'Choose a worker' },
    );
    return selected?.target;
}

async function pickTeam(provider?: TeamTreeProvider): Promise<TeamData | undefined> {
    const teams = provider?.getTeams() || [];
    if (teams.length === 0) {
        await vscode.window.showInformationMessage('No active teams.');
        return undefined;
    }
    if (teams.length === 1) { return teams[0]; }
    const selected = await vscode.window.showQuickPick(
        teams.map((t) => ({ label: t.name, description: t.status, detail: t.task, team: t })),
        { placeHolder: 'Choose a team' },
    );
    return selected?.team;
}

async function openRecoveryOutput(member: AgentInfo, result: RecoveryActionResult): Promise<void> {
    const text = result.result?.raw_text?.trim();
    if (!text) {
        await vscode.window.showInformationMessage(`No output available for ${formatName(member)}.`);
        return;
    }
    const document = await vscode.workspace.openTextDocument({ language: 'text', content: text });
    await vscode.window.showTextDocument(document, { preview: false, preserveFocus: true });
}
