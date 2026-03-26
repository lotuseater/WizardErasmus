import WebSocket from 'ws';
import * as vscode from 'vscode';

export interface ClaudeInstance {
    id: string;
    project_name: string;
    project_path: string;
    state: string;
    current_task: string;
    last_output: string;
    vscode_hwnd: number;
    created_at: number;
    last_checked: number;
}

export interface BridgeMessage {
    type: string;
    sequence?: number;
    // auth
    authenticated?: boolean;
    session_id?: string;
    server?: string;
    version?: string;
    // instance data
    instances?: ClaudeInstance[];
    instance?: ClaudeInstance;
    instance_id?: string;
    // text
    text?: string;
    sender?: string;
    timestamp?: number;
    // error
    code?: number;
    message?: string;
}

export type MessageHandler = (msg: BridgeMessage) => void;

const log = vscode.window.createOutputChannel('Wizard Erasmus');

export class WizardClient {
    private ws: WebSocket | null = null;
    private url = '';
    private psk = '';
    private handlers: MessageHandler[] = [];
    private reconnectTimer: NodeJS.Timeout | null = null;
    private _connected = false;
    private _authenticated = false;
    private sequence = 1;
    private connecting = false;

    get connected(): boolean { return this._connected; }
    get authenticated(): boolean { return this._authenticated; }

    onMessage(handler: MessageHandler) {
        this.handlers.push(handler);
    }

    connect(url: string, psk: string = '') {
        this.url = url;
        this.psk = psk;
        log.appendLine(`[connect] url=${url}`);
        this.doConnect();
    }

    disconnect() {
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

    // ── Instance management messages ─────────────────────────────────

    sendCreateInstance(projectPath: string, initialInstruction?: string): boolean {
        return this.sendMsg({
            type: 'create_instance',
            project_path: projectPath,
            initial_instruction: initialInstruction || ''
        });
    }

    sendInstruction(instanceId: string, instruction: string): boolean {
        return this.sendMsg({
            type: 'send_instruction',
            instance_id: instanceId,
            instruction: instruction
        });
    }

    sendStopInstance(instanceId: string): boolean {
        return this.sendMsg({
            type: 'stop_instance',
            instance_id: instanceId
        });
    }

    requestInstanceList(): boolean {
        return this.sendMsg({ type: 'request_instance_list' });
    }

    discoverInstances(): boolean {
        return this.sendMsg({ type: 'discover_instances' });
    }

    requestProjectList(): boolean {
        return this.sendMsg({ type: 'list_projects' });
    }

    sendTextMessage(text: string, instanceId?: string): boolean {
        return this.sendMsg({
            type: 'text_message',
            text: text,
            instance_id: instanceId || ''
        });
    }

    // ── Internal ─────────────────────────────────────────────────────

    private sendMsg(payload: Record<string, any>): boolean {
        if (!this.ws || this.ws.readyState !== WebSocket.OPEN) {
            log.appendLine(`[send] FAILED: not connected (type=${payload.type})`);
            return false;
        }
        payload.sequence = this.sequence++;
        this.ws.send(JSON.stringify(payload));
        return true;
    }

    private doConnect() {
        if (this.connecting) return;
        this.connecting = true;

        if (this.ws) {
            try { this.ws.close(); } catch {}
            this.ws = null;
        }

        try {
            const options: WebSocket.ClientOptions = {};
            if (this.psk) {
                options.headers = { 'X-MHP-Auth': this.psk };
            }

            this.ws = new WebSocket(this.url, options);

            this.ws.on('open', () => {
                this._connected = true;
                this.connecting = false;
                log.appendLine('[ws:open] Connected to bridge');
                vscode.window.setStatusBarMessage('$(wand) Wizard: Connected', 3000);
            });

            this.ws.on('message', (data: WebSocket.Data) => {
                try {
                    const msg = JSON.parse(data.toString()) as BridgeMessage;
                    this.handleMessage(msg);
                } catch (e: any) {
                    log.appendLine(`[ws:message] Parse error: ${e.message}`);
                }
            });

            this.ws.on('close', (code: number) => {
                this._connected = false;
                this._authenticated = false;
                this.connecting = false;
                this.ws = null;

                for (const handler of this.handlers) {
                    handler({ type: 'disconnected' });
                }

                if (this.reconnectTimer) clearTimeout(this.reconnectTimer);
                this.reconnectTimer = setTimeout(() => {
                    if (!this._connected && !this.connecting) {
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

    private handleMessage(msg: BridgeMessage) {
        if (msg.type === 'auth_status') {
            this._authenticated = msg.authenticated ?? false;
            if (this._authenticated) {
                vscode.window.setStatusBarMessage('$(wand) Wizard: Ready', 5000);
            }
        }

        for (const handler of this.handlers) {
            try {
                handler(msg);
            } catch (e: any) {
                log.appendLine(`[handler error] ${e.message}`);
            }
        }
    }
}
