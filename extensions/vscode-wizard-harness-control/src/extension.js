const fs = require('fs');
const path = require('path');
const vscode = require('vscode');

const POLL_MS = 250;
const REQUEST_FILE = 'request.json';
const RESPONSES_FILE = 'responses.jsonl';
const STATE_FILE = 'state.json';

function nowIso() {
    return new Date().toISOString();
}

function controlDir() {
    const runRoot = (process.env.WIZARD_HARNESS_RUN_ROOT || '').trim();
    if (!runRoot) {
        return undefined;
    }
    return path.join(runRoot, 'control');
}

function ensureControlDir(dir) {
    fs.mkdirSync(dir, { recursive: true });
}

function writeJson(filePath, payload) {
    ensureControlDir(path.dirname(filePath));
    fs.writeFileSync(filePath, JSON.stringify(payload, null, 2), 'utf-8');
}

function appendJsonl(filePath, payload) {
    ensureControlDir(path.dirname(filePath));
    fs.appendFileSync(filePath, `${JSON.stringify(payload)}\n`, 'utf-8');
}

function collectWindowState() {
    return {
        focused: vscode.window.state.focused,
        activeTextEditor: vscode.window.activeTextEditor
            ? vscode.window.activeTextEditor.document.uri.toString()
            : '',
        visibleEditors: vscode.window.visibleTextEditors.length,
        workspaceFolders: (vscode.workspace.workspaceFolders || []).map((folder) => folder.uri.fsPath),
    };
}

async function performAction(action, args) {
    switch (action) {
        case 'ping':
            return { pong: true };
        case 'openCodexSidebar':
            await vscode.commands.executeCommand('chatgpt.openSidebar');
            return { opened: 'codex-sidebar' };
        case 'newCodexChat':
            await vscode.commands.executeCommand('chatgpt.newChat');
            return { opened: 'codex-chat' };
        case 'openClaudeSidebar':
            await vscode.commands.executeCommand('claude-vscode.sidebar.open');
            return { opened: 'claude-sidebar' };
        case 'newClaudeConversation':
            await vscode.commands.executeCommand('claude-vscode.newConversation');
            return { opened: 'claude-conversation' };
        case 'focusClaude':
            await vscode.commands.executeCommand('claude-vscode.focus');
            return { focused: 'claude' };
        case 'openWizardShell':
            await vscode.commands.executeCommand('workbench.view.extension.wizard-erasmus');
            return { opened: 'wizard-shell' };
        case 'getWindowState':
            return collectWindowState();
        case 'executeCommand': {
            const command = typeof args.command === 'string' ? args.command : '';
            if (!command) {
                throw new Error('executeCommand requires a command string');
            }
            const commandArgs = Array.isArray(args.args) ? args.args : [];
            const result = await vscode.commands.executeCommand(command, ...commandArgs);
            return { executed: command, args: commandArgs, result: result ?? null };
        }
        default:
            throw new Error(`Unknown harness action: ${action}`);
    }
}

function activate(context) {
    const dir = controlDir();
    if (!dir) {
        return;
    }

    const requestPath = path.join(dir, REQUEST_FILE);
    const responsePath = path.join(dir, RESPONSES_FILE);
    const statePath = path.join(dir, STATE_FILE);
    let lastSeq = 0;

    const writeState = (extra = {}) => {
        writeJson(statePath, {
            status: 'ready',
            updated_at: nowIso(),
            control_dir: dir,
            window: collectWindowState(),
            ...extra,
        });
    };

    const poll = async () => {
        writeState();
        if (!fs.existsSync(requestPath)) {
            return;
        }
        let request;
        try {
            request = JSON.parse(fs.readFileSync(requestPath, 'utf-8'));
        } catch (error) {
            appendJsonl(responsePath, {
                status: 'error',
                seq: -1,
                ts: nowIso(),
                error: String(error),
            });
            return;
        }
        const seq = typeof request.seq === 'number' ? request.seq : 0;
        if (seq <= lastSeq) {
            return;
        }
        lastSeq = seq;
        const action = typeof request.action === 'string' ? request.action : '';
        const args = request.args && typeof request.args === 'object' ? request.args : {};
        try {
            const payload = await performAction(action, args);
            appendJsonl(responsePath, {
                status: 'ok',
                seq,
                ts: nowIso(),
                action,
                payload,
            });
            writeState({ last_action: action, last_seq: seq, last_status: 'ok' });
        } catch (error) {
            appendJsonl(responsePath, {
                status: 'error',
                seq,
                ts: nowIso(),
                action,
                error: error instanceof Error ? error.message : String(error),
            });
            writeState({ last_action: action, last_seq: seq, last_status: 'error' });
        }
    };

    const disposableCommands = [
        vscode.commands.registerCommand('wizard-harness.openCodexSidebar', () => performAction('openCodexSidebar', {})),
        vscode.commands.registerCommand('wizard-harness.newCodexChat', () => performAction('newCodexChat', {})),
        vscode.commands.registerCommand('wizard-harness.openClaudeSidebar', () => performAction('openClaudeSidebar', {})),
        vscode.commands.registerCommand('wizard-harness.newClaudeConversation', () => performAction('newClaudeConversation', {})),
        vscode.commands.registerCommand('wizard-harness.focusClaude', () => performAction('focusClaude', {})),
        vscode.commands.registerCommand('wizard-harness.openWizardShell', () => performAction('openWizardShell', {})),
        vscode.commands.registerCommand('wizard-harness.getWindowState', () => collectWindowState()),
    ];

    const timer = setInterval(() => {
        void poll();
    }, POLL_MS);

    writeState();
    context.subscriptions.push(
        ...disposableCommands,
        { dispose: () => clearInterval(timer) },
    );
}

function deactivate() {}

module.exports = {
    activate,
    deactivate,
};
