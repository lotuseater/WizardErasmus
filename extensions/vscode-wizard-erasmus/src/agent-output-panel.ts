import * as vscode from 'vscode';
import { AgentProcess, AgentStatus } from './agent-process';
import { AgentInfo, getAgentId } from './team-model';

// ── Panel registry (one panel per agent) ────────────────────────────

const activePanels = new Map<string, AgentOutputPanel>();

// ── Panel class ─────────────────────────────────────────────────────

export class AgentOutputPanel implements vscode.Disposable {
    private readonly disposables: vscode.Disposable[] = [];

    private constructor(
        private readonly panel: vscode.WebviewPanel,
        private readonly agent: AgentInfo,
        private readonly proc: AgentProcess,
    ) {
        panel.webview.html = this.renderHtml();

        // Stream output to webview
        this.disposables.push(
            proc.onOutput((chunk) => {
                void panel.webview.postMessage({ type: 'append', text: chunk });
            }),
            proc.onStatusChange((status) => {
                panel.title = this.buildTitle(status);
                void panel.webview.postMessage({
                    type: 'status',
                    status,
                    exitCode: proc.exitCode,
                    elapsed: this.elapsed(),
                });
            }),
            panel.onDidDispose(() => {
                activePanels.delete(proc.id);
                this.dispose();
            }),
            panel.webview.onDidReceiveMessage((msg) => {
                this.handleMessage(msg as PanelMessage);
            }),
        );

        activePanels.set(proc.id, this);
    }

    /** Open or reveal the output panel for an agent. */
    static open(
        context: vscode.ExtensionContext,
        agent: AgentInfo,
        proc: AgentProcess,
    ): AgentOutputPanel {
        const existing = activePanels.get(proc.id);
        if (existing) {
            existing.panel.reveal(undefined, true);
            return existing;
        }

        const panel = vscode.window.createWebviewPanel(
            'wizard-erasmus.agentOutput',
            `Agent: ${agent.project_name || getAgentId(agent)}`,
            { viewColumn: vscode.ViewColumn.One, preserveFocus: false },
            { enableScripts: true, retainContextWhenHidden: true },
        );

        return new AgentOutputPanel(panel, agent, proc);
    }

    /** Reveal an existing panel. Returns true if found. */
    static reveal(agentId: string): boolean {
        const existing = activePanels.get(agentId);
        if (existing) {
            existing.panel.reveal(undefined, false);
            return true;
        }
        return false;
    }

    dispose(): void {
        for (const d of this.disposables) { d.dispose(); }
    }

    // ── Message handling ────────────────────────────────────────────

    private handleMessage(msg: PanelMessage): void {
        switch (msg.action) {
            case 'stop':
                this.proc.kill();
                break;
            case 'restart':
                // TODO: restart via wizard-service
                break;
            case 'sendInput':
                if (msg.text) {
                    this.proc.sendInput(msg.text);
                }
                break;
        }
    }

    // ── Rendering ───────────────────────────────────────────────────

    private buildTitle(status?: AgentStatus): string {
        const s = status || this.proc.status;
        const icon = s === 'running' ? '\u25B6' : s === 'done' ? '\u2713' : s === 'error' ? '\u2717' : '\u23F3';
        const name = this.agent.project_name || getAgentId(this.agent);
        return `${icon} ${name}`;
    }

    private elapsed(): string {
        const ms = Date.now() - this.proc.startedAt;
        const sec = Math.floor(ms / 1000);
        if (sec < 60) { return `${sec}s`; }
        const min = Math.floor(sec / 60);
        return `${min}m ${sec % 60}s`;
    }

    private renderHtml(): string {
        const name = esc(this.agent.project_name || getAgentId(this.agent));
        const role = esc(this.agent.role || 'worker');
        const subtask = esc(this.agent.subtask || '');
        const status = this.proc.status;
        const output = esc(this.proc.output);
        const elapsed = this.elapsed();

        return `<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<style>
:root {
    --bg: #1e1e1e;
    --panel: #252526;
    --border: #3c3c3c;
    --text: #cccccc;
    --muted: #888888;
    --accent: #007acc;
    --green: #4ec9b0;
    --red: #f44747;
    --yellow: #dcdcaa;
}
* { margin: 0; padding: 0; box-sizing: border-box; }
body {
    background: var(--bg);
    color: var(--text);
    font-family: 'Segoe UI', sans-serif;
    font-size: 13px;
    display: flex;
    flex-direction: column;
    height: 100vh;
    overflow: hidden;
}
.header {
    background: var(--panel);
    border-bottom: 1px solid var(--border);
    padding: 10px 16px;
    flex-shrink: 0;
}
.header h2 {
    font-size: 15px;
    font-weight: 600;
    margin-bottom: 4px;
}
.meta {
    font-size: 12px;
    color: var(--muted);
}
.meta .status {
    font-weight: 600;
}
.meta .status.running { color: var(--green); }
.meta .status.done { color: var(--accent); }
.meta .status.error { color: var(--red); }
.meta .status.starting { color: var(--yellow); }
.subtask {
    margin-top: 6px;
    font-size: 12px;
    color: var(--text);
    opacity: 0.85;
}
.toolbar {
    display: flex;
    gap: 6px;
    margin-top: 8px;
}
.toolbar button {
    padding: 4px 12px;
    border: 1px solid var(--border);
    border-radius: 4px;
    background: var(--panel);
    color: var(--text);
    cursor: pointer;
    font-size: 12px;
}
.toolbar button:hover { background: var(--border); }
.toolbar button.danger { border-color: var(--red); color: var(--red); }
.output-wrap {
    flex: 1;
    overflow-y: auto;
    padding: 8px 16px;
    background: var(--bg);
}
#output {
    font-family: 'Cascadia Code', 'Consolas', 'Courier New', monospace;
    font-size: 13px;
    line-height: 1.5;
    white-space: pre-wrap;
    word-break: break-word;
}
.input-bar {
    display: flex;
    border-top: 1px solid var(--border);
    background: var(--panel);
    flex-shrink: 0;
}
.input-bar input {
    flex: 1;
    padding: 8px 12px;
    border: none;
    background: transparent;
    color: var(--text);
    font-size: 13px;
    outline: none;
}
.input-bar input::placeholder { color: var(--muted); }
.input-bar button {
    padding: 8px 16px;
    border: none;
    background: var(--accent);
    color: white;
    cursor: pointer;
    font-size: 12px;
}
.input-bar button:hover { opacity: 0.85; }
.footer {
    background: var(--panel);
    border-top: 1px solid var(--border);
    padding: 4px 16px;
    font-size: 11px;
    color: var(--muted);
    flex-shrink: 0;
}
</style>
</head>
<body>
    <div class="header">
        <h2>${name}</h2>
        <div class="meta">
            <span>${role}</span> &middot;
            <span class="status ${status}" id="status">${status}</span> &middot;
            <span id="elapsed">${elapsed}</span>
        </div>
        <div class="subtask">${subtask}</div>
        <div class="toolbar">
            <button class="danger" data-action="stop">Stop</button>
        </div>
    </div>
    <div class="output-wrap" id="output-wrap">
        <pre id="output">${output}</pre>
    </div>
    <div class="input-bar">
        <input type="text" id="user-input" placeholder="Type a message to this agent..." />
        <button id="send-btn">Send</button>
    </div>
    <div class="footer" id="footer">
        <span id="line-count">${this.proc.lineCount} lines</span> &middot;
        <span>Click to maximize this panel</span>
    </div>
<script>
(function() {
    const vscode = acquireVsCodeApi();
    const outputEl = document.getElementById('output');
    const wrapEl = document.getElementById('output-wrap');
    const statusEl = document.getElementById('status');
    const elapsedEl = document.getElementById('elapsed');
    const lineCountEl = document.getElementById('line-count');
    const inputEl = document.getElementById('user-input');
    let lineCount = ${this.proc.lineCount};

    function scrollToBottom() {
        wrapEl.scrollTop = wrapEl.scrollHeight;
    }

    // Streaming output
    window.addEventListener('message', (event) => {
        const msg = event.data;
        if (msg.type === 'append') {
            outputEl.textContent += msg.text;
            lineCount += (msg.text.match(/\\n/g) || []).length;
            lineCountEl.textContent = lineCount + ' lines';
            scrollToBottom();
        } else if (msg.type === 'status') {
            statusEl.textContent = msg.status;
            statusEl.className = 'status ' + msg.status;
            if (msg.elapsed) { elapsedEl.textContent = msg.elapsed; }
            if (msg.status === 'done' || msg.status === 'error') {
                const suffix = msg.exitCode !== null ? ' (exit ' + msg.exitCode + ')' : '';
                elapsedEl.textContent = msg.elapsed + suffix;
            }
        }
    });

    // Action buttons
    document.addEventListener('click', (e) => {
        const action = e.target.dataset?.action;
        if (action) {
            vscode.postMessage({ action });
        }
    });

    // User input
    function sendInput() {
        const text = inputEl.value.trim();
        if (text) {
            vscode.postMessage({ action: 'sendInput', text });
            outputEl.textContent += '\\n> ' + text + '\\n';
            inputEl.value = '';
            scrollToBottom();
        }
    }
    document.getElementById('send-btn').addEventListener('click', sendInput);
    inputEl.addEventListener('keydown', (e) => {
        if (e.key === 'Enter') { sendInput(); }
    });

    // Initial scroll
    scrollToBottom();
})();
</script>
</body>
</html>`;
    }
}

interface PanelMessage {
    action?: string;
    text?: string;
}

function esc(text: string): string {
    return text
        .replace(/&/g, '&amp;')
        .replace(/</g, '&lt;')
        .replace(/>/g, '&gt;')
        .replace(/"/g, '&quot;');
}
