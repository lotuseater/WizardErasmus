import * as vscode from 'vscode';

import { describeTeamAppShellPresentation, renderTeamAppShell, summarizeRenderedTeamAppShell } from './team-app-shell-render';
import { WizardShellClient } from './wizard-shell-client';

export const TEAM_APP_SHELL_VIEW_ID = 'wizard-erasmus.shell';
export const WIZARD_CONTAINER_COMMAND = 'workbench.view.extension.wizard-erasmus';

export class TeamAppShellViewProvider implements vscode.WebviewViewProvider, vscode.Disposable {
    private view: vscode.WebviewView | undefined;
    private readonly subscription: vscode.Disposable;
    private lastRenderedHtmlLength = 0;
    private lastRenderedHtml = '';

    constructor(
        private readonly client: WizardShellClient,
        private readonly extensionUri: vscode.Uri,
        private readonly showError: (message: string) => Promise<unknown> | Thenable<unknown> = (message) => vscode.window.showErrorMessage(message),
    ) {
        this.subscription = this.client.onDidChangeState(() => {
            this.render();
        });
    }

    dispose(): void {
        this.subscription.dispose();
    }

    async open(): Promise<void> {
        await vscode.commands.executeCommand(WIZARD_CONTAINER_COMMAND);
    }

    async resolveWebviewView(view: vscode.WebviewView): Promise<void> {
        this.view = view;
        view.webview.options = {
            enableScripts: true,
            localResourceRoots: [vscode.Uri.joinPath(this.extensionUri, 'media')],
        };
        view.webview.onDidReceiveMessage(async (message) => {
            try {
                await this.handleMessage(message);
            } catch (error) {
                await this.showError(error instanceof Error ? error.message : String(error));
            }
        });
        this.render();
    }

    private render(): void {
        if (!this.view) {
            return;
        }
        const html = renderTeamAppShell(
            this.client.getState(),
            this.view.webview,
            this.extensionUri,
        );
        this.lastRenderedHtml = html;
        this.lastRenderedHtmlLength = html.length;
        this.view.webview.html = html;
    }

    inspectPresentation(): Record<string, unknown> {
        const presentation = describeTeamAppShellPresentation(this.client.getState());
        return {
            viewResolved: Boolean(this.view),
            renderedHtmlLength: this.lastRenderedHtmlLength,
            renderedHtmlSummary: summarizeRenderedTeamAppShell(this.lastRenderedHtml, presentation),
            presentation,
        };
    }

    private async handleMessage(message: Record<string, unknown>): Promise<void> {
        const command = typeof message.command === 'string' ? message.command : '';
        switch (command) {
            case 'launch':
                await this.client.launchRuntime();
                await this.client.refresh({ autoLaunch: false });
                return;
            case 'launch-window':
                if (this.client.getState().runtimeMode === 'extension') {
                    await this.client.attachToActiveInstance();
                } else {
                    await this.client.launchInstance();
                }
                await this.client.refresh({ autoLaunch: false });
                return;
            case 'attach-latest':
                await this.client.attachToActiveInstance();
                return;
            case 'close-runtime':
                await this.client.closeRuntime(true);
                return;
            case 'refresh':
                await this.client.refresh({ autoLaunch: false });
                return;
            case 'approve-project-trust':
                await this.client.approvePendingTrust();
                return;
            case 'request-project-trust':
                await this.client.requestProjectTrust();
                return;
            case 'force-oversight':
                await this.client.invokeRuntimeAction('force_oversight');
                return;
            case 'health-sweep':
                await this.client.invokeRuntimeAction('health_check');
                return;
            case 'resume-pending':
                await this.client.invokeRuntimeAction('resume_pending_agents');
                return;
            case 'set-selected-agent-model': {
                const selected = this.client.getState().selectedAgentDetails;
                const model = (await vscode.window.showInputBox({
                    prompt: selected
                        ? `Model override for ${selected.title}`
                        : 'Model override for the selected Wizard agent',
                    ignoreFocusOut: true,
                    value: selected?.model || '',
                }))?.trim() || '';
                if (!model) {
                    return;
                }
                await this.client.setAgentModelOverride(model, selected?.agentId);
                return;
            }
            case 'interrupt-selected-agent':
                await this.client.invokeRuntimeAction('interrupt_selected_agent');
                return;
            case 'selected-agent-default':
                await this.client.invokeRuntimeAction('agent_use_default');
                return;
            case 'selected-agent-codex':
                await this.client.invokeRuntimeAction('agent_force_codex');
                return;
            case 'selected-agent-claude':
                await this.client.invokeRuntimeAction('agent_force_claude');
                return;
            case 'selected-agent-claude-code':
                await this.client.invokeRuntimeAction('agent_force_claude_code');
                return;
            case 'restore-latest':
                await this.client.invokeRuntimeAction('restore_latest_session', 20_000);
                return;
            case 'flush-snapshot':
                await this.client.invokeRuntimeAction('flush_snapshot', 20_000);
                return;
            case 'export': {
                const payload = await this.client.exportInspectPayload();
                const document = await vscode.workspace.openTextDocument({
                    language: 'json',
                    content: JSON.stringify(payload, null, 2),
                });
                await vscode.window.showTextDocument(document, { preview: false });
                return;
            }
            case 'apply-startup-profile':
                await this.client.setStartupProfile({
                    teamMode: typeof message.teamMode === 'string' ? message.teamMode : undefined,
                    launcherPreset: typeof message.launcherPreset === 'string' ? message.launcherPreset : undefined,
                    fenrusLauncherSelection:
                        typeof message.fenrusLauncherSelection === 'string'
                            ? message.fenrusLauncherSelection
                            : undefined,
                    dangerousMode:
                        typeof message.dangerousMode === 'boolean' ? message.dangerousMode : undefined,
                    command: typeof message.commandText === 'string' ? message.commandText : undefined,
                    model: typeof message.model === 'string' ? message.model : undefined,
                    reasoningEffort:
                        typeof message.reasoningEffort === 'string' ? message.reasoningEffort : undefined,
                });
                return;
            case 'start-session': {
                const prompt = typeof message.prompt === 'string' ? message.prompt.trim() : '';
                if (!prompt) {
                    throw new Error('Enter a prompt before starting a Wizard session.');
                }
                await this.client.submitInitialPrompt(prompt);
                return;
            }
            case 'send-follow-up': {
                const prompt = typeof message.prompt === 'string' ? message.prompt.trim() : '';
                if (!prompt) {
                    throw new Error('Enter a follow-up prompt before sending it.');
                }
                await this.client.submitFollowUp(prompt);
                return;
            }
            case 'select-agent': {
                const agentId = typeof message.agentId === 'string' ? message.agentId : '';
                if (agentId) {
                    await this.client.selectAgent(agentId, true);
                }
                return;
            }
            case 'select-terminal-agent': {
                const agentId = typeof message.agentId === 'string' ? message.agentId : '';
                if (agentId) {
                    await this.client.selectTerminalAgent(agentId);
                }
                return;
            }
            case 'open-agent-terminal': {
                const agentId = typeof message.agentId === 'string' ? message.agentId : '';
                await this.client.openAgentTerminal(agentId || undefined);
                return;
            }
            case 'send-terminal': {
                const text = typeof message.text === 'string' ? message.text.trim() : '';
                const agentId = typeof message.agentId === 'string' ? message.agentId : '';
                if (!text) {
                    throw new Error('Enter terminal input before sending it.');
                }
                await this.client.sendTerminalText(text, agentId || undefined);
                return;
            }
            case 'toggle-terminal-trace': {
                const enabled = typeof message.enabled === 'boolean'
                    ? message.enabled
                    : !this.client.getState().terminalShowLowSignal;
                await this.client.setTerminalLowSignal(enabled);
                return;
            }
            case 'attach-instance': {
                const instanceId = typeof message.instanceId === 'string' ? message.instanceId : '';
                if (instanceId) {
                    await this.client.attachToActiveInstance(instanceId);
                }
                return;
            }
            case 'pick-restore': {
                const uri = await vscode.window.showOpenDialog({
                    canSelectMany: false,
                    openLabel: 'Restore Wizard Session',
                    filters: { 'JSON': ['json'] },
                });
                if (uri && uri[0]) {
                    await this.client.restoreSession(uri[0].fsPath);
                }
                return;
            }
            case 'restore-path': {
                const targetPath = typeof message.path === 'string' ? message.path : '';
                if (targetPath) {
                    await this.client.restoreSession(targetPath);
                }
                return;
            }
            default:
                return;
        }
    }
}
