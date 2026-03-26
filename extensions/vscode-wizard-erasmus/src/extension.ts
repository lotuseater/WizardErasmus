import * as vscode from 'vscode';
import * as path from 'path';
import * as fs from 'fs';
import { WizardClient } from './wizard-client';
import { DashboardViewProvider } from './dashboard-view';
import { ChildProcess, spawn } from 'child_process';

let client: WizardClient;
let dashboardProvider: DashboardViewProvider;
let serverProcess: ChildProcess | null = null;

export function activate(context: vscode.ExtensionContext) {
    client = new WizardClient();
    dashboardProvider = new DashboardViewProvider(context.extensionUri, client);

    // Register the webview provider for the sidebar dashboard
    context.subscriptions.push(
        vscode.window.registerWebviewViewProvider('wizard-erasmus.dashboard', dashboardProvider)
    );

    // Register commands
    context.subscriptions.push(
        vscode.commands.registerCommand('wizard-erasmus.newInstance', () => {
            dashboardProvider.promptNewInstance();
        }),

        vscode.commands.registerCommand('wizard-erasmus.sendInstruction', async () => {
            const instanceId = await vscode.window.showInputBox({
                placeHolder: 'Instance ID...',
                prompt: 'Which instance to send instruction to?'
            });
            if (instanceId) {
                dashboardProvider.promptInstruction(instanceId);
            }
        }),

        vscode.commands.registerCommand('wizard-erasmus.stopInstance', async () => {
            const instanceId = await vscode.window.showInputBox({
                placeHolder: 'Instance ID...',
                prompt: 'Which instance to stop?'
            });
            if (instanceId) {
                client.sendStopInstance(instanceId);
            }
        }),

        vscode.commands.registerCommand('wizard-erasmus.reconnect', () => {
            client.disconnect();
            connectToServer();
        })
    );

    // Auto-connect
    const config = vscode.workspace.getConfiguration('wizardErasmus');
    if (config.get<boolean>('autoConnect', true)) {
        connectToServer();
    }
}

function findServerBinary(): string | null {
    const folders = vscode.workspace.workspaceFolders;
    if (!folders) return null;

    const candidates = [
        path.join(folders[0].uri.fsPath, 'build', 'wizard_erasmus.exe'),
        path.join(folders[0].uri.fsPath, 'build', 'Release', 'wizard_erasmus.exe'),
        path.join(folders[0].uri.fsPath, 'build', 'Debug', 'wizard_erasmus.exe'),
        path.join(folders[0].uri.fsPath, 'wizard_erasmus.exe'),
    ];

    for (const candidate of candidates) {
        if (fs.existsSync(candidate)) {
            return candidate;
        }
    }
    return null;
}

function startServer(): boolean {
    const binary = findServerBinary();
    if (!binary) return false;

    const cwd = path.dirname(path.dirname(binary));
    const configPath = path.join(cwd, 'config', 'default.yaml');
    const args = ['--server-only'];
    if (fs.existsSync(configPath)) {
        args.push('--config', configPath);
    }

    try {
        serverProcess = spawn(binary, args, {
            cwd: cwd,
            stdio: 'ignore',
            detached: true,
            windowsHide: true
        });

        serverProcess.unref();

        serverProcess.on('error', (err) => {
            console.error('Bridge server failed to start:', err.message);
            serverProcess = null;
        });

        serverProcess.on('exit', (code) => {
            console.log('Bridge server exited with code:', code);
            serverProcess = null;
        });

        vscode.window.setStatusBarMessage('$(wand) Wizard: Bridge starting...', 3000);
        return true;
    } catch (e) {
        console.error('Failed to spawn bridge server:', e);
        return false;
    }
}

function connectToServer() {
    const config = vscode.workspace.getConfiguration('wizardErasmus');
    const url = config.get<string>('serverUrl', 'ws://localhost:19750');
    const psk = config.get<string>('psk', '');

    client.connect(url, psk);

    setTimeout(() => {
        if (!client.connected) {
            const started = startServer();
            if (started) {
                setTimeout(() => {
                    if (!client.connected) {
                        client.connect(url, psk);
                    }
                }, 3000);
            }
        }
    }, 2000);
}

export function deactivate() {
    if (client) {
        client.disconnect();
    }
    if (serverProcess) {
        serverProcess.kill();
        serverProcess = null;
    }
}
