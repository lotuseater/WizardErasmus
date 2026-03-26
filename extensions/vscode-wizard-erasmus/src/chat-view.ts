import * as vscode from 'vscode';
import { WizardClient, WizardMessage } from './wizard-client';

const log = vscode.window.createOutputChannel('Wizard Erasmus Chat');

export class ChatViewProvider implements vscode.WebviewViewProvider {
    private view?: vscode.WebviewView;
    private activeFile = '';

    constructor(
        private readonly extensionUri: vscode.Uri,
        private readonly client: WizardClient
    ) {
        // Listen for messages from the wizard server
        client.onMessage((msg) => this.handleWizardMessage(msg));
    }

    private thinkingTimer: NodeJS.Timeout | null = null;

    resolveWebviewView(
        webviewView: vscode.WebviewView,
        _context: vscode.WebviewViewResolveContext,
        _token: vscode.CancellationToken
    ) {
        this.view = webviewView;

        webviewView.webview.options = {
            enableScripts: true,
            localResourceRoots: [this.extensionUri]
        };

        webviewView.webview.html = this.getHtml();

        // Handle messages from the webview
        webviewView.webview.onDidReceiveMessage(msg => {
            switch (msg.type) {
                case 'send':
                    this.sendMessage(msg.text);
                    break;
                case 'tool_call':
                    this.callTool(msg.tool, msg.input || {});
                    break;
                case 'command':
                    vscode.commands.executeCommand(msg.command);
                    break;
            }
        });

        // Sync connection status and workspace path when webview becomes visible
        setTimeout(() => {
            this.postToWebview({
                type: 'status',
                connected: this.client.connected,
                authenticated: this.client.authenticated,
                sessionId: this.client.sessionId
            });
            // Send workspace path so buttons can use it
            const folders = vscode.workspace.workspaceFolders;
            if (folders) {
                this.postToWebview({
                    type: 'workspace_path',
                    path: folders[0].uri.fsPath
                });
            }
        }, 500);
    }

    sendMessage(text: string) {
        log.appendLine(`[sendMessage] "${text.substring(0, 50)}" view=${!!this.view}`);

        // Show user message in chat
        this.postToWebview({
            type: 'user_message',
            text: text
        });

        // Send to wizard server
        const sent = this.client.sendText(text);
        log.appendLine(`[sendMessage] sent=${sent}`);
        if (sent) {
            this.postToWebview({ type: 'thinking', show: true });
            // Safety timeout: clear thinking after 120s
            if (this.thinkingTimer) clearTimeout(this.thinkingTimer);
            this.thinkingTimer = setTimeout(() => {
                this.postToWebview({ type: 'thinking', show: false });
                this.postToWebview({
                    type: 'wizard_message',
                    text: 'Response timed out. The wizard may still be processing. Try again.',
                    isError: true
                });
            }, 120000);
        } else {
            this.postToWebview({
                type: 'wizard_message',
                text: 'Not connected to the Wizard Erasmus server.\n\n'
                    + 'To start the server, run in a terminal:\n'
                    + '  build\\wizard_erasmus.exe --server-only\n\n'
                    + 'The extension will auto-reconnect when the server starts.',
                isError: true
            });
        }
    }

    callTool(tool: string, input: Record<string, any>) {
        log.appendLine(`[callTool] ${tool}`);
        const sent = this.client.callTool(tool, input);
        if (sent) {
            this.postToWebview({ type: 'thinking', show: true });
            if (this.thinkingTimer) clearTimeout(this.thinkingTimer);
            this.thinkingTimer = setTimeout(() => {
                this.postToWebview({ type: 'thinking', show: false });
            }, 120000);
        } else {
            this.postToWebview({
                type: 'wizard_message',
                text: 'Not connected to the server.',
                isError: true
            });
        }
    }

    setActiveFile(file: string) {
        this.activeFile = file;
        this.postToWebview({ type: 'active_file', file });
    }

    onFileSaved(file: string) {
        this.postToWebview({ type: 'file_saved', file });
    }

    private handleWizardMessage(msg: WizardMessage) {
        log.appendLine(`[handleWizardMessage] type=${msg.type} text=${(msg.text || '').substring(0, 60)}`);
        switch (msg.type) {
            case 'text_response':
                if (this.thinkingTimer) {
                    clearTimeout(this.thinkingTimer);
                    this.thinkingTimer = null;
                }
                this.postToWebview({ type: 'thinking', show: false });
                this.postToWebview({
                    type: 'wizard_message',
                    text: msg.text ?? '',
                    sender: msg.sender ?? 'wizard'
                });
                break;

            case 'tool_status':
                this.postToWebview({
                    type: 'tool_status',
                    tool_name: msg.tool_name,
                    target: msg.target,
                    verdict: msg.verdict,
                    success: msg.success
                });
                break;

            case 'auth_status':
                this.postToWebview({
                    type: 'status',
                    connected: true,
                    authenticated: msg.authenticated ?? false,
                    sessionId: msg.session_id ?? ''
                });
                break;

            case 'tool_result':
                if (this.thinkingTimer) {
                    clearTimeout(this.thinkingTimer);
                    this.thinkingTimer = null;
                }
                this.postToWebview({ type: 'thinking', show: false });
                this.postToWebview({
                    type: 'tool_result',
                    tool: msg.tool,
                    success: msg.success,
                    data: msg.data
                });
                break;

            case 'tool_error':
                if (this.thinkingTimer) {
                    clearTimeout(this.thinkingTimer);
                    this.thinkingTimer = null;
                }
                this.postToWebview({ type: 'thinking', show: false });
                this.postToWebview({
                    type: 'wizard_message',
                    text: `Tool error (${msg.tool}): ${msg.error}`,
                    isError: true
                });
                break;

            case 'error':
                this.postToWebview({
                    type: 'wizard_message',
                    text: msg.message ?? 'Unknown error',
                    isError: true
                });
                break;
        }
    }

    private postToWebview(msg: any) {
        this.view?.webview.postMessage(msg);
    }

    private getHtml(): string {
        return `<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<style>
    :root {
        --bg: var(--vscode-editor-background);
        --fg: var(--vscode-editor-foreground);
        --input-bg: var(--vscode-input-background);
        --input-fg: var(--vscode-input-foreground);
        --input-border: var(--vscode-input-border);
        --btn-bg: var(--vscode-button-background);
        --btn-fg: var(--vscode-button-foreground);
        --wizard-color: #b482ff;
        --user-color: #00c8ff;
        --tool-color: #ffc832;
        --error-color: #ff5050;
        --allow-color: #3cff3c;
        --deny-color: #ff3c3c;
    }
    * { margin: 0; padding: 0; box-sizing: border-box; }
    body {
        font-family: var(--vscode-font-family, 'Consolas', monospace);
        font-size: var(--vscode-font-size, 13px);
        color: var(--fg);
        background: var(--bg);
        height: 100vh;
        display: flex;
        flex-direction: column;
    }
    #status {
        padding: 4px 8px;
        font-size: 11px;
        opacity: 0.7;
        border-bottom: 1px solid var(--input-border);
    }
    #status .connected { color: var(--allow-color); }
    #status .disconnected { color: var(--error-color); }
    #chat {
        flex: 1;
        overflow-y: auto;
        padding: 8px;
    }
    .msg {
        margin-bottom: 8px;
        padding: 6px 8px;
        border-radius: 4px;
        line-height: 1.4;
        white-space: pre-wrap;
        word-wrap: break-word;
    }
    .msg.user {
        background: rgba(0, 200, 255, 0.08);
        border-left: 3px solid var(--user-color);
    }
    .msg.wizard {
        background: rgba(180, 130, 255, 0.08);
        border-left: 3px solid var(--wizard-color);
    }
    .msg.error {
        background: rgba(255, 80, 80, 0.1);
        border-left: 3px solid var(--error-color);
    }
    .msg .sender {
        font-weight: bold;
        margin-bottom: 2px;
    }
    .msg.user .sender { color: var(--user-color); }
    .msg.wizard .sender { color: var(--wizard-color); }
    .tool-event {
        font-size: 11px;
        padding: 2px 8px;
        opacity: 0.8;
        color: var(--tool-color);
    }
    .tool-event .verdict-allow { color: var(--allow-color); }
    .tool-event .verdict-deny { color: var(--deny-color); }
    #thinking {
        display: none;
        padding: 8px;
        opacity: 0.6;
        font-style: italic;
    }
    #thinking.visible { display: block; }
    #input-area {
        display: flex;
        padding: 6px;
        gap: 4px;
        border-top: 1px solid var(--input-border);
    }
    #input {
        flex: 1;
        background: var(--input-bg);
        color: var(--input-fg);
        border: 1px solid var(--input-border);
        padding: 6px 8px;
        font-family: inherit;
        font-size: inherit;
        border-radius: 3px;
        outline: none;
    }
    #input:focus { border-color: var(--btn-bg); }
    #send-btn {
        background: var(--btn-bg);
        color: var(--btn-fg);
        border: none;
        padding: 6px 12px;
        border-radius: 3px;
        cursor: pointer;
        font-size: inherit;
    }
    #send-btn:hover { opacity: 0.9; }
    .quick-actions {
        display: flex;
        gap: 4px;
        padding: 4px 6px;
        flex-wrap: wrap;
    }
    .quick-btn {
        font-size: 11px;
        padding: 2px 6px;
        border-radius: 3px;
        border: 1px solid var(--input-border);
        background: transparent;
        color: var(--fg);
        cursor: pointer;
        opacity: 0.7;
    }
    .quick-btn:hover { opacity: 1; background: var(--input-bg); }
    code {
        background: rgba(255,255,255,0.06);
        padding: 1px 4px;
        border-radius: 2px;
        font-size: 12px;
    }
    pre {
        background: rgba(255,255,255,0.04);
        padding: 8px;
        border-radius: 4px;
        overflow-x: auto;
        margin: 4px 0;
    }
</style>
</head>
<body>
    <div id="status">
        <span class="disconnected">Connecting...</span>
    </div>
    <div id="chat">
        <div class="msg wizard">
            <div class="sender">Wizard Erasmus</div>
            Greetings! I am your secure AI coding assistant.
            Ask me anything about your code, or use the quick actions below.
        </div>
    </div>
    <div id="thinking">Wizard is thinking...</div>
    <div class="quick-actions">
        <button class="quick-btn" onclick="callTool('memory_stats', {})">Memory</button>
        <button class="quick-btn" onclick="callTool('recall_memories', {max_results: 5})">Recall</button>
        <button class="quick-btn" onclick="callTool('prepare_context', {task_description: 'general overview'})">Context</button>
        <button class="quick-btn" onclick="callTool('check_antipatterns', {proposed_action: lastUserMessage()})">Check Plan</button>
        <button class="quick-btn" onclick="callTool('prolog_list_kbs', {})">Prolog KBs</button>
        <button class="quick-btn" onclick="callToolWithPath('index_project')">Index</button>
        <button class="quick-btn" onclick="callToolWithPath('git_status')">Git</button>
    </div>
    <div id="input-area">
        <input id="input" type="text" placeholder="Ask the wizard..." />
        <button id="send-btn" onclick="send()">Send</button>
    </div>

<script>
    const vscode = acquireVsCodeApi();
    const chat = document.getElementById('chat');
    const input = document.getElementById('input');
    const thinking = document.getElementById('thinking');
    const status = document.getElementById('status');

    input.addEventListener('keydown', (e) => {
        if (e.key === 'Enter' && !e.shiftKey) {
            e.preventDefault();
            send();
        }
    });

    function send() {
        const text = input.value.trim();
        if (!text) return;
        input.value = '';
        lastMsg = text;
        vscode.postMessage({ type: 'send', text });
    }

    function sendQuick(text) {
        vscode.postMessage({ type: 'send', text });
    }

    var workspacePath = '';
    var lastMsg = '';

    function lastUserMessage() { return lastMsg || 'no action specified'; }

    function callTool(tool, input) {
        addMessage('You', '[tool: ' + tool + ']', 'user');
        vscode.postMessage({ type: 'tool_call', tool: tool, input: input });
    }

    function callToolWithPath(tool) {
        callTool(tool, { path: workspacePath || '.' });
    }

    function escapeHtml(str) {
        if (!str) return '';
        return String(str).replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;');
    }

    function formatMessage(text) {
        if (!text) return '';
        let html = escapeHtml(text);
        // Bold
        html = html.replace(/\\*\\*([^*]+)\\*\\*/g, '<strong>$1</strong>');
        return html;
    }

    function addMessage(sender, text, type) {
        const div = document.createElement('div');
        div.className = 'msg ' + type;
        div.innerHTML = '<div class="sender">' + escapeHtml(sender) + '</div>' + formatMessage(text);
        chat.appendChild(div);
        chat.scrollTop = chat.scrollHeight;
    }

    function addToolEvent(toolName, verdict, target) {
        const div = document.createElement('div');
        div.className = 'tool-event';
        const vClass = verdict === 'ALLOW' ? 'verdict-allow' : 'verdict-deny';
        div.innerHTML = '<span class="' + vClass + '">[' + escapeHtml(verdict) + ']</span> ' +
                        escapeHtml(toolName) + (target ? ' -> ' + escapeHtml(target) : '');
        chat.appendChild(div);
        chat.scrollTop = chat.scrollHeight;
    }

    window.addEventListener('message', (event) => {
        try {
            const msg = event.data;
            switch (msg.type) {
                case 'user_message':
                    addMessage('You', msg.text || '', 'user');
                    break;
                case 'wizard_message':
                    addMessage('Wizard', msg.text || '(empty response)', msg.isError ? 'error' : 'wizard');
                    break;
                case 'tool_status':
                    addToolEvent(msg.tool_name || '', msg.verdict || '', msg.target || '');
                    break;
                case 'thinking':
                    thinking.className = msg.show ? 'visible' : '';
                    break;
                case 'status': {
                    const cls = msg.connected ? 'connected' : 'disconnected';
                    const txt = msg.connected
                        ? (msg.authenticated ? 'Connected (authenticated)' : 'Connected (dev mode)')
                        : 'Disconnected';
                    status.innerHTML = '<span class="' + cls + '">' + txt + '</span>';
                    break;
                }
                case 'disconnected':
                    status.innerHTML = '<span class="disconnected">Disconnected</span>';
                    break;
                case 'workspace_path':
                    workspacePath = msg.path || '';
                    break;
            }
        } catch (e) {
            const errDiv = document.createElement('div');
            errDiv.className = 'msg error';
            errDiv.textContent = 'Error: ' + e;
            chat.appendChild(errDiv);
        }
    });
</script>
</body>
</html>`;
    }
}
