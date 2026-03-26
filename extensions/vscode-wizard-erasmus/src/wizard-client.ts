import WebSocket from 'ws';
import * as vscode from 'vscode';

export interface WizardMessage {
    type: string;
    text?: string;
    sender?: string;
    timestamp?: number;
    sequence?: number;
    tool_name?: string;
    target?: string;
    verdict?: string;
    result?: string;
    success?: boolean;
    authenticated?: boolean;
    session_id?: string;
    error?: string;
    code?: number;
    message?: string;
}

export type MessageHandler = (msg: WizardMessage) => void;

// Output channel for debugging
const log = vscode.window.createOutputChannel('Wizard Erasmus');

export class WizardClient {
    private ws: WebSocket | null = null;
    private url = '';
    private psk = '';
    private handlers: MessageHandler[] = [];
    private reconnectTimer: NodeJS.Timeout | null = null;
    private _connected = false;
    private _authenticated = false;
    private _sessionId = '';
    private sequence = 1;
    private connecting = false;

    get connected(): boolean { return this._connected; }
    get authenticated(): boolean { return this._authenticated; }
    get sessionId(): string { return this._sessionId; }

    onMessage(handler: MessageHandler) {
        this.handlers.push(handler);
    }

    connect(url: string, psk: string = '') {
        this.url = url;
        this.psk = psk;
        log.appendLine(`[connect] url=${url} psk=${psk ? 'set(' + psk.length + ' chars)' : 'none'}`);
        this.doConnect();
    }

    disconnect() {
        log.appendLine('[disconnect] Closing');
        if (this.reconnectTimer) {
            clearTimeout(this.reconnectTimer);
            this.reconnectTimer = null;
        }
        if (this.ws) {
            try { this.ws.close(); } catch {}
            this.ws = null;
        }
        this._connected = false;
        this._authenticated = false;
        this.connecting = false;
    }

    sendText(text: string): boolean {
        log.appendLine(`[sendText] connected=${this._connected} readyState=${this.ws?.readyState} text="${text.substring(0, 50)}"`);

        if (!this.ws || this.ws.readyState !== WebSocket.OPEN) {
            log.appendLine('[sendText] FAILED: WebSocket not open');
            return false;
        }

        const msg = {
            type: 'text',
            text: text,
            sequence: this.sequence++
        };
        const json = JSON.stringify(msg);
        log.appendLine(`[sendText] Sending ${json.length} bytes`);
        this.ws.send(json);
        return true;
    }

    // Execute a tool directly (no Claude round-trip)
    callTool(tool: string, input: Record<string, any> = {}): boolean {
        log.appendLine(`[callTool] ${tool} input=${JSON.stringify(input).substring(0, 80)}`);

        if (!this.ws || this.ws.readyState !== WebSocket.OPEN) {
            return false;
        }

        const msg = {
            type: 'tool_call',
            tool: tool,
            input: input,
            sequence: this.sequence++
        };
        this.ws.send(JSON.stringify(msg));
        return true;
    }

    private doConnect() {
        if (this.connecting) {
            log.appendLine('[doConnect] Already connecting, skip');
            return;
        }
        this.connecting = true;

        // Close any existing connection
        if (this.ws) {
            try { this.ws.close(); } catch {}
            this.ws = null;
        }

        try {
            const options: WebSocket.ClientOptions = {};
            if (this.psk) {
                options.headers = { 'X-MHP-Auth': this.psk };
            }

            log.appendLine(`[doConnect] Opening WebSocket to ${this.url}`);
            this.ws = new WebSocket(this.url, options);

            this.ws.on('open', () => {
                this._connected = true;
                this.connecting = false;
                log.appendLine('[ws:open] Connected!');
                vscode.window.setStatusBarMessage('$(wand) Wizard Erasmus: Connected', 3000);
            });

            this.ws.on('message', (data: WebSocket.Data) => {
                try {
                    const raw = data.toString();
                    log.appendLine(`[ws:message] ${raw.substring(0, 200)}`);
                    const msg = JSON.parse(raw) as WizardMessage;
                    this.handleMessage(msg);
                } catch (e: any) {
                    log.appendLine(`[ws:message] Parse error: ${e.message}`);
                }
            });

            this.ws.on('close', (code: number) => {
                log.appendLine(`[ws:close] code=${code}`);
                this._connected = false;
                this._authenticated = false;
                this.connecting = false;
                this.ws = null;

                // Notify handlers about disconnect
                for (const handler of this.handlers) {
                    handler({ type: 'disconnected' });
                }

                // Auto-reconnect after 5 seconds
                if (this.reconnectTimer) clearTimeout(this.reconnectTimer);
                this.reconnectTimer = setTimeout(() => {
                    if (!this._connected && !this.connecting) {
                        log.appendLine('[reconnect] Attempting reconnect...');
                        this.doConnect();
                    }
                }, 5000);
            });

            this.ws.on('error', (err: Error) => {
                log.appendLine(`[ws:error] ${err.message}`);
                this.connecting = false;
            });

        } catch (e: any) {
            log.appendLine(`[doConnect] Exception: ${e.message}`);
            this.connecting = false;
        }
    }

    private handleMessage(msg: WizardMessage) {
        if (msg.type === 'auth_status') {
            this._authenticated = msg.authenticated ?? false;
            this._sessionId = msg.session_id ?? '';
            log.appendLine(`[auth] authenticated=${this._authenticated} session=${this._sessionId}`);
            if (this._authenticated) {
                vscode.window.setStatusBarMessage('$(wand) Wizard Erasmus: Ready', 5000);
            }
        }

        // Forward to all handlers
        for (const handler of this.handlers) {
            try {
                handler(msg);
            } catch (e: any) {
                log.appendLine(`[handler error] ${e.message}`);
            }
        }
    }
}
