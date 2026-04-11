import * as vscode from 'vscode';
import { AgentProcess, AgentProcessRegistry, AgentStatus } from './agent-process';
import { escapeHtml, resolveStyleUris, StyleUris } from './html-utils';
import { AgentInfo, getAgentId } from './team-model';

// ── Panel registry (one panel per agent) ────────────────────────────

const activePanels = new Map<string, AgentOutputPanel>();

// ── Panel class ─────────────────────────────────────────────────────

export class AgentOutputPanel implements vscode.Disposable {
    private readonly disposables: vscode.Disposable[] = [];

    private readonly styleUris: StyleUris | undefined;

    private constructor(
        private readonly panel: vscode.WebviewPanel,
        private readonly agent: AgentInfo,
        private proc: AgentProcess,
        private readonly registry?: AgentProcessRegistry,
        extensionUri?: vscode.Uri,
    ) {
        if (extensionUri) {
            this.styleUris = resolveStyleUris(panel.webview, extensionUri, 'agent-output.css');
        }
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
        registry?: AgentProcessRegistry,
    ): AgentOutputPanel {
        const existing = activePanels.get(proc.id);
        if (existing) {
            existing.panel.reveal(undefined, true);
            return existing;
        }

        const localResourceRoots = context.extensionUri
            ? [vscode.Uri.joinPath(context.extensionUri, 'media')]
            : [];

        const panel = vscode.window.createWebviewPanel(
            'wizard-erasmus.agentOutput',
            `Agent: ${agent.project_name || getAgentId(agent)}`,
            { viewColumn: vscode.ViewColumn.One, preserveFocus: false },
            { enableScripts: true, retainContextWhenHidden: true, localResourceRoots },
        );

        return new AgentOutputPanel(panel, agent, proc, registry, context.extensionUri);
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
                this.restartAgent();
                break;
            case 'sendInput':
                if (msg.text) {
                    this.proc.sendInput(msg.text);
                }
                break;
        }
    }

    private restartAgent(): void {
        if (!this.registry) { return; }

        // Respawn the process with the same parameters
        const newProc = this.registry.spawn(this.proc.id, {
            cli: this.proc.cli,
            args: [...this.proc.args],
            cwd: this.proc.cwd || this.agent.project_path || '.',
            role: this.proc.role,
            subtask: this.proc.subtask,
            closeStdinOnStart: this.proc.closeStdinOnStart,
        });

        // Rebind event listeners
        this.disposables.push(
            newProc.onOutput((chunk) => {
                void this.panel.webview.postMessage({ type: 'append', text: chunk });
            }),
            newProc.onStatusChange((status) => {
                this.panel.title = this.buildTitle(status);
                void this.panel.webview.postMessage({
                    type: 'status',
                    status,
                    exitCode: newProc.exitCode,
                    elapsed: this.elapsed(),
                });
            }),
        );

        this.proc = newProc;

        // Notify webview of restart
        void this.panel.webview.postMessage({ type: 'append', text: '\n--- Restarted ---\n' });
        void this.panel.webview.postMessage({
            type: 'status',
            status: newProc.status,
            exitCode: null,
            elapsed: '0s',
        });
    }

    // ── Rendering ───────────────────────────────────────────────────

    private buildTitle(status?: AgentStatus): string {
        const s = status || this.proc.status;
        const icon = s === 'running'
            ? '\u25B6'
            : s === 'done'
                ? '\u2713'
                : s === 'error'
                    ? '\u2717'
                    : s === 'stopped'
                        ? '\u25A0'
                        : '\u23F3';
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
        const name = escapeHtml(this.agent.project_name || getAgentId(this.agent));
        const role = escapeHtml(this.agent.role || 'worker');
        const subtask = escapeHtml(this.agent.subtask || '');
        const status = this.proc.status;
        const output = escapeHtml(this.proc.output);
        const elapsed = this.elapsed();

        const styleBlock = this.styleUris
            ? `<link rel="stylesheet" href="${this.styleUris.sharedCss}" />\n<link rel="stylesheet" href="${this.styleUris.panelCss}" />`
            : `<style>
*{margin:0;padding:0;box-sizing:border-box}
body{background:var(--vscode-editor-background,#1e1e1e);color:var(--vscode-foreground,#ccc);font-family:var(--vscode-font-family,'Segoe UI',sans-serif);font-size:13px;display:flex;flex-direction:column;height:100vh;overflow:hidden}
.header{background:var(--vscode-sideBar-background,#252526);border-bottom:1px solid var(--vscode-widget-border,#3c3c3c);padding:10px 14px;flex-shrink:0}
.header h2{font-size:15px;font-weight:600;margin-bottom:4px}
.header-meta{display:flex;align-items:center;flex-wrap:wrap;gap:6px;font-size:12px;color:var(--vscode-descriptionForeground,#888)}
.header-meta .sep{opacity:.4}
.header-meta .status{font-weight:600;transition:color .2s ease}
.status-running{color:var(--vscode-testing-runAction,#4ec9b0)}.status-done{color:var(--vscode-terminal-ansiGreen,#4ec9b0)}.status-error{color:var(--vscode-errorForeground,#f44747)}.status-stopped{color:var(--vscode-descriptionForeground,#888)}.status-starting{color:var(--vscode-terminal-ansiYellow,#dcdcaa)}
.subtask{margin-top:6px;font-size:12px;color:var(--vscode-foreground,#ccc);opacity:.85}
.toolbar{display:flex;flex-wrap:wrap;gap:6px;margin-top:8px}
.toolbar button{padding:4px 12px;border:1px solid var(--vscode-widget-border,#3c3c3c);border-radius:4px;background:var(--vscode-sideBar-background,#252526);color:var(--vscode-foreground,#ccc);cursor:pointer;font-size:12px}
.toolbar button:hover{background:var(--vscode-widget-border,#3c3c3c)}
.btn-danger{border-color:var(--vscode-errorForeground,#f44747)!important;color:var(--vscode-errorForeground,#f44747)!important;background:transparent}
.btn-danger:hover{background:var(--vscode-inputValidation-errorBackground,rgba(244,71,71,.12))!important}
.output-wrap{flex:1;overflow-y:auto;padding:8px 14px;background:var(--vscode-editor-background,#1e1e1e);scroll-behavior:smooth}
#output{font-family:var(--vscode-editor-font-family,'Cascadia Code','Consolas','Courier New',monospace);font-size:var(--vscode-editor-font-size,13px);line-height:var(--vscode-editor-line-height,1.5);white-space:pre-wrap;word-break:break-word;color:var(--vscode-terminal-foreground,var(--vscode-foreground,#ccc))}
#output:empty::after{content:'Waiting for output\\2026';color:var(--vscode-descriptionForeground,#888);font-style:italic}
.input-bar{display:flex;border-top:1px solid var(--vscode-widget-border,#3c3c3c);background:var(--vscode-sideBar-background,#252526);flex-shrink:0}
.input-bar input{flex:1;min-width:0;padding:8px 12px;border:none;background:transparent;color:var(--vscode-input-foreground,var(--vscode-foreground,#ccc));font:inherit;font-size:13px;outline:none}
.input-bar input::placeholder{color:var(--vscode-input-placeholderForeground,#888)}
.input-bar button{padding:8px 16px;border:none;background:var(--vscode-button-background,#0e639c);color:var(--vscode-button-foreground,#fff);cursor:pointer;font-size:12px;font-weight:600;flex-shrink:0}
.input-bar button:hover{background:var(--vscode-button-hoverBackground,#1177bb)}
.footer{background:var(--vscode-sideBar-background,#252526);border-top:1px solid var(--vscode-widget-border,#3c3c3c);padding:4px 14px;font-size:11px;color:var(--vscode-descriptionForeground,#888);flex-shrink:0;display:flex;align-items:center;gap:8px}
::-webkit-scrollbar{width:10px;height:10px}::-webkit-scrollbar-thumb{background:var(--vscode-scrollbarSlider-background,rgba(121,121,121,.4));border-radius:5px}::-webkit-scrollbar-thumb:hover{background:var(--vscode-scrollbarSlider-hoverBackground,rgba(100,100,100,.7))}::-webkit-scrollbar-track{background:transparent}
@media(max-width:350px){.header{padding:8px 10px}.header h2{font-size:13px}.output-wrap{padding:6px 10px}.input-bar input{padding:6px 8px;font-size:12px}.input-bar button{padding:6px 12px}.footer{padding:3px 10px;font-size:10px}.toolbar{gap:4px}.toolbar button{padding:4px 8px;font-size:11px}}
@media(min-width:600px){.header{padding:12px 20px}.output-wrap{padding:10px 20px}.input-bar input{padding:10px 16px}.footer{padding:5px 20px}}
@media(prefers-reduced-motion:reduce){.output-wrap{scroll-behavior:auto}.header-meta .status{transition:none}}
</style>`;

        return `<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
${styleBlock}
</head>
<body>
    <div class="header">
        <h2>${name}</h2>
        <div class="header-meta">
            <span>${role}</span>
            <span class="sep">&middot;</span>
            <span class="status status-${status}" id="status">${status}</span>
            <span class="sep">&middot;</span>
            <span id="elapsed">${elapsed}</span>
        </div>
        <div class="subtask">${subtask}</div>
        <div class="toolbar">
            <button class="btn-danger" data-action="stop">Stop</button>
            <button data-action="restart">Restart</button>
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
            statusEl.className = 'status status-' + msg.status;
            if (msg.elapsed) { elapsedEl.textContent = msg.elapsed; }
            if (msg.status === 'done' || msg.status === 'error' || msg.status === 'stopped') {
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

// Re-export for backward compatibility with tests that import { esc } from this module
export { escapeHtml as esc } from './html-utils';
