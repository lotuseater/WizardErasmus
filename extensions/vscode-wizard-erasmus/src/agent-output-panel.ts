import * as vscode from 'vscode';

import { AgentProcess, AgentProcessRegistry, AgentStatus } from './agent-process';
import { escapeHtml, resolveStyleUris, StyleUris } from './html-utils';
import type { TeamAppShellState } from './team-app-types';
import type { WizardShellClient } from './wizard-shell-client';
import { AgentInfo, getAgentId } from './team-model';

type AgentTerminalMode = 'local-live' | 'relay' | 'fixed-local';
type AgentTerminalTone = 'healthy' | 'watch' | 'attention' | 'idle';

export interface AgentTerminalSnapshot {
    agentId: string;
    title: string;
    role: string;
    subtask: string;
    mode: AgentTerminalMode;
    modeLabel: string;
    tone: AgentTerminalTone;
    status: string;
    statusDetail: string;
    provider: string;
    backend: string;
    cwd: string;
    launchCommand: string;
    traceVisible: boolean;
    traceLabel: string;
    output: string;
    lineCount: number;
    canSendInput: boolean;
    canStop: boolean;
    canRestart: boolean;
    canRefresh: boolean;
    canToggleTrace: boolean;
    relayHint: string;
    emptyText: string;
}

export interface AgentTerminalSession {
    key: string;
    snapshot: AgentTerminalSnapshot;
    onOutput?: vscode.Event<string>;
    onDidInvalidate?: vscode.Event<unknown>;
    sendInput?(text: string): Promise<void> | void;
    stop?(): Promise<void> | void;
    restart?(): Promise<void> | void;
    refresh?(): Promise<void> | void;
    toggleTrace?(enabled: boolean): Promise<void> | void;
    dispose?(): void;
}

type SharedSessionResolver = (state: TeamAppShellState) => Promise<AgentTerminalSession | undefined> | AgentTerminalSession | undefined;

interface PanelMessage {
    action?: string;
    text?: string;
    enabled?: boolean;
}

interface InspectSnapshot extends Record<string, unknown> {
    open: boolean;
    visible: boolean;
    agentId: string;
    title: string;
    mode: AgentTerminalMode | '';
    canSendInput: boolean;
    canStop: boolean;
    canRestart: boolean;
    canRefresh: boolean;
    canToggleTrace: boolean;
    traceVisible: boolean;
    outputLength: number;
    lineCount: number;
}

const STATUS_ICONS: Record<string, string> = {
    running: '\u25B6',
    reviewing: '\u25B6',
    working: '\u25B6',
    done: '\u2713',
    completed: '\u2713',
    error: '\u2717',
    failed: '\u2717',
    blocked: '\u2717',
    stopped: '\u25A0',
    starting: '\u23F3',
    assigned: '\u23F3',
    idle: '\u23F3',
};

let activePanel: AgentOutputPanel | undefined;

function lineCount(output: string): number {
    if (!output.trim()) {
        return 0;
    }
    return output.split(/\r?\n/).length;
}

function statusTone(status: string): AgentTerminalTone {
    const normalized = status.trim().toLowerCase();
    if (new Set(['error', 'failed', 'blocked', 'stopped']).has(normalized)) {
        return 'attention';
    }
    if (new Set(['waiting', 'reviewing', 'assigned', 'planning', 'starting']).has(normalized)) {
        return 'watch';
    }
    if (new Set(['running', 'working', 'done', 'completed']).has(normalized)) {
        return 'healthy';
    }
    return 'idle';
}

function traceLabel(visible: boolean): string {
    return visible ? 'Trace shown' : 'Trace filtered';
}

function terminalTitle(snapshot: AgentTerminalSnapshot): string {
    const icon = STATUS_ICONS[snapshot.status.trim().toLowerCase()] || '\u23F3';
    return `${icon} Agent Terminal: ${snapshot.title || snapshot.agentId || 'Unselected'}`;
}

function emptySnapshot(message = 'Select an agent terminal to inspect it here.'): AgentTerminalSnapshot {
    return {
        agentId: '',
        title: 'Agent Terminal',
        role: '',
        subtask: '',
        mode: 'relay',
        modeLabel: 'Unavailable',
        tone: 'idle',
        status: 'idle',
        statusDetail: '',
        provider: '',
        backend: '',
        cwd: '',
        launchCommand: '',
        traceVisible: false,
        traceLabel: traceLabel(false),
        output: '',
        lineCount: 0,
        canSendInput: false,
        canStop: false,
        canRestart: false,
        canRefresh: false,
        canToggleTrace: false,
        relayHint: '',
        emptyText: message,
    };
}

function buildFixedLocalSession(
    agent: AgentInfo,
    procRef: { current: AgentProcess },
    registry?: AgentProcessRegistry,
): AgentTerminalSession {
    const proc = procRef.current;
    const output = proc.output;
    const launchCommand = [proc.cli, ...proc.args].join(' ').trim();
    const snapshot: AgentTerminalSnapshot = {
        agentId: getAgentId(agent),
        title: agent.project_name || getAgentId(agent),
        role: agent.role || proc.role || 'worker',
        subtask: agent.subtask || proc.subtask || '',
        mode: 'fixed-local',
        modeLabel: 'Local live process',
        tone: statusTone(proc.status),
        status: proc.status,
        statusDetail: agent.state || '',
        provider: '',
        backend: 'local-process',
        cwd: proc.cwd,
        launchCommand,
        traceVisible: false,
        traceLabel: traceLabel(false),
        output,
        lineCount: proc.lineCount,
        canSendInput: proc.status === 'running',
        canStop: proc.status === 'running' || proc.status === 'starting',
        canRestart: Boolean(registry),
        canRefresh: true,
        canToggleTrace: false,
        relayHint: '',
        emptyText: 'Waiting for local agent output...',
    };

    return {
        key: `fixed:${snapshot.agentId}:${proc.startedAt}`,
        snapshot,
        onOutput: proc.onOutput,
        onDidInvalidate: proc.onStatusChange,
        sendInput(text: string) {
            proc.sendInput(text);
        },
        stop() {
            proc.kill();
        },
        refresh() {},
        restart() {
            if (!registry) {
                return;
            }
            procRef.current = registry.spawn(proc.id, {
                cli: proc.cli,
                args: [...proc.args],
                cwd: proc.cwd || agent.project_path || '.',
                role: proc.role,
                subtask: proc.subtask,
                closeStdinOnStart: proc.closeStdinOnStart,
            });
        },
    };
}

export class AgentOutputPanel implements vscode.Disposable {
    private readonly disposables: vscode.Disposable[] = [];
    private readonly sessionDisposables: vscode.Disposable[] = [];
    private readonly styleUris: StyleUris | undefined;

    private fixedResolver: (() => AgentTerminalSession) | undefined;
    private sharedClient: WizardShellClient | undefined;
    private sharedResolver: SharedSessionResolver | undefined;
    private sharedSubscription: vscode.Disposable | undefined;
    private currentSession: AgentTerminalSession | undefined;
    private currentSnapshot: AgentTerminalSnapshot = emptySnapshot();

    private constructor(
        private readonly panel: vscode.WebviewPanel,
        extensionUri?: vscode.Uri,
    ) {
        if (extensionUri) {
            this.styleUris = resolveStyleUris(panel.webview, extensionUri, 'agent-output.css');
        }
        panel.webview.html = this.renderHtml(this.currentSnapshot);

        this.disposables.push(
            panel.onDidDispose(() => {
                if (activePanel === this) {
                    activePanel = undefined;
                }
                this.dispose();
            }),
            panel.webview.onDidReceiveMessage((message) => {
                void this.handleMessage(message as PanelMessage);
            }),
        );
    }

    static open(
        context: vscode.ExtensionContext,
        agent: AgentInfo,
        proc: AgentProcess,
        registry?: AgentProcessRegistry,
    ): AgentOutputPanel {
        const procRef = { current: proc };
        const panel = AgentOutputPanel.ensurePanel(context, `Agent Terminal: ${agent.project_name || getAgentId(agent)}`);
        panel.bindFixedLocal(() => buildFixedLocalSession(agent, procRef, registry));
        return panel;
    }

    static openShared(
        context: vscode.ExtensionContext,
        client: WizardShellClient,
        resolver: SharedSessionResolver,
    ): AgentOutputPanel {
        const panel = AgentOutputPanel.ensurePanel(context, 'Agent Terminal');
        panel.bindShared(client, resolver);
        return panel;
    }

    static reveal(agentId?: string): boolean {
        if (!activePanel) {
            return false;
        }
        if (agentId && activePanel.currentSnapshot.agentId && activePanel.currentSnapshot.agentId !== agentId) {
            return false;
        }
        activePanel.panel.reveal(undefined, false);
        return true;
    }

    static inspect(): InspectSnapshot {
        if (!activePanel) {
            return {
                open: false,
                visible: false,
                agentId: '',
                title: '',
                mode: '',
                canSendInput: false,
                canStop: false,
                canRestart: false,
                canRefresh: false,
                canToggleTrace: false,
                traceVisible: false,
                outputLength: 0,
                lineCount: 0,
            };
        }
        return {
            open: true,
            visible: activePanel.panel.visible,
            agentId: activePanel.currentSnapshot.agentId,
            title: activePanel.currentSnapshot.title,
            mode: activePanel.currentSnapshot.mode,
            canSendInput: activePanel.currentSnapshot.canSendInput,
            canStop: activePanel.currentSnapshot.canStop,
            canRestart: activePanel.currentSnapshot.canRestart,
            canRefresh: activePanel.currentSnapshot.canRefresh,
            canToggleTrace: activePanel.currentSnapshot.canToggleTrace,
            traceVisible: activePanel.currentSnapshot.traceVisible,
            outputLength: activePanel.currentSnapshot.output.length,
            lineCount: activePanel.currentSnapshot.lineCount,
        };
    }

    private static ensurePanel(context: vscode.ExtensionContext, title: string): AgentOutputPanel {
        if (activePanel) {
            activePanel.panel.title = title;
            activePanel.panel.reveal(undefined, false);
            return activePanel;
        }

        const localResourceRoots = context.extensionUri
            ? [vscode.Uri.joinPath(context.extensionUri, 'media')]
            : [];

        const panel = vscode.window.createWebviewPanel(
            'wizard-erasmus.agentTerminal',
            title,
            { viewColumn: vscode.ViewColumn.Beside, preserveFocus: false },
            { enableScripts: true, retainContextWhenHidden: true, localResourceRoots },
        );
        activePanel = new AgentOutputPanel(panel, context.extensionUri);
        return activePanel;
    }

    private bindFixedLocal(resolver: () => AgentTerminalSession): void {
        this.clearSharedBinding();
        this.fixedResolver = resolver;
        void this.attachSession(resolver());
    }

    private bindShared(client: WizardShellClient, resolver: SharedSessionResolver): void {
        this.fixedResolver = undefined;
        this.sharedClient = client;
        this.sharedResolver = resolver;
        this.sharedSubscription?.dispose();
        this.sharedSubscription = client.onDidChangeState((state) => {
            void this.refreshShared(state);
        });
        void this.refreshShared(client.getState());
    }

    private async refreshShared(state: TeamAppShellState): Promise<void> {
        if (!this.sharedResolver) {
            return;
        }
        const session = await this.sharedResolver(state);
        await this.attachSession(session);
    }

    private clearSharedBinding(): void {
        this.fixedResolver = undefined;
        this.sharedSubscription?.dispose();
        this.sharedSubscription = undefined;
        this.sharedClient = undefined;
        this.sharedResolver = undefined;
    }

    private clearSessionBindings(): void {
        for (const disposable of this.sessionDisposables.splice(0)) {
            disposable.dispose();
        }
        this.currentSession?.dispose?.();
        this.currentSession = undefined;
    }

    private async attachSession(session: AgentTerminalSession | undefined): Promise<void> {
        const nextSession = session;
        const nextSnapshot = nextSession?.snapshot || emptySnapshot();

        if (!this.currentSession || !nextSession || this.currentSession.key !== nextSession.key) {
            this.clearSessionBindings();
            this.currentSession = nextSession;
            if (nextSession?.onOutput) {
                this.sessionDisposables.push(nextSession.onOutput((chunk) => {
                    void this.panel.webview.postMessage({ type: 'append', text: chunk });
                }));
            }
            if (nextSession?.onDidInvalidate) {
                this.sessionDisposables.push(nextSession.onDidInvalidate(() => {
                    if (this.sharedClient) {
                        void this.refreshShared(this.sharedClient.getState());
                    } else if (this.fixedResolver) {
                        void this.attachSession(this.fixedResolver());
                    } else if (this.currentSession) {
                        void this.attachSession(this.currentSession);
                    }
                }));
            }
        }

        this.currentSnapshot = {
            ...nextSnapshot,
            lineCount: nextSnapshot.lineCount || lineCount(nextSnapshot.output),
        };
        this.panel.title = terminalTitle(this.currentSnapshot);
        await this.panel.webview.postMessage({ type: 'snapshot', snapshot: this.currentSnapshot });
    }

    private async handleMessage(message: PanelMessage): Promise<void> {
        const action = typeof message.action === 'string' ? message.action : '';
        const session = this.currentSession;
        if (!session) {
            return;
        }

        switch (action) {
            case 'sendInput': {
                const text = typeof message.text === 'string' ? message.text.trim() : '';
                if (!text || !session.sendInput) {
                    return;
                }
                await session.sendInput(text);
                await this.panel.webview.postMessage({ type: 'echo', text: `> ${text}\n` });
                if (session.refresh) {
                    await session.refresh();
                }
                return;
            }
            case 'stop':
                if (session.stop) {
                    await session.stop();
                    await this.refreshAfterAction();
                }
                return;
            case 'restart':
                if (session.restart) {
                    await session.restart();
                    await this.refreshAfterAction();
                }
                return;
            case 'refresh':
                if (session.refresh) {
                    await session.refresh();
                    await this.refreshAfterAction();
                }
                return;
            case 'toggleTrace':
                if (session.toggleTrace && typeof message.enabled === 'boolean') {
                    await session.toggleTrace(message.enabled);
                    await this.refreshAfterAction();
                }
                return;
            case 'copyOutput':
                await vscode.env.clipboard.writeText(this.currentSnapshot.output);
                return;
            default:
                return;
        }
    }

    private async refreshAfterAction(): Promise<void> {
        if (this.sharedClient) {
            await this.refreshShared(this.sharedClient.getState());
        } else if (this.fixedResolver) {
            await this.attachSession(this.fixedResolver());
        } else if (this.currentSession) {
            await this.attachSession(this.currentSession);
        }
    }

    dispose(): void {
        this.clearSharedBinding();
        this.clearSessionBindings();
        for (const disposable of this.disposables.splice(0)) {
            disposable.dispose();
        }
    }

    private renderHtml(initialSnapshot: AgentTerminalSnapshot): string {
        const styleBlock = this.styleUris
            ? `<link rel="stylesheet" href="${this.styleUris.sharedCss}" />\n<link rel="stylesheet" href="${this.styleUris.panelCss}" />`
            : '';
        const nonce = String(Date.now());
        const initial = JSON.stringify(initialSnapshot)
            .replace(/</g, '\\u003c')
            .replace(/>/g, '\\u003e')
            .replace(/&/g, '\\u0026');

        return `<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
${styleBlock}
</head>
<body>
    <div class="header">
        <p class="eyebrow">Agent Terminal</p>
        <h2 id="title">${escapeHtml(initialSnapshot.title)}</h2>
        <div class="header-meta">
            <span id="mode-badge" class="terminal-badge">${escapeHtml(initialSnapshot.modeLabel)}</span>
            <span class="sep">&middot;</span>
            <span id="status" class="status">${escapeHtml(initialSnapshot.status)}</span>
            <span class="sep">&middot;</span>
            <span id="transport">${escapeHtml([initialSnapshot.provider, initialSnapshot.backend].filter(Boolean).join(' · '))}</span>
        </div>
        <div id="status-detail" class="subtask">${escapeHtml(initialSnapshot.statusDetail || initialSnapshot.subtask || '')}</div>
        <div id="relay-hint" class="relay-hint">${escapeHtml(initialSnapshot.relayHint)}</div>
        <div class="toolbar">
            <button id="copy-btn" data-action="copyOutput">Copy Output</button>
            <button id="refresh-btn" data-action="refresh">Refresh</button>
            <button id="trace-btn" data-action="toggleTrace" data-enabled="${initialSnapshot.traceVisible ? 'false' : 'true'}">${initialSnapshot.traceVisible ? 'Hide Low-Signal Trace' : 'Show Low-Signal Trace'}</button>
            <button id="restart-btn" data-action="restart">Restart</button>
            <button id="stop-btn" class="btn-danger" data-action="stop">Stop</button>
        </div>
    </div>
    <div class="terminal-meta-strip">
        <span id="trace-label" class="terminal-badge">${escapeHtml(initialSnapshot.traceLabel)}</span>
        <span id="cwd" class="meta-item">${escapeHtml(initialSnapshot.cwd)}</span>
        <span id="launch-command" class="meta-item">${escapeHtml(initialSnapshot.launchCommand)}</span>
    </div>
    <div class="output-wrap" id="output-wrap">
        <pre id="output">${escapeHtml(initialSnapshot.output)}</pre>
    </div>
    <div class="input-bar">
        <input type="text" id="user-input" placeholder="Type a message to this agent..." />
        <button id="send-btn" data-action="sendInput">Send</button>
    </div>
    <div class="footer">
        <span id="line-count">${initialSnapshot.lineCount} lines</span>
        <span class="sep">&middot;</span>
        <span id="mode-detail">${escapeHtml(initialSnapshot.modeLabel)}</span>
    </div>
<script nonce="${nonce}">
(function() {
    const vscode = acquireVsCodeApi();
    const outputEl = document.getElementById('output');
    const wrapEl = document.getElementById('output-wrap');
    const titleEl = document.getElementById('title');
    const modeBadgeEl = document.getElementById('mode-badge');
    const statusEl = document.getElementById('status');
    const transportEl = document.getElementById('transport');
    const detailEl = document.getElementById('status-detail');
    const relayHintEl = document.getElementById('relay-hint');
    const traceLabelEl = document.getElementById('trace-label');
    const cwdEl = document.getElementById('cwd');
    const launchCommandEl = document.getElementById('launch-command');
    const modeDetailEl = document.getElementById('mode-detail');
    const lineCountEl = document.getElementById('line-count');
    const inputEl = document.getElementById('user-input');
    const sendBtn = document.getElementById('send-btn');
    const stopBtn = document.getElementById('stop-btn');
    const restartBtn = document.getElementById('restart-btn');
    const refreshBtn = document.getElementById('refresh-btn');
    const traceBtn = document.getElementById('trace-btn');
    const initialSnapshot = ${initial};

    function scrollToBottom() {
        wrapEl.scrollTop = wrapEl.scrollHeight;
    }

    function lineCount(text) {
        if (!text || !text.trim()) {
            return 0;
        }
        return text.split(/\\r?\\n/).length;
    }

    function updateActionButton(button, enabled, hidden, label, nextEnabled) {
        if (!button) {
            return;
        }
        button.disabled = !enabled;
        button.hidden = Boolean(hidden);
        if (label) {
            button.textContent = label;
        }
        if (typeof nextEnabled === 'boolean') {
            button.dataset.enabled = nextEnabled ? 'true' : 'false';
        }
    }

    function applySnapshot(snapshot) {
        titleEl.textContent = snapshot.title || 'Agent Terminal';
        modeBadgeEl.textContent = snapshot.modeLabel || '';
        modeBadgeEl.className = 'terminal-badge terminal-mode-' + (snapshot.mode || 'relay');
        statusEl.textContent = snapshot.status || '';
        statusEl.className = 'status status-' + (snapshot.tone || 'idle');
        transportEl.textContent = [snapshot.provider, snapshot.backend].filter(Boolean).join(' · ');
        detailEl.textContent = snapshot.statusDetail || snapshot.subtask || '';
        relayHintEl.textContent = snapshot.relayHint || '';
        relayHintEl.hidden = !snapshot.relayHint;
        traceLabelEl.textContent = snapshot.traceLabel || '';
        cwdEl.textContent = snapshot.cwd ? 'cwd ' + snapshot.cwd : '';
        launchCommandEl.textContent = snapshot.launchCommand ? 'launch ' + snapshot.launchCommand : '';
        modeDetailEl.textContent = snapshot.modeLabel || '';
        outputEl.textContent = snapshot.output || '';
        lineCountEl.textContent = (snapshot.lineCount || lineCount(snapshot.output || '')) + ' lines';
        inputEl.disabled = !snapshot.canSendInput;
        inputEl.placeholder = snapshot.canSendInput
            ? ('Send input to ' + (snapshot.agentId || 'the selected agent') + '...')
            : (snapshot.emptyText || 'Input is unavailable for this terminal.');
        sendBtn.disabled = !snapshot.canSendInput;
        updateActionButton(stopBtn, snapshot.canStop, !snapshot.canStop);
        updateActionButton(restartBtn, snapshot.canRestart, !snapshot.canRestart);
        updateActionButton(refreshBtn, snapshot.canRefresh, !snapshot.canRefresh);
        updateActionButton(traceBtn, snapshot.canToggleTrace, !snapshot.canToggleTrace, snapshot.traceVisible ? 'Hide Low-Signal Trace' : 'Show Low-Signal Trace', !snapshot.traceVisible);
        scrollToBottom();
    }

    function sendInput() {
        const text = inputEl.value.trim();
        if (!text || inputEl.disabled) {
            return;
        }
        vscode.postMessage({ action: 'sendInput', text });
        inputEl.value = '';
    }

    window.addEventListener('message', (event) => {
        const msg = event.data;
        if (msg.type === 'append') {
            outputEl.textContent += msg.text;
            lineCountEl.textContent = lineCount(outputEl.textContent) + ' lines';
            scrollToBottom();
        } else if (msg.type === 'snapshot' && msg.snapshot) {
            applySnapshot(msg.snapshot);
        } else if (msg.type === 'echo') {
            outputEl.textContent += '\\n' + msg.text;
            lineCountEl.textContent = lineCount(outputEl.textContent) + ' lines';
            scrollToBottom();
        }
    });

    document.addEventListener('click', (event) => {
        const target = event.target.closest('[data-action]');
        if (!target) {
            return;
        }
        const action = target.getAttribute('data-action');
        if (action === 'toggleTrace') {
            vscode.postMessage({ action, enabled: target.dataset.enabled === 'true' });
            return;
        }
        vscode.postMessage({ action });
    });

    sendBtn.addEventListener('click', sendInput);
    inputEl.addEventListener('keydown', (event) => {
        if (event.key === 'Enter') {
            sendInput();
        }
    });

    applySnapshot(initialSnapshot);
})();
</script>
</body>
</html>`;
    }
}

// Re-export for backward compatibility with tests that import { esc } from this module
export { escapeHtml as esc } from './html-utils';
