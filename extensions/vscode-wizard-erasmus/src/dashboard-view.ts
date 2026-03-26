import * as vscode from 'vscode';
import { WizardClient, ClaudeInstance, BridgeMessage } from './wizard-client';

export class DashboardViewProvider implements vscode.WebviewViewProvider {
    private view?: vscode.WebviewView;
    private instances: Map<string, ClaudeInstance> = new Map();

    constructor(
        private readonly extensionUri: vscode.Uri,
        private readonly client: WizardClient
    ) {
        client.onMessage((msg) => this.handleBridgeMessage(msg));
    }

    resolveWebviewView(webviewView: vscode.WebviewView) {
        this.view = webviewView;

        webviewView.webview.options = {
            enableScripts: true,
            localResourceRoots: [this.extensionUri]
        };

        webviewView.webview.html = this.getHtml();

        webviewView.webview.onDidReceiveMessage((msg) => {
            switch (msg.type) {
                case 'new_instance':
                    this.promptNewInstance();
                    break;
                case 'send_instruction':
                    this.promptInstruction(msg.instanceId);
                    break;
                case 'stop_instance':
                    this.client.sendStopInstance(msg.instanceId);
                    break;
                case 'refresh':
                    this.client.requestInstanceList();
                    break;
                case 'send_text':
                    this.client.sendTextMessage(msg.text, msg.instanceId);
                    break;
            }
        });

        // Request instance list when view opens
        if (this.client.connected) {
            this.client.requestInstanceList();
        }
    }

    async promptNewInstance() {
        const path = await vscode.window.showInputBox({
            placeHolder: 'C:/Users/Oleh/Documents/GitHub/project-name',
            prompt: 'Project folder path for new Claude Code instance'
        });
        if (!path) return;

        const instruction = await vscode.window.showInputBox({
            placeHolder: '(optional) Initial instruction...',
            prompt: 'What should Claude Code work on?'
        });

        this.client.sendCreateInstance(path, instruction || undefined);
        this.postToWebview({ type: 'status', text: `Creating instance for ${path}...` });
    }

    async promptInstruction(instanceId: string) {
        const instruction = await vscode.window.showInputBox({
            placeHolder: 'Instruction for Claude Code...',
            prompt: 'What should this instance work on?'
        });
        if (!instruction) return;

        this.client.sendInstruction(instanceId, instruction);
    }

    private handleBridgeMessage(msg: BridgeMessage) {
        switch (msg.type) {
            case 'instance_list':
                this.instances.clear();
                for (const inst of msg.instances || []) {
                    this.instances.set(inst.id, inst);
                }
                this.updateWebview();
                break;
            case 'instance_update':
            case 'instance_created':
                if (msg.instance) {
                    this.instances.set(msg.instance.id, msg.instance);
                    this.updateWebview();
                }
                // Also update from top-level fields
                if (msg.id && (msg as any).state) {
                    this.instances.set((msg as any).id, msg as any);
                    this.updateWebview();
                }
                break;
            case 'instance_stopped':
                if (msg.instance_id) {
                    const inst = this.instances.get(msg.instance_id);
                    if (inst) {
                        inst.state = 'stopped';
                        this.updateWebview();
                    }
                }
                break;
            case 'auth_status':
                this.postToWebview({
                    type: 'connection',
                    connected: true,
                    authenticated: msg.authenticated
                });
                if (msg.authenticated) {
                    this.client.requestInstanceList();
                }
                break;
            case 'disconnected':
                this.postToWebview({ type: 'connection', connected: false });
                break;
            case 'text_response':
                this.postToWebview({
                    type: 'message',
                    text: msg.text,
                    sender: msg.sender,
                    instanceId: (msg as any).instance_id
                });
                break;
        }
    }

    private updateWebview() {
        const arr = Array.from(this.instances.values())
            .filter(i => i.state !== 'stopped');
        this.postToWebview({ type: 'instances', instances: arr });
    }

    private postToWebview(msg: any) {
        this.view?.webview.postMessage(msg);
    }

    private getHtml(): string {
        return `<!DOCTYPE html>
<html>
<head>
<meta charset="UTF-8">
<style>
body {
    font-family: var(--vscode-font-family);
    color: var(--vscode-foreground);
    background: var(--vscode-sideBar-background);
    margin: 0; padding: 8px;
    font-size: 13px;
}
#status {
    padding: 6px 10px;
    border-radius: 4px;
    margin-bottom: 10px;
    font-size: 12px;
    background: var(--vscode-badge-background);
    color: var(--vscode-badge-foreground);
}
.disconnected { background: #c53030 !important; }
.toolbar {
    display: flex; gap: 6px; margin-bottom: 10px;
}
button {
    background: var(--vscode-button-background);
    color: var(--vscode-button-foreground);
    border: none; padding: 5px 10px;
    border-radius: 3px; cursor: pointer;
    font-size: 12px;
}
button:hover { background: var(--vscode-button-hoverBackground); }
.instance-card {
    background: var(--vscode-editor-background);
    border: 1px solid var(--vscode-panel-border);
    border-radius: 6px; padding: 10px;
    margin-bottom: 8px; cursor: pointer;
}
.instance-card:hover { border-color: var(--vscode-focusBorder); }
.instance-header {
    display: flex; align-items: center; gap: 8px;
    margin-bottom: 4px;
}
.project-name { font-weight: bold; flex: 1; }
.state-badge {
    font-size: 11px; padding: 2px 8px;
    border-radius: 10px; font-weight: 600;
}
.state-idle { background: #2d6a4f; color: #b7e4c7; }
.state-working { background: #1d4ed8; color: #bfdbfe; }
.state-waiting_input { background: #d97706; color: #fef3c7; }
.state-error { background: #c53030; color: #fed7d7; }
.state-starting { background: #6b7280; color: #e5e7eb; }
.task-text {
    font-size: 12px; color: var(--vscode-descriptionForeground);
    white-space: nowrap; overflow: hidden; text-overflow: ellipsis;
    margin-top: 4px;
}
.instance-actions {
    display: flex; gap: 4px; margin-top: 6px;
}
.instance-actions button { font-size: 11px; padding: 3px 8px; }
.btn-danger { background: #c53030; }
.btn-danger:hover { background: #e53e3e; }
#empty {
    text-align: center; padding: 40px 10px;
    color: var(--vscode-descriptionForeground);
}
#empty pre {
    font-size: 10px; line-height: 1.2;
    color: #9966ff; margin: 10px 0;
}
.message-area {
    margin-top: 10px; padding: 8px;
    background: var(--vscode-editor-background);
    border-radius: 4px; font-size: 12px;
    max-height: 150px; overflow-y: auto;
    display: none;
}
.input-area {
    display: flex; gap: 4px; margin-top: 8px;
}
.input-area input {
    flex: 1; padding: 5px 8px;
    background: var(--vscode-input-background);
    color: var(--vscode-input-foreground);
    border: 1px solid var(--vscode-input-border);
    border-radius: 3px; font-size: 12px;
}
</style>
</head>
<body>
<div id="status">Connecting to bridge...</div>

<div class="toolbar">
    <button onclick="newInstance()">+ New Instance</button>
    <button onclick="refresh()">Refresh</button>
</div>

<div id="instances"></div>

<div id="empty">
    <pre>
    /\\
   /  \\
  / ★  \\
 /______\\
   |  |
  ~Wizard~
    </pre>
    <p>No active instances</p>
    <p style="font-size:11px">Click "New Instance" to open a project<br>with Claude Code</p>
</div>

<div class="input-area">
    <input id="msgInput" placeholder="Send message to Wizard..." onkeydown="if(event.key==='Enter')sendMsg()">
    <button onclick="sendMsg()">Send</button>
</div>

<div id="messages" class="message-area"></div>

<script>
const vscode = acquireVsCodeApi();
let instances = [];

function newInstance() { vscode.postMessage({type: 'new_instance'}); }
function refresh() { vscode.postMessage({type: 'refresh'}); }

function sendMsg() {
    const input = document.getElementById('msgInput');
    const text = input.value.trim();
    if (!text) return;
    vscode.postMessage({type: 'send_text', text});
    input.value = '';
    addMessage('You', text);
}

function sendInstruction(id) {
    vscode.postMessage({type: 'send_instruction', instanceId: id});
}

function stopInstance(id) {
    if (confirm('Stop this instance?')) {
        vscode.postMessage({type: 'stop_instance', instanceId: id});
    }
}

function addMessage(sender, text) {
    const area = document.getElementById('messages');
    area.style.display = 'block';
    const div = document.createElement('div');
    div.style.marginBottom = '4px';
    div.innerHTML = '<b style="color:' + (sender === 'You' ? '#00ccff' : '#b482ff') + '">' +
        sender + ':</b> ' + escapeHtml(text).substring(0, 300);
    area.appendChild(div);
    area.scrollTop = area.scrollHeight;
}

function escapeHtml(s) {
    return s.replace(/&/g,'&amp;').replace(/</g,'&lt;').replace(/>/g,'&gt;');
}

function renderInstances() {
    const container = document.getElementById('instances');
    const empty = document.getElementById('empty');

    if (instances.length === 0) {
        container.innerHTML = '';
        empty.style.display = 'block';
        return;
    }
    empty.style.display = 'none';

    container.innerHTML = instances.map(inst => {
        const stateClass = 'state-' + inst.state;
        const task = inst.current_task || 'No active task';
        return \`<div class="instance-card">
            <div class="instance-header">
                <span class="project-name">\${escapeHtml(inst.project_name)}</span>
                <span class="state-badge \${stateClass}">\${inst.state}</span>
            </div>
            <div class="task-text">\${escapeHtml(task)}</div>
            <div class="instance-actions">
                <button onclick="sendInstruction('\${inst.id}')">Send Instruction</button>
                <button class="btn-danger" onclick="stopInstance('\${inst.id}')">Stop</button>
            </div>
        </div>\`;
    }).join('');
}

window.addEventListener('message', event => {
    const msg = event.data;
    switch (msg.type) {
        case 'instances':
            instances = msg.instances;
            renderInstances();
            break;
        case 'connection':
            const status = document.getElementById('status');
            if (msg.connected && msg.authenticated) {
                status.textContent = 'Connected to bridge';
                status.className = '';
            } else if (msg.connected) {
                status.textContent = 'Connected (authenticating...)';
                status.className = '';
            } else {
                status.textContent = 'Disconnected from bridge';
                status.className = 'disconnected';
            }
            break;
        case 'status':
            document.getElementById('status').textContent = msg.text;
            break;
        case 'message':
            addMessage(msg.sender || 'Wizard', msg.text || '');
            break;
    }
});

renderInstances();
</script>
</body>
</html>`;
    }
}
