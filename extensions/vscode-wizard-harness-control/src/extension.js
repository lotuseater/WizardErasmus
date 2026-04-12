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

async function firstWizardWorkerAgent() {
    const inspect = await vscode.commands.executeCommand('wizard-erasmus.inspectState');
    const agents = Array.isArray(inspect?.state?.agents) ? inspect.state.agents : [];
    const isFenrus = (entry) => {
        const id = String(entry?.id || '');
        const title = String(entry?.title || '').trim().toLowerCase();
        return /^fenrus(?:-|$)/i.test(id) || title === 'fenrus';
    };
    const worker = agents.find((entry) => {
        if (!entry || typeof entry !== 'object') {
            return false;
        }
        const id = String(entry.id || '');
        return id.startsWith('worker-');
    }) || agents.find((entry) => {
        if (!entry || typeof entry !== 'object') {
            return false;
        }
        const backend = String(entry.backend || '');
        return backend === 'local-process' && !isFenrus(entry);
    });
    if (!worker || typeof worker.id !== 'string' || !worker.id) {
        throw new Error('No live Wizard worker agent is available yet.');
    }
    return worker;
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
        case 'launchWizardRuntime': {
            const result = await vscode.commands.executeCommand('wizard-erasmus.launchRuntime');
            return { executed: 'wizard-erasmus.launchRuntime', result: result ?? null };
        }
        case 'launchAdditionalWizardRuntime': {
            const result = await vscode.commands.executeCommand('wizard-erasmus.launchAdditionalInstance');
            return { executed: 'wizard-erasmus.launchAdditionalInstance', result: result ?? null };
        }
        case 'refreshWizardShell': {
            const result = await vscode.commands.executeCommand('wizard-erasmus.refreshTeams');
            return { executed: 'wizard-erasmus.refreshTeams', result: result ?? null };
        }
        case 'attachLatestWizardInstance': {
            const result = await vscode.commands.executeCommand('wizard-erasmus.attachActiveInstance');
            return { executed: 'wizard-erasmus.attachActiveInstance', result: result ?? null };
        }
        case 'closeWizardRuntime': {
            await vscode.commands.executeCommand('wizard-erasmus.closeInstance');
            const state = await vscode.commands.executeCommand('wizard-erasmus.inspectState');
            return { executed: 'wizard-erasmus.closeInstance', result: state ?? null };
        }
        case 'forceWizardOversight': {
            const result = await vscode.commands.executeCommand('wizard-erasmus.forceOversight');
            return { executed: 'wizard-erasmus.forceOversight', result: result ?? null };
        }
        case 'runWizardHealthSweep': {
            const result = await vscode.commands.executeCommand('wizard-erasmus.runRuntimeHealthSweep');
            return { executed: 'wizard-erasmus.runRuntimeHealthSweep', result: result ?? null };
        }
        case 'resumeWizardPendingAgents': {
            const result = await vscode.commands.executeCommand('wizard-erasmus.resumePendingAgents');
            return { executed: 'wizard-erasmus.resumePendingAgents', result: result ?? null };
        }
        case 'interruptWizardSelectedAgent': {
            const result = await vscode.commands.executeCommand('wizard-erasmus.interruptSelectedAgent');
            return { executed: 'wizard-erasmus.interruptSelectedAgent', result: result ?? null };
        }
        case 'useWizardSelectedAgentDefault': {
            const result = await vscode.commands.executeCommand('wizard-erasmus.useSelectedAgentDefault');
            return { executed: 'wizard-erasmus.useSelectedAgentDefault', result: result ?? null };
        }
        case 'forceWizardSelectedAgentCodex': {
            const result = await vscode.commands.executeCommand('wizard-erasmus.forceSelectedAgentCodex');
            return { executed: 'wizard-erasmus.forceSelectedAgentCodex', result: result ?? null };
        }
        case 'forceWizardSelectedAgentClaude': {
            const result = await vscode.commands.executeCommand('wizard-erasmus.forceSelectedAgentClaude');
            return { executed: 'wizard-erasmus.forceSelectedAgentClaude', result: result ?? null };
        }
        case 'forceWizardSelectedAgentClaudeCode': {
            const result = await vscode.commands.executeCommand('wizard-erasmus.forceSelectedAgentClaudeCode');
            return { executed: 'wizard-erasmus.forceSelectedAgentClaudeCode', result: result ?? null };
        }
        case 'restoreLatestWizardSession': {
            const result = await vscode.commands.executeCommand('wizard-erasmus.restoreLatestSession');
            return { executed: 'wizard-erasmus.restoreLatestSession', result: result ?? null };
        }
        case 'flushWizardSnapshot': {
            const result = await vscode.commands.executeCommand('wizard-erasmus.flushRuntimeSnapshot');
            return { executed: 'wizard-erasmus.flushRuntimeSnapshot', result: result ?? null };
        }
        case 'startWizardSession': {
            const prompt = typeof args.prompt === 'string' ? args.prompt : '';
            if (!prompt.trim()) {
                throw new Error('startWizardSession requires a prompt string');
            }
            const result = await vscode.commands.executeCommand(
                'wizard-erasmus.beginSessionWithPrompt',
                prompt,
            );
            return { executed: 'wizard-erasmus.beginSessionWithPrompt', prompt, result: result ?? null };
        }
        case 'sendWizardFollowUp': {
            const prompt = typeof args.prompt === 'string' ? args.prompt : '';
            if (!prompt.trim()) {
                throw new Error('sendWizardFollowUp requires a prompt string');
            }
            const result = await vscode.commands.executeCommand(
                'wizard-erasmus.beginFollowUpWithPrompt',
                prompt,
            );
            return { executed: 'wizard-erasmus.beginFollowUpWithPrompt', prompt, result: result ?? null };
        }
        case 'sendWizardTerminalText': {
            const text = typeof args.text === 'string' ? args.text : '';
            const agentId = typeof args.agentId === 'string' ? args.agentId : '';
            if (!text.trim()) {
                throw new Error('sendWizardTerminalText requires text');
            }
            const result = await vscode.commands.executeCommand(
                'wizard-erasmus.sendTerminalText',
                text,
                agentId || undefined,
            );
            return { executed: 'wizard-erasmus.sendTerminalText', text, agentId, result: result ?? null };
        }
        case 'setWizardSelectedAgentModel': {
            const model = typeof args.model === 'string' ? args.model : '';
            const agentId = typeof args.agentId === 'string' ? args.agentId : '';
            if (!model.trim()) {
                throw new Error('setWizardSelectedAgentModel requires model');
            }
            const result = await vscode.commands.executeCommand(
                'wizard-erasmus.setSelectedAgentModel',
                model,
                agentId || undefined,
            );
            return { executed: 'wizard-erasmus.setSelectedAgentModel', model, agentId, result: result ?? null };
        }
        case 'setWizardStartupProfile': {
            const result = await vscode.commands.executeCommand(
                'wizard-erasmus.setStartupProfile',
                args && typeof args === 'object' ? args : {},
            );
            return { executed: 'wizard-erasmus.setStartupProfile', args, result: result ?? null };
        }
        case 'setWizardTerminalTrace': {
            if (typeof args.enabled !== 'boolean') {
                throw new Error('setWizardTerminalTrace requires an enabled boolean');
            }
            const result = await vscode.commands.executeCommand(
                'wizard-erasmus.toggleTerminalTrace',
                args.enabled,
            );
            return { executed: 'wizard-erasmus.toggleTerminalTrace', enabled: args.enabled, result: result ?? null };
        }
        case 'selectWizardTerminalAgent': {
            const agentId = typeof args.agentId === 'string' ? args.agentId : '';
            if (!agentId.trim()) {
                throw new Error('selectWizardTerminalAgent requires an agentId');
            }
            const result = await vscode.commands.executeCommand(
                'wizard-erasmus.selectTerminalAgent',
                agentId,
            );
            return { executed: 'wizard-erasmus.selectTerminalAgent', agentId, result: result ?? null };
        }
        case 'selectWizardFirstWorkerAgent': {
            const worker = await firstWizardWorkerAgent();
            await vscode.commands.executeCommand('wizard-erasmus.focusAgent', worker.id);
            const result = await vscode.commands.executeCommand(
                'wizard-erasmus.selectTerminalAgent',
                worker.id,
            );
            return {
                executed: 'wizard-erasmus.selectTerminalAgent',
                agentId: worker.id,
                label: String(worker.title || worker.id),
                backend: String(worker.backend || ''),
                result: result ?? null,
            };
        }
        case 'focusWizardAgent': {
            const agentId = typeof args.agentId === 'string' ? args.agentId : '';
            if (!agentId.trim()) {
                throw new Error('focusWizardAgent requires an agentId');
            }
            const result = await vscode.commands.executeCommand('wizard-erasmus.focusAgent', agentId);
            return { executed: 'wizard-erasmus.focusAgent', agentId, result: result ?? null };
        }
        case 'inspectWizardState': {
            const result = await vscode.commands.executeCommand('wizard-erasmus.inspectState');
            return { executed: 'wizard-erasmus.inspectState', result: result ?? null };
        }
        case 'inspectWizardShellPresentation': {
            const result = await vscode.commands.executeCommand('wizard-erasmus.inspectShellPresentation');
            return { executed: 'wizard-erasmus.inspectShellPresentation', result: result ?? null };
        }
        case 'inspectWizardSessionTree': {
            const result = await vscode.commands.executeCommand('wizard-erasmus.inspectSessionTree');
            return { executed: 'wizard-erasmus.inspectSessionTree', result: result ?? null };
        }
        case 'invokeWizardTreePrimaryAction': {
            const contextValue = typeof args.contextValue === 'string' ? args.contextValue : '';
            const labelContains = typeof args.labelContains === 'string' ? args.labelContains.trim().toLowerCase() : '';
            if (!contextValue) {
                throw new Error('invokeWizardTreePrimaryAction requires a contextValue');
            }
            let target;
            for (let attempt = 0; attempt < 4 && !target; attempt += 1) {
                const tree = await vscode.commands.executeCommand('wizard-erasmus.inspectSessionTree');
                const buckets = [
                    ...(Array.isArray(tree?.rootItems) ? tree.rootItems : []),
                    ...(Array.isArray(tree?.activeInstances) ? tree.activeInstances : []),
                    ...(Array.isArray(tree?.agents) ? tree.agents : []),
                    ...(Array.isArray(tree?.restores) ? tree.restores : []),
                ];
                target = buckets.find((entry) => {
                    if (!entry || typeof entry !== 'object') {
                        return false;
                    }
                    if (entry.contextValue !== contextValue) {
                        return false;
                    }
                    if (!labelContains) {
                        return true;
                    }
                    return String(entry.label || '').toLowerCase().includes(labelContains);
                });
                if (!target && attempt < 3) {
                    await new Promise((resolve) => setTimeout(resolve, 150));
                }
            }
            if (!target) {
                throw new Error(`No tree item matched contextValue=${contextValue}`);
            }
            if (typeof target.command !== 'string' || !target.command) {
                throw new Error(`Tree item ${String(target.label || contextValue)} has no primary command`);
            }
            const commandArguments = Array.isArray(target.commandArguments) ? target.commandArguments : [];
            const result = await vscode.commands.executeCommand(target.command, ...commandArguments);
            return {
                executed: 'wizard-tree-primary-action',
                sourceContextValue: contextValue,
                sourceLabel: String(target.label || ''),
                sourceCommand: target.command,
                sourceCommandArguments: commandArguments,
                result: result ?? null,
            };
        }
        case 'restoreWizardSession': {
            const targetPath = typeof args.path === 'string' ? args.path : '';
            if (!targetPath.trim()) {
                throw new Error('restoreWizardSession requires a restore-state path');
            }
            const result = await vscode.commands.executeCommand('wizard-erasmus.restoreSessionFromEntry', targetPath);
            return { executed: 'wizard-erasmus.restoreSessionFromEntry', path: targetPath, result: result ?? null };
        }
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
        vscode.commands.registerCommand('wizard-harness.launchWizardRuntime', () => performAction('launchWizardRuntime', {})),
        vscode.commands.registerCommand('wizard-harness.launchAdditionalWizardRuntime', () => performAction('launchAdditionalWizardRuntime', {})),
        vscode.commands.registerCommand('wizard-harness.refreshWizardShell', () => performAction('refreshWizardShell', {})),
        vscode.commands.registerCommand('wizard-harness.attachLatestWizardInstance', () => performAction('attachLatestWizardInstance', {})),
        vscode.commands.registerCommand('wizard-harness.closeWizardRuntime', () => performAction('closeWizardRuntime', {})),
        vscode.commands.registerCommand('wizard-harness.forceWizardOversight', () => performAction('forceWizardOversight', {})),
        vscode.commands.registerCommand('wizard-harness.runWizardHealthSweep', () => performAction('runWizardHealthSweep', {})),
        vscode.commands.registerCommand('wizard-harness.restoreLatestWizardSession', () => performAction('restoreLatestWizardSession', {})),
        vscode.commands.registerCommand('wizard-harness.interruptWizardSelectedAgent', () => performAction('interruptWizardSelectedAgent', {})),
        vscode.commands.registerCommand('wizard-harness.useWizardSelectedAgentDefault', () => performAction('useWizardSelectedAgentDefault', {})),
        vscode.commands.registerCommand('wizard-harness.forceWizardSelectedAgentCodex', () => performAction('forceWizardSelectedAgentCodex', {})),
        vscode.commands.registerCommand('wizard-harness.forceWizardSelectedAgentClaude', () => performAction('forceWizardSelectedAgentClaude', {})),
        vscode.commands.registerCommand('wizard-harness.forceWizardSelectedAgentClaudeCode', () => performAction('forceWizardSelectedAgentClaudeCode', {})),
        vscode.commands.registerCommand('wizard-harness.flushWizardSnapshot', () => performAction('flushWizardSnapshot', {})),
        vscode.commands.registerCommand('wizard-harness.startWizardSession', (args) => performAction('startWizardSession', args || {})),
        vscode.commands.registerCommand('wizard-harness.sendWizardFollowUp', (args) => performAction('sendWizardFollowUp', args || {})),
        vscode.commands.registerCommand('wizard-harness.sendWizardTerminalText', (args) => performAction('sendWizardTerminalText', args || {})),
        vscode.commands.registerCommand('wizard-harness.setWizardSelectedAgentModel', (args) => performAction('setWizardSelectedAgentModel', args || {})),
        vscode.commands.registerCommand('wizard-harness.setWizardTerminalTrace', (args) => performAction('setWizardTerminalTrace', args || {})),
        vscode.commands.registerCommand('wizard-harness.selectWizardTerminalAgent', (args) => performAction('selectWizardTerminalAgent', args || {})),
        vscode.commands.registerCommand('wizard-harness.selectWizardFirstWorkerAgent', () => performAction('selectWizardFirstWorkerAgent', {})),
        vscode.commands.registerCommand('wizard-harness.focusWizardAgent', (args) => performAction('focusWizardAgent', args || {})),
        vscode.commands.registerCommand('wizard-harness.inspectWizardState', () => performAction('inspectWizardState', {})),
        vscode.commands.registerCommand('wizard-harness.inspectWizardShellPresentation', () => performAction('inspectWizardShellPresentation', {})),
        vscode.commands.registerCommand('wizard-harness.inspectWizardSessionTree', () => performAction('inspectWizardSessionTree', {})),
        vscode.commands.registerCommand('wizard-harness.invokeWizardTreePrimaryAction', (args) => performAction('invokeWizardTreePrimaryAction', args || {})),
        vscode.commands.registerCommand('wizard-harness.restoreWizardSession', (args) => performAction('restoreWizardSession', args || {})),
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
