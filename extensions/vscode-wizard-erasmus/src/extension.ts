import * as vscode from 'vscode';
import * as path from 'path';
import * as fs from 'fs';
import { WizardClient } from './wizard-client';
import { ChatViewProvider } from './chat-view';
import { ChildProcess, spawn } from 'child_process';

let client: WizardClient;
let chatProvider: ChatViewProvider;
let serverProcess: ChildProcess | null = null;

export function activate(context: vscode.ExtensionContext) {
    client = new WizardClient();
    chatProvider = new ChatViewProvider(context.extensionUri, client);

    // Register the webview provider for the sidebar chat
    context.subscriptions.push(
        vscode.window.registerWebviewViewProvider('wizard-erasmus.chat', chatProvider)
    );

    // Register commands
    context.subscriptions.push(
        vscode.commands.registerCommand('wizard-erasmus.sendMessage', async () => {
            const msg = await vscode.window.showInputBox({
                placeHolder: 'Ask Wizard Erasmus...',
                prompt: 'What would you like the wizard to help with?'
            });
            if (msg) {
                chatProvider.sendMessage(msg);
            }
        }),

        vscode.commands.registerCommand('wizard-erasmus.indexProject', async () => {
            const folders = vscode.workspace.workspaceFolders;
            if (!folders) {
                vscode.window.showWarningMessage('No workspace folder open');
                return;
            }
            chatProvider.callTool('index_project', { path: folders[0].uri.fsPath });
        }),

        vscode.commands.registerCommand('wizard-erasmus.searchSymbols', async () => {
            const query = await vscode.window.showInputBox({
                placeHolder: 'Symbol name...',
                prompt: 'Search for a function, class, or symbol'
            });
            if (query) {
                chatProvider.sendMessage(`Search for the symbol "${query}" in the project`);
            }
        }),

        vscode.commands.registerCommand('wizard-erasmus.explainSelection', async () => {
            const editor = vscode.window.activeTextEditor;
            if (!editor) return;
            const selection = editor.document.getText(editor.selection);
            const file = editor.document.uri.fsPath;
            const line = editor.selection.start.line + 1;
            chatProvider.sendMessage(
                `Explain this code from ${file}:${line}:\n\`\`\`\n${selection}\n\`\`\``
            );
        }),

        vscode.commands.registerCommand('wizard-erasmus.fixSelection', async () => {
            const editor = vscode.window.activeTextEditor;
            if (!editor) return;
            const selection = editor.document.getText(editor.selection);
            const file = editor.document.uri.fsPath;
            const line = editor.selection.start.line + 1;
            chatProvider.sendMessage(
                `Fix this code in ${file}:${line}:\n\`\`\`\n${selection}\n\`\`\``
            );
        }),

        vscode.commands.registerCommand('wizard-erasmus.suggestContext', async () => {
            const task = await vscode.window.showInputBox({
                placeHolder: 'Describe your task...',
                prompt: 'What are you working on? Wizard will suggest relevant files.'
            });
            if (task) {
                chatProvider.sendMessage(`Use smart_context to find relevant files for: "${task}"`);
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

    // Watch for active editor changes — notify wizard of context
    context.subscriptions.push(
        vscode.window.onDidChangeActiveTextEditor(editor => {
            if (editor) {
                chatProvider.setActiveFile(editor.document.uri.fsPath);
            }
        })
    );

    // Watch for file saves — could trigger re-index
    context.subscriptions.push(
        vscode.workspace.onDidSaveTextDocument(doc => {
            chatProvider.onFileSaved(doc.uri.fsPath);
        })
    );
}

function findServerBinary(): string | null {
    const folders = vscode.workspace.workspaceFolders;
    if (!folders) return null;

    // Look for wizard_erasmus.exe in common locations relative to workspace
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
    if (!binary) {
        return false;
    }

    const cwd = path.dirname(path.dirname(binary));  // Go up from build/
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

        serverProcess.unref();  // Don't keep VS Code alive for this

        serverProcess.on('error', (err) => {
            console.error('Wizard server failed to start:', err.message);
            serverProcess = null;
        });

        serverProcess.on('exit', (code) => {
            console.log('Wizard server exited with code:', code);
            serverProcess = null;
        });

        vscode.window.setStatusBarMessage('$(wand) Wizard Erasmus: Server starting...', 3000);
        return true;
    } catch (e) {
        console.error('Failed to spawn wizard server:', e);
        return false;
    }
}

function connectToServer() {
    const config = vscode.workspace.getConfiguration('wizardErasmus');
    const url = config.get<string>('serverUrl', 'ws://localhost:19750');
    const psk = config.get<string>('psk', '');

    // Try connecting; if fails, try starting server first
    client.connect(url, psk);

    // If not connected after 2s, try auto-starting the server
    setTimeout(() => {
        if (!client.connected) {
            const started = startServer();
            if (started) {
                // Wait for server to initialize, then reconnect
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
