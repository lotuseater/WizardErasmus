import * as vscode from 'vscode';

import { TeamAppShellState, TeamAppStartupProfileUpdate } from './team-app-types';

export interface WizardShellClient extends vscode.Disposable {
    readonly onDidChangeState: vscode.Event<TeamAppShellState>;

    getState(): TeamAppShellState;
    refresh(options?: { autoLaunch?: boolean }): Promise<TeamAppShellState>;
    launchRuntime(): Promise<unknown>;
    launchInstance(target?: string): Promise<unknown>;
    attachToActiveInstance(instanceId?: string): Promise<TeamAppShellState>;
    closeRuntime(force?: boolean): Promise<TeamAppShellState>;
    submitInitialPrompt(prompt: string): Promise<TeamAppShellState>;
    submitFollowUp(prompt: string): Promise<TeamAppShellState>;
    restoreSession(statePath: string): Promise<TeamAppShellState>;
    selectAgent(agentId: string, switchToTerminal?: boolean): Promise<TeamAppShellState>;
    selectTerminalAgent(agentId: string): Promise<TeamAppShellState>;
    sendTerminalText(text: string, agentId?: string): Promise<TeamAppShellState>;
    openAgentTerminal(agentId?: string): Promise<TeamAppShellState>;
    inspectAgentTerminal(agentId?: string): Promise<Record<string, unknown>>;
    setAgentModelOverride(model: string, agentId?: string): Promise<TeamAppShellState>;
    setTerminalLowSignal(enabled: boolean): Promise<TeamAppShellState>;
    setStartupProfile(update: TeamAppStartupProfileUpdate): Promise<TeamAppShellState>;
    approvePendingTrust(): Promise<TeamAppShellState>;
    requestProjectTrust(): Promise<TeamAppShellState>;
    invokeRuntimeAction(action: string, timeoutMs?: number): Promise<TeamAppShellState>;
    exportInspectPayload(): Promise<Record<string, unknown>>;
    runHealthCheck(): Promise<Record<string, unknown>>;
    reconfigure(): Promise<void>;
}
