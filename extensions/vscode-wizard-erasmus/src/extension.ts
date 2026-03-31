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

    const automationPanel = new AutomationPanelController(service, treeProvider, context.extensionUri);

    // CLI bridge — Claude Code writes .wizard-cmd.json, reads .wizard-result.json
    service.initCliBridge(async (action, args) => {
        switch (action) {
            case 'inspect':
                return { status: 'ok', teams: treeProvider?.getTeams()?.length ?? 0 };
            case 'refresh':
                await treeProvider?.refresh();
                return { status: 'ok', teams: treeProvider?.getTeams()?.length ?? 0 };
            case 'createTeam': {
                const result = await service.createTeam(
                    String(args.name || 'cli-team'),
                    String(args.task || 'CLI-created team'),
                );
                await treeProvider?.refresh();
                return { status: 'ok', teamId: result.team_id, subtasks: result.subtasks?.length ?? 0 };
            }
            case 'seedDemo': {
                const seeded = await service.seedAutomationDemoTeam();
                await treeProvider?.refresh();
                return { status: 'ok', teamId: seeded.teamId, name: seeded.name };
            }
            case 'healthCheck':
                return await service.runHealthCheck();
            default:
                return { status: 'error', error: `Unknown action: ${action}` };
        }
    });

    context.subscriptions.push(
        treeProvider,
        automationPanel,
        vscode.window.createTreeView('wizard-erasmus.teams', {
            treeDataProvider: treeProvider,
            showCollapseAll: true,
        }),
        vscode.window.registerWebviewViewProvider(AUTOMATION_VIEW_ID, automationPanel),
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
        cmd('wizard-erasmus.focusAgent', async (agent: AgentInfo) => {
            await service.focusAgent(agent);
        }, 'Focus agent'),
        cmd('wizard-erasmus.runHealthCheck', async () => {
            const health = await service.runHealthCheck();
            const document = await vscode.workspace.openTextDocument({
                language: 'json',
                content: JSON.stringify(health, null, 2),
            });
            await vscode.window.showTextDocument(document, { preview: false });
            return health;
        }, 'Health check'),
        cmd('wizard-erasmus.exportTeamSnapshot', async () => {
            const snapshot = await treeProvider?.getSnapshot(true);
            if (!snapshot) { return undefined; }
            return await service.exportSnapshotDocument(snapshot);
        }, 'Export snapshot'),
        cmd('wizard-erasmus.exportClaudeConversationInsights', async () => {
            const insights = await service.loadClaudeConversationInsights(true);
            const document = await vscode.workspace.openTextDocument({
                language: 'markdown',
                content: buildClaudeInsightsMarkdown(insights),
            });
            await vscode.window.showTextDocument(document, { preview: false });
            return insights;
        }, 'Export insights'),

        // ── Team commands ───────────────────────────────────────
        cmd('wizard-erasmus.applyTeamworkProtocol', async (node?: TreeNode) => {
            const team = node?.team || await pickTeam(treeProvider);
            if (!team) { return; }
            const updated = await service.applyTeamworkProtocol(team);
            await vscode.window.showInformationMessage(`Applied ${updated} protocol rules.`);
            await treeProvider?.refresh();
        }, 'Apply protocol'),
        cmd('wizard-erasmus.addFenrusHelper', async (node?: TreeNode) => {
            const team = node?.team || await pickTeam(treeProvider);
            if (!team) { return; }
            const result = await service.addFenrusHelper(team);
            await (result.attached
                ? vscode.window.showInformationMessage(result.message)
                : vscode.window.showWarningMessage(result.message));
            await treeProvider?.refresh();
        }, 'Add Fenrus'),
        cmd('wizard-erasmus.bootstrapTeam', async (node?: TreeNode) => {
            const team = node?.team || await pickTeam(treeProvider);
            if (!team) { return; }
            const result = await service.bootstrapTeam(team);
            await vscode.window.showInformationMessage(
                result.already_bootstrapped
                    ? `Team already has workers.`
                    : `${result.workers?.length || 0} workers launched.`
            );
            await treeProvider?.refresh();
        }, 'Bootstrap team'),

        // ── Worker commands ─────────────────────────────────────
        cmd('wizard-erasmus.readWorkerOutput', async (node?: TreeNode) => {
            const target = await pickWorkerTarget(treeProvider, node);
            if (!target) { return; }
            const result = await service.readWorkerOutput(target.team, target.member);
            await openRecoveryOutput(target.member, result);
            await treeProvider?.refresh();
        }, 'Read output'),
        cmd('wizard-erasmus.sendReminder', async (node?: TreeNode) => {
            if ((node as TreeNode | undefined)?.member) {
                const target = await pickWorkerTarget(treeProvider, node as TreeNode);
                if (!target) { return; }
                const msg = await vscode.window.showInputBox({ prompt: 'Reminder message (blank = auto)', ignoreFocusOut: true });
                if (msg === undefined) { return; }
                await service.sendWorkerReminder(target.team, target.member, msg.trim() || undefined);
                await vscode.window.showInformationMessage('Reminder sent.');
                await treeProvider?.refresh();
                return;
            }
            const team = (node as TreeNode | undefined)?.team || await pickTeam(treeProvider);
            if (!team) { return; }
            const msg = await vscode.window.showInputBox({ prompt: 'Message for all workers', ignoreFocusOut: true });
            if (!msg?.trim()) { return; }
            await service.sendTeamReminder(team, msg.trim());
            await vscode.window.showInformationMessage('Reminder sent to team.');
            await treeProvider?.refresh();
        }, 'Send reminder'),
        cmd('wizard-erasmus.restartWorker', async (node?: TreeNode) => {
            const target = await pickWorkerTarget(treeProvider, node as TreeNode | undefined);
            if (!target) { return; }
            const ok = await vscode.window.showWarningMessage(`Restart ${formatName(target.member)}?`, { modal: true }, 'Restart');
            if (ok !== 'Restart') { return; }
            await service.restartWorker(target.team, target.member);
            await vscode.window.showInformationMessage('Restarted.');
            await treeProvider?.refresh();
        }, 'Restart worker'),
        cmd('wizard-erasmus.replaceWorker', async (node?: TreeNode) => {
            const target = await pickWorkerTarget(treeProvider, node as TreeNode | undefined);
            if (!target) { return; }
            const ok = await vscode.window.showWarningMessage(`Replace ${formatName(target.member)}?`, { modal: true }, 'Replace');
            if (ok !== 'Replace') { return; }
            await service.replaceWorker(target.team, target.member, { stopOldInstance: false });
            await vscode.window.showInformationMessage('Replaced.');
            await treeProvider?.refresh();
        }, 'Replace worker'),
        cmd('wizard-erasmus.reassignSubtask', async (node?: TreeNode) => {
            const target = await pickWorkerTarget(treeProvider, node as TreeNode | undefined);
            if (!target) { return; }
            const subtask = await vscode.window.showInputBox({ prompt: 'New subtask', value: target.member.subtask || '', ignoreFocusOut: true });
            if (!subtask?.trim()) { return; }
            await service.reassignWorker(target.team, target.member, subtask.trim());
            await vscode.window.showInformationMessage('Reassigned.');
            await treeProvider?.refresh();
        }, 'Reassign subtask'),
        cmd('wizard-erasmus.pauseRecovery', async (node?: TreeNode) => {
            const target = await pickWorkerTarget(treeProvider, node as TreeNode | undefined);
            if (!target) { return; }
            await service.pauseWorkerRecovery(target.team, target.member);
            await vscode.window.showInformationMessage('Recovery paused.');
            await treeProvider?.refresh();
        }, 'Pause recovery'),
        cmd('wizard-erasmus.escalateToFenrus', async (node?: TreeNode) => {
            const target = await pickWorkerTarget(treeProvider, node as TreeNode | undefined);
            if (!target) { return; }
            await service.escalateWorker(target.team, target.member);
            await vscode.window.showInformationMessage('Escalated.');
            await treeProvider?.refresh();
        }, 'Escalate to Fenrus'),
        cmd('wizard-erasmus.updateBeliefCard', async (node?: TreeNode) => {
            const target = await pickWorkerTarget(treeProvider, node as TreeNode | undefined);
            if (!target) { return; }
            const summary = await vscode.window.showInputBox({ prompt: 'Belief summary', ignoreFocusOut: true });
            if (!summary?.trim()) { return; }
            await service.updateBeliefCard(target.team, target.member, { beliefSummary: summary.trim() });
            await vscode.window.showInformationMessage('Belief updated.');
            await treeProvider?.refresh();
        }, 'Update belief'),
        cmd('wizard-erasmus.setDependency', async (node?: TreeNode) => {
            const target = await pickWorkerTarget(treeProvider, node as TreeNode | undefined);
            if (!target) { return; }
            const kindItems = [
                { label: 'Worker', depKind: 'worker' as const },
                { label: 'Tool', depKind: 'tool' as const },
                { label: 'Verification', depKind: 'verification' as const },
                { label: 'Context', depKind: 'context' as const },
                { label: 'External', depKind: 'external' as const },
            ];
            const picked = await vscode.window.showQuickPick(kindItems, { placeHolder: 'Dependency kind' });
            if (!picked) { return; }
            const label = await vscode.window.showInputBox({ prompt: 'Dependency label', ignoreFocusOut: true });
            if (!label?.trim()) { return; }
            await service.setWorkerDependency(target.team, target.member, {
                dependencyKind: picked.depKind,
                dependencyLabel: label.trim(),
                blocking: true,
            });
            await vscode.window.showInformationMessage('Dependency set.');
            await treeProvider?.refresh();
        }, 'Set dependency'),

        // ── Demo & diagnostics ─────────────────────────────────
        cmd('wizard-erasmus.seedDemoTeam', async () => {
            const seeded = await service.seedAutomationDemoTeam();
            await treeProvider?.refresh();
            await vscode.window.showInformationMessage(
                `Demo team "${seeded.name}" seeded: ${seeded.workerCount} workers.`
            );
            return seeded;
        }, 'Seed demo'),
        vscode.commands.registerCommand('wizard-erasmus.selfTest', async () => {
            return runSelfTest(service, treeProvider);
        }),

        // ── Backward compat ─────────────────────────────────────
        vscode.commands.registerCommand('wizard-erasmus.openAutomationPanel', async () => {
            await automationPanel.open();
        }),
        vscode.commands.registerCommand('wizard-erasmus.toggleAutomationHints', () => {}),
    );
}

export function deactivate() {
    treeProvider?.dispose();
    treeProvider = undefined;
}

// ── Helpers ─────────────────────────────────────────────────────────

// eslint-disable-next-line @typescript-eslint/no-explicit-any
function cmd(name: string, handler: (...args: any[]) => Promise<any>, label?: string): vscode.Disposable {
    return vscode.commands.registerCommand(name, async (...args: unknown[]) => {
        try {
            return await handler(...args);
        } catch (error) {
            const message = error instanceof Error ? error.message : String(error);
            await vscode.window.showErrorMessage(`${label || 'Action'} failed: ${message}`);
            return undefined;
        }
    });
}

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

interface SelfTestResult {
    passed: boolean;
    checks: Array<{ name: string; passed: boolean; error?: string; ms: number }>;
}

async function runSelfTest(
    service: WizardService,
    provider?: TeamTreeProvider,
): Promise<SelfTestResult> {
    const checks: SelfTestResult['checks'] = [];

    const check = async (name: string, fn: () => Promise<void>) => {
        const t0 = Date.now();
        try {
            await fn();
            checks.push({ name, passed: true, ms: Date.now() - t0 });
        } catch (error) {
            const msg = error instanceof Error ? error.message : String(error);
            checks.push({ name, passed: false, error: msg, ms: Date.now() - t0 });
        }
    };

    await check('getRuntimeConfig', async () => {
        const cfg = service.getRuntimeConfig();
        if (!cfg.projectRoot) { throw new Error('projectRoot is empty'); }
        if (!cfg.mcpDir) { throw new Error('mcpDir is empty'); }
    });

    await check('loadSnapshot', async () => {
        const snapshot = await service.loadSnapshot();
        if (!snapshot) { throw new Error('snapshot is null'); }
    });

    await check('treeViewReady', async () => {
        if (!provider) { throw new Error('treeProvider not initialized'); }
        const teams = provider.getTeams();
        // Zero teams is fine — it just means no active work
        if (!Array.isArray(teams)) { throw new Error('getTeams() did not return array'); }
    });

    await check('seedDemoTeam', async () => {
        const result = await service.seedAutomationDemoTeam();
        if (!result.teamId) { throw new Error('seedDemoTeam returned no teamId'); }
    });

    await check('loadSnapshotWithTeam', async () => {
        const snapshot = await service.loadSnapshot();
        if (!snapshot.teams || snapshot.teams.length === 0) {
            throw new Error('No teams after seeding demo');
        }
    });

    await check('treeViewShowsTeam', async () => {
        if (!provider) { throw new Error('no provider'); }
        await provider.refresh();
        const teams = provider.getTeams();
        if (teams.length === 0) { throw new Error('Tree shows 0 teams after seed+refresh'); }
    });

    const passed = checks.every((c) => c.passed);
    const result: SelfTestResult = { passed, checks };

    service.log(`Self-test ${passed ? 'PASSED' : 'FAILED'}: ${checks.map((c) => `${c.name}:${c.passed ? 'ok' : 'FAIL'}(${c.ms}ms)`).join(', ')}`);

    // Show results in editor
    const lines = [
        `# Wizard Erasmus Self-Test — ${passed ? 'PASSED' : 'FAILED'}`,
        '',
        ...checks.map((c) => `${c.passed ? '[PASS]' : '[FAIL]'} ${c.name} (${c.ms}ms)${c.error ? `\n       ${c.error}` : ''}`),
    ];
    const document = await vscode.workspace.openTextDocument({ language: 'markdown', content: lines.join('\n') });
    await vscode.window.showTextDocument(document, { preview: false });

    return result;
}
