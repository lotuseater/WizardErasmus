import * as vscode from 'vscode';

import { AutomationPanelController, AUTOMATION_VIEW_ID } from './automation-panel';
import { buildClaudeInsightsMarkdown } from './claude-conversation-insights';
import { AgentInfo, TeamData } from './team-model';
import { promptCreateTeam, TeamTreeProvider, TreeNode } from './team-tree-view';
import { RecoveryActionResult, WizardService } from './wizard-service';

let treeProvider: TeamTreeProvider | undefined;

export function activate(context: vscode.ExtensionContext) {
    const service = new WizardService(context);
    treeProvider = new TeamTreeProvider(service);
    const automationPanel = new AutomationPanelController(service, treeProvider);
    const automationStatusItem = vscode.window.createStatusBarItem(vscode.StatusBarAlignment.Left, 100);
    automationStatusItem.name = 'Wizard Automation';
    automationStatusItem.text = '$(hubot) Wizard Automation';
    automationStatusItem.tooltip = 'Reveal the docked Wizard Erasmus automation view';
    automationStatusItem.command = 'wizard-erasmus.openAutomationPanel';

    const syncAutomationStatusItem = () => {
        if (service.getRuntimeConfig().automation.statusBarEnabled) {
            automationStatusItem.show();
        } else {
            automationStatusItem.hide();
        }
    };
    syncAutomationStatusItem();

    context.subscriptions.push(
        treeProvider,
        automationPanel,
        automationStatusItem,
        vscode.window.createTreeView('wizard-erasmus.teams', {
            treeDataProvider: treeProvider,
            showCollapseAll: true,
        }),
        vscode.window.registerWebviewViewProvider(AUTOMATION_VIEW_ID, automationPanel, {
            webviewOptions: {
                retainContextWhenHidden: true,
            },
        }),
        vscode.workspace.onDidChangeConfiguration((event) => {
            if (event.affectsConfiguration('wizard-erasmus') || event.affectsConfiguration('python.defaultInterpreterPath')) {
                service.clearRuntimeCaches();
                treeProvider?.resetRefreshLoop();
                syncAutomationStatusItem();
                void automationPanel.refresh(false);
            }
        }),
        vscode.commands.registerCommand('wizard-erasmus.createTeam', async () => {
            const teamId = await promptCreateTeam(service);
            if (teamId) {
                await treeProvider?.refresh();
                await automationPanel.refresh(false);
            }
            return teamId;
        }),
        vscode.commands.registerCommand('wizard-erasmus.refreshTeams', async () => {
            await treeProvider?.refresh();
            await automationPanel.refresh(false);
            return treeProvider?.getSnapshot();
        }),
        vscode.commands.registerCommand('wizard-erasmus.openAutomationPanel', async () => {
            await automationPanel.open();
            return true;
        }),
        vscode.commands.registerCommand('wizard-erasmus.seedDemoTeam', async () => {
            try {
                await automationPanel.open();
                await automationPanel.seedDemoTeam();
                await vscode.window.showInformationMessage('Seeded the automation demo team in the docked automation view.');
                return true;
            } catch (error) {
                const message = error instanceof Error ? error.message : String(error);
                await vscode.window.showErrorMessage(`Failed to seed the demo team: ${message}`);
                return undefined;
            }
        }),
        vscode.commands.registerCommand('wizard-erasmus.toggleAutomationHints', async () => {
            try {
                const visible = await automationPanel.toggleHints();
                await automationPanel.open();
                await vscode.window.showInformationMessage(`Automation hints ${visible ? 'enabled' : 'hidden'}.`);
                return visible;
            } catch (error) {
                const message = error instanceof Error ? error.message : String(error);
                await vscode.window.showErrorMessage(`Failed to toggle automation hints: ${message}`);
                return undefined;
            }
        }),
        vscode.commands.registerCommand('wizard-erasmus.focusAgent', async (agent: AgentInfo) => {
            try {
                await service.focusAgent(agent);
            } catch (error) {
                const message = error instanceof Error ? error.message : String(error);
                await vscode.window.showErrorMessage(`Failed to focus agent: ${message}`);
            }
        }),
        vscode.commands.registerCommand('wizard-erasmus.exportTeamSnapshot', async () => {
            try {
                const snapshot = await treeProvider?.getSnapshot(true);
                if (!snapshot) {
                    return undefined;
                }
                return await service.exportSnapshotDocument(snapshot);
            } catch (error) {
                const message = error instanceof Error ? error.message : String(error);
                await vscode.window.showErrorMessage(`Failed to export snapshot: ${message}`);
                return undefined;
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
                await vscode.window.showErrorMessage(`Failed to export Claude insights: ${message}`);
                return undefined;
            }
        }),
        vscode.commands.registerCommand('wizard-erasmus.applyTeamworkProtocol', async (node?: TreeNode) => {
            try {
                const team = node?.team || await pickTeam(treeProvider);
                if (!team) {
                    return undefined;
                }

                const updated = await service.applyTeamworkProtocol(team);
                await vscode.window.showInformationMessage(`Applied ${updated} teamwork protocol rules to "${team.name}".`);
                await treeProvider?.refresh();
                return updated;
            } catch (error) {
                const message = error instanceof Error ? error.message : String(error);
                await vscode.window.showErrorMessage(`Failed to apply teamwork protocol: ${message}`);
                return undefined;
            }
        }),
        vscode.commands.registerCommand('wizard-erasmus.addFenrusHelper', async (node?: TreeNode) => {
            try {
                const team = node?.team || await pickTeam(treeProvider);
                if (!team) {
                    return undefined;
                }

                const result = await service.addFenrusHelper(team);
                if (result.attached) {
                    await vscode.window.showInformationMessage(result.message);
                    await treeProvider?.refresh();
                } else {
                    await vscode.window.showWarningMessage(result.message);
                }
                return result;
            } catch (error) {
                const message = error instanceof Error ? error.message : String(error);
                await vscode.window.showErrorMessage(`Failed to add Fenrus: ${message}`);
                return undefined;
            }
        }),
        vscode.commands.registerCommand('wizard-erasmus.bootstrapTeam', async (node?: TreeNode) => {
            try {
                const team = node?.team || await pickTeam(treeProvider);
                if (!team) {
                    return undefined;
                }

                const result = await service.bootstrapTeam(team);
                const launched = result.workers?.length || 0;
                const failures = result.failures?.length || 0;
                const suffix = failures > 0 ? ` ${failures} launch failures.` : '';
                const message = result.already_bootstrapped
                    ? `Team "${team.name}" already has active workers.`
                    : `Bootstrapped ${launched} workers for "${team.name}".${suffix}`;
                await vscode.window.showInformationMessage(message.trim());
                await treeProvider?.refresh();
                return result;
            } catch (error) {
                const message = error instanceof Error ? error.message : String(error);
                await vscode.window.showErrorMessage(`Failed to bootstrap team: ${message}`);
                return undefined;
            }
        }),
        vscode.commands.registerCommand('wizard-erasmus.readWorkerOutput', async (node?: TreeNode) => {
            try {
                const target = await pickWorkerTarget(treeProvider, node);
                if (!target) {
                    return undefined;
                }

                const result = await service.readWorkerOutput(target.team, target.member);
                await openRecoveryOutput(target.member, result);
                await treeProvider?.refresh();
                return result;
            } catch (error) {
                const message = error instanceof Error ? error.message : String(error);
                await vscode.window.showErrorMessage(`Failed to read worker output: ${message}`);
                return undefined;
            }
        }),
        vscode.commands.registerCommand('wizard-erasmus.sendReminder', async (node?: TreeNode) => {
            try {
                if (node?.member) {
                    const target = await pickWorkerTarget(treeProvider, node);
                    if (!target) {
                        return undefined;
                    }

                    const message = await vscode.window.showInputBox({
                        prompt: 'Optional reminder for this worker. Leave blank to use the automatic recovery reminder.',
                        placeHolder: 'Finish the current step and report changed files, commands run, and blockers.',
                        ignoreFocusOut: true,
                    });
                    if (message === undefined) {
                        return undefined;
                    }

                    const result = await service.sendWorkerReminder(target.team, target.member, message.trim() || undefined);
                    await vscode.window.showInformationMessage(`Reminder sent to ${target.member.project_name || target.member.instance_id || 'worker'}.`);
                    await treeProvider?.refresh();
                    return result;
                }

                const team = node?.team || await pickTeam(treeProvider);
                if (!team) {
                    return undefined;
                }

                const message = await vscode.window.showInputBox({
                    prompt: 'Reminder for all workers in the team',
                    placeHolder: 'New constraint, finding, or course correction to broadcast',
                    ignoreFocusOut: true,
                });
                if (!message?.trim()) {
                    return undefined;
                }

                await service.sendTeamReminder(team, message.trim());
                await vscode.window.showInformationMessage(`Reminder sent to team "${team.name}".`);
                await treeProvider?.refresh();
                return { status: 'ok' };
            } catch (error) {
                const message = error instanceof Error ? error.message : String(error);
                await vscode.window.showErrorMessage(`Failed to send reminder: ${message}`);
                return undefined;
            }
        }),
        vscode.commands.registerCommand('wizard-erasmus.restartWorker', async (node?: TreeNode) => {
            try {
                const target = await pickWorkerTarget(treeProvider, node);
                if (!target) {
                    return undefined;
                }

                const decision = await vscode.window.showWarningMessage(
                    `Restart ${formatWorkerName(target.member)}? The worker will be relaunched with a generated resume packet.`,
                    { modal: true },
                    'Restart',
                );
                if (decision !== 'Restart') {
                    return undefined;
                }

                const result = await service.restartWorker(target.team, target.member);
                const detail = result.new_instance_id ? ` as ${result.new_instance_id}` : '';
                await vscode.window.showInformationMessage(`Restarted ${formatWorkerName(target.member)}${detail}.`);
                await treeProvider?.refresh();
                return result;
            } catch (error) {
                const message = error instanceof Error ? error.message : String(error);
                await vscode.window.showErrorMessage(`Failed to restart worker: ${message}`);
                return undefined;
            }
        }),
        vscode.commands.registerCommand('wizard-erasmus.replaceWorker', async (node?: TreeNode) => {
            try {
                const target = await pickWorkerTarget(treeProvider, node);
                if (!target) {
                    return undefined;
                }

                const subtask = await vscode.window.showInputBox({
                    prompt: 'Replacement subtask',
                    placeHolder: 'Leave unchanged or refine the worker assignment',
                    value: target.member.subtask || '',
                    ignoreFocusOut: true,
                });
                if (subtask === undefined) {
                    return undefined;
                }

                const decision = await vscode.window.showWarningMessage(
                    `Replace ${formatWorkerName(target.member)}? A new worker will inherit the resume packet and the old worker will be marked replaced.`,
                    { modal: true },
                    'Replace',
                );
                if (decision !== 'Replace') {
                    return undefined;
                }

                const result = await service.replaceWorker(target.team, target.member, {
                    subtask: subtask.trim() || target.member.subtask,
                    stopOldInstance: false,
                });
                const detail = result.new_instance_id ? ` with ${result.new_instance_id}` : '';
                await vscode.window.showInformationMessage(`Replaced ${formatWorkerName(target.member)}${detail}.`);
                await treeProvider?.refresh();
                return result;
            } catch (error) {
                const message = error instanceof Error ? error.message : String(error);
                await vscode.window.showErrorMessage(`Failed to replace worker: ${message}`);
                return undefined;
            }
        }),
        vscode.commands.registerCommand('wizard-erasmus.reassignSubtask', async (node?: TreeNode) => {
            try {
                const target = await pickWorkerTarget(treeProvider, node);
                if (!target) {
                    return undefined;
                }

                const subtask = await vscode.window.showInputBox({
                    prompt: 'New worker subtask',
                    value: target.member.subtask || '',
                    placeHolder: 'Refined assignment for this worker',
                    ignoreFocusOut: true,
                });
                if (!subtask?.trim()) {
                    return undefined;
                }

                const instruction = await vscode.window.showInputBox({
                    prompt: 'Optional instruction to send with the reassignment',
                    placeHolder: 'Use blank to only change the recorded subtask',
                    ignoreFocusOut: true,
                });
                if (instruction === undefined) {
                    return undefined;
                }

                const dependencyKind = await promptDependencyKind('Optional dependency type for this reassignment');
                if (dependencyKind === undefined) {
                    return undefined;
                }

                const dependencyTarget = dependencyKind
                    ? await promptDependencyTarget(treeProvider, target.team, target.member, dependencyKind)
                    : undefined;
                if (dependencyKind && dependencyTarget === undefined) {
                    return undefined;
                }

                const dependencyNote = dependencyKind ? await vscode.window.showInputBox({
                    prompt: 'Optional dependency note or handoff note',
                    placeHolder: 'Blocked on reviewer feedback, tool access, or another worker deliverable',
                    value: target.member.dependency_note || '',
                    ignoreFocusOut: true,
                }) : '';
                if (dependencyNote === undefined) {
                    return undefined;
                }

                await service.reassignWorker(target.team, target.member, subtask.trim(), {
                    instruction: instruction.trim() || undefined,
                    waitingOnType: dependencyKind || undefined,
                    waitingOnTarget: dependencyTarget,
                    dependencyNote: dependencyNote.trim() || undefined,
                });
                await vscode.window.showInformationMessage(`Reassigned ${formatWorkerName(target.member)}.`);
                await treeProvider?.refresh();
                return { status: 'ok' };
            } catch (error) {
                const message = error instanceof Error ? error.message : String(error);
                await vscode.window.showErrorMessage(`Failed to reassign worker: ${message}`);
                return undefined;
            }
        }),
        vscode.commands.registerCommand('wizard-erasmus.updateBeliefCard', async (node?: TreeNode) => {
            try {
                const target = await pickWorkerTarget(treeProvider, node);
                if (!target) {
                    return undefined;
                }

                const summary = await vscode.window.showInputBox({
                    prompt: 'Belief summary for this worker',
                    value: target.member.progress
                        ? `${formatWorkerName(target.member)} is ${target.member.status || target.member.state || 'working'} on ${target.member.progress}.`
                        : `${formatWorkerName(target.member)} is ${(target.member.status || target.member.state || 'working')}.`,
                    ignoreFocusOut: true,
                });
                if (!summary?.trim()) {
                    return undefined;
                }

                const currentFocus = await vscode.window.showInputBox({
                    prompt: 'Current focus',
                    value: target.member.current_task || target.member.subtask || '',
                    ignoreFocusOut: true,
                });
                if (currentFocus === undefined) {
                    return undefined;
                }

                const believedState = await vscode.window.showInputBox({
                    prompt: 'What does the worker likely believe right now?',
                    placeHolder: 'Believes the task is blocked on tool access.',
                    ignoreFocusOut: true,
                });
                if (believedState === undefined) {
                    return undefined;
                }

                const blocker = await vscode.window.showInputBox({
                    prompt: 'Optional blocker',
                    value: target.member.dependency_note || '',
                    ignoreFocusOut: true,
                });
                if (blocker === undefined) {
                    return undefined;
                }

                const nextStep = await vscode.window.showInputBox({
                    prompt: 'Expected next step',
                    placeHolder: 'Run tests, wait for reviewer feedback, or continue implementation',
                    ignoreFocusOut: true,
                });
                if (nextStep === undefined) {
                    return undefined;
                }

                await service.updateBeliefCard(target.team, target.member, {
                    beliefSummary: summary.trim(),
                    currentFocus: currentFocus.trim() || undefined,
                    believedState: believedState.trim() || undefined,
                    blocker: blocker.trim() || undefined,
                    nextStep: nextStep.trim() || undefined,
                    confidence: 0.85,
                });
                await vscode.window.showInformationMessage(`Updated belief card for ${formatWorkerName(target.member)}.`);
                await treeProvider?.refresh();
                return { status: 'ok' };
            } catch (error) {
                const message = error instanceof Error ? error.message : String(error);
                await vscode.window.showErrorMessage(`Failed to update belief card: ${message}`);
                return undefined;
            }
        }),
        vscode.commands.registerCommand('wizard-erasmus.setDependency', async (node?: TreeNode) => {
            try {
                const target = await pickWorkerTarget(treeProvider, node);
                if (!target) {
                    return undefined;
                }

                const dependencyKind = await promptDependencyKind('Choose a dependency type');
                if (!dependencyKind) {
                    return undefined;
                }

                const dependencyTarget = await promptDependencyTarget(treeProvider, target.team, target.member, dependencyKind);
                if (dependencyTarget === undefined) {
                    return undefined;
                }

                const dependencyLabel = await vscode.window.showInputBox({
                    prompt: 'Dependency label',
                    placeHolder: 'Waiting on auth reviewer evidence card',
                    value: target.member.dependency_note || target.member.waiting_on_target || '',
                    ignoreFocusOut: true,
                });
                if (!dependencyLabel?.trim()) {
                    return undefined;
                }

                await service.setWorkerDependency(target.team, target.member, {
                    dependencyKind,
                    dependencyLabel: dependencyLabel.trim(),
                    targetInstanceId: dependencyKind === 'worker' ? dependencyTarget : undefined,
                    blocking: true,
                    status: 'active',
                });
                await vscode.window.showInformationMessage(`Dependency recorded for ${formatWorkerName(target.member)}.`);
                await treeProvider?.refresh();
                return { status: 'ok' };
            } catch (error) {
                const message = error instanceof Error ? error.message : String(error);
                await vscode.window.showErrorMessage(`Failed to set dependency: ${message}`);
                return undefined;
            }
        }),
        vscode.commands.registerCommand('wizard-erasmus.pauseRecovery', async (node?: TreeNode) => {
            try {
                const target = await pickWorkerTarget(treeProvider, node);
                if (!target) {
                    return undefined;
                }

                const result = await service.pauseWorkerRecovery(target.team, target.member);
                await vscode.window.showInformationMessage(`Paused automated recovery for ${formatWorkerName(target.member)}.`);
                await treeProvider?.refresh();
                return result;
            } catch (error) {
                const message = error instanceof Error ? error.message : String(error);
                await vscode.window.showErrorMessage(`Failed to pause recovery: ${message}`);
                return undefined;
            }
        }),
        vscode.commands.registerCommand('wizard-erasmus.escalateToFenrus', async (node?: TreeNode) => {
            try {
                const target = await pickWorkerTarget(treeProvider, node);
                if (!target) {
                    return undefined;
                }

                const reason = await vscode.window.showInputBox({
                    prompt: 'Optional escalation note for Wizard/Fenrus',
                    placeHolder: 'Describe why this worker needs oversight. Leave blank for the default escalation packet.',
                    ignoreFocusOut: true,
                });
                if (reason === undefined) {
                    return undefined;
                }

                const result = await service.escalateWorker(target.team, target.member, reason.trim() || undefined);
                const delivery = result.delivered_to ? ` Delivered to ${result.delivered_to}.` : ' Added to team context.';
                await vscode.window.showInformationMessage(`Escalated ${formatWorkerName(target.member)}.${delivery}`);
                await treeProvider?.refresh();
                return result;
            } catch (error) {
                const message = error instanceof Error ? error.message : String(error);
                await vscode.window.showErrorMessage(`Failed to escalate recovery: ${message}`);
                return undefined;
            }
        }),
    );
}

export function deactivate() {
    treeProvider?.dispose();
    treeProvider = undefined;
}

function formatWorkerName(member: AgentInfo): string {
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
    if (!team) {
        return undefined;
    }

    const workers = collectWorkerTargets(team);
    if (workers.length === 0) {
        await vscode.window.showInformationMessage(`Team "${team.name}" has no workers to target.`);
        return undefined;
    }

    if (workers.length === 1) {
        return workers[0];
    }

    const selected = await vscode.window.showQuickPick(
        workers.map((target) => ({
            label: formatWorkerName(target.member),
            description: `${target.member.role || 'member'} · ${target.member.status || target.member.state || 'assigned'}`,
            detail: `${target.team.name}: ${target.member.subtask || target.team.task}`,
            target,
        })),
        {
            placeHolder: 'Choose a worker',
        },
    );

    return selected?.target;
}

async function openRecoveryOutput(member: AgentInfo, result: RecoveryActionResult): Promise<void> {
    const rawText = result.result?.raw_text?.trim();
    if (!rawText) {
        await vscode.window.showInformationMessage(`No terminal output is available for ${formatWorkerName(member)}.`);
        return;
    }

    const document = await vscode.workspace.openTextDocument({
        language: 'text',
        content: rawText,
    });
    await vscode.window.showTextDocument(document, { preview: false, preserveFocus: true });
}

type DependencyKindOption = 'worker' | 'tool' | 'verification' | 'context' | 'external' | null;

async function promptDependencyKind(placeHolder: string): Promise<'worker' | 'tool' | 'verification' | 'context' | 'external' | undefined | null> {
    const items: Array<vscode.QuickPickItem & { dependencyKind: DependencyKindOption }> = [
        { label: 'No dependency', dependencyKind: null, detail: 'Clear or omit dependency metadata for this action.' },
        { label: 'Worker dependency', dependencyKind: 'worker', detail: 'Blocked on another worker or reviewer.' },
        { label: 'Tool dependency', dependencyKind: 'tool', detail: 'Blocked on CLI, environment, or automation access.' },
        { label: 'Verification dependency', dependencyKind: 'verification', detail: 'Waiting on tests, review, or evidence.' },
        { label: 'Context dependency', dependencyKind: 'context', detail: 'Needs clarification or team context update.' },
        { label: 'External dependency', dependencyKind: 'external', detail: 'Blocked on something outside the team.' },
    ];
    const choice = await vscode.window.showQuickPick(items, {
        placeHolder,
    });
    return choice?.dependencyKind;
}

async function promptDependencyTarget(
    provider: TeamTreeProvider | undefined,
    team: TeamData,
    member: AgentInfo,
    dependencyKind: 'worker' | 'tool' | 'verification' | 'context' | 'external',
): Promise<string | undefined> {
    if (dependencyKind === 'worker') {
        const options = collectWorkerTargets(team).filter((candidate) => (candidate.member.instance_id || candidate.member.id) !== (member.instance_id || member.id));
        if (options.length === 0) {
            await vscode.window.showInformationMessage(`Team "${team.name}" has no other workers available as dependency targets.`);
            return undefined;
        }

        const selected = await vscode.window.showQuickPick(
            options.map((candidate) => ({
                label: formatWorkerName(candidate.member),
                description: candidate.member.role || 'member',
                detail: candidate.member.subtask || candidate.team.task,
                instanceId: candidate.member.instance_id || candidate.member.id || '',
            })),
            { placeHolder: 'Choose the worker this task depends on' },
        );
        return selected?.instanceId;
    }

    const target = await vscode.window.showInputBox({
        prompt: `Dependency target for ${dependencyKind}`,
        placeHolder: dependencyKind === 'tool'
            ? 'codex CLI, pytest, VS Code, DAB'
            : dependencyKind === 'verification'
                ? 'review approval, evidence card, test run'
                : dependencyKind === 'context'
                    ? 'requirements clarification, design decision'
                    : 'external system, stakeholder, or dependency',
        ignoreFocusOut: true,
    });
    return target?.trim() || '';
}

async function pickTeam(provider?: TeamTreeProvider): Promise<TeamData | undefined> {
    const teams = provider?.getTeams() || [];
    if (teams.length === 0) {
        await vscode.window.showInformationMessage('No active teams are available.');
        return undefined;
    }

    if (teams.length === 1) {
        return teams[0];
    }

    const selected = await vscode.window.showQuickPick(
        teams.map((team) => ({
            label: team.name,
            description: team.status,
            detail: team.task,
            team,
        })),
        {
            placeHolder: 'Choose a team',
        },
    );

    return selected?.team;
}
