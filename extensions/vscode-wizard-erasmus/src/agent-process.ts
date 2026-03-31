import { spawn, ChildProcess } from 'child_process';
import * as vscode from 'vscode';

// ── Types ───────────────────────────────────────────────────────────

export type AgentStatus = 'starting' | 'running' | 'done' | 'error';

export interface AgentProcessOptions {
    cli: string;
    args: string[];
    cwd: string;
    role: string;
    subtask: string;
}

// ── Ring buffer ─────────────────────────────────────────────────────

const MAX_OUTPUT_LINES = 10_000;

export class OutputBuffer {
    private lines: string[] = [];
    private partial = '';

    append(chunk: string): string[] {
        const text = this.partial + chunk;
        const parts = text.split(/\r?\n/);
        this.partial = parts.pop() ?? '';

        const newLines: string[] = [];
        for (const line of parts) {
            this.lines.push(line);
            newLines.push(line);
        }

        // Trim to max size
        if (this.lines.length > MAX_OUTPUT_LINES) {
            this.lines = this.lines.slice(-MAX_OUTPUT_LINES);
        }

        return newLines;
    }

    flush(): string[] {
        if (this.partial) {
            this.lines.push(this.partial);
            const flushed = [this.partial];
            this.partial = '';
            return flushed;
        }
        return [];
    }

    getAll(): string[] {
        return [...this.lines, ...(this.partial ? [this.partial] : [])];
    }

    getText(): string {
        return this.getAll().join('\n');
    }

    lineCount(): number {
        return this.lines.length + (this.partial ? 1 : 0);
    }
}

// ── AgentProcess ────────────────────────────────────────────────────

export class AgentProcess implements vscode.Disposable {
    readonly id: string;
    readonly role: string;
    readonly subtask: string;
    readonly cli: string;
    readonly startedAt = Date.now();

    private _status: AgentStatus = 'starting';
    private _exitCode: number | null = null;
    private child: ChildProcess | null = null;
    private readonly buffer = new OutputBuffer();

    private readonly _onOutput = new vscode.EventEmitter<string>();
    readonly onOutput = this._onOutput.event;

    private readonly _onStatusChange = new vscode.EventEmitter<AgentStatus>();
    readonly onStatusChange = this._onStatusChange.event;

    constructor(id: string, options: AgentProcessOptions) {
        this.id = id;
        this.role = options.role;
        this.subtask = options.subtask;
        this.cli = options.cli;

        this.doSpawn(options);
    }

    get status(): AgentStatus { return this._status; }
    get exitCode(): number | null { return this._exitCode; }
    get output(): string { return this.buffer.getText(); }
    get lineCount(): number { return this.buffer.lineCount(); }

    getOutputLines(): string[] {
        return this.buffer.getAll();
    }

    /** Send text to the agent's stdin (for follow-up questions). */
    sendInput(text: string): void {
        if (this.child?.stdin?.writable) {
            this.child.stdin.write(text + '\n');
        }
    }

    kill(): void {
        if (this.child && !this.child.killed) {
            this.child.kill();
        }
    }

    dispose(): void {
        this.kill();
        this._onOutput.dispose();
        this._onStatusChange.dispose();
    }

    // ── Private ─────────────────────────────────────────────────────

    private doSpawn(options: AgentProcessOptions): void {
        try {
            // On Windows, npm-installed CLIs are .cmd stubs that need shell: true.
            // The prompt is piped via stdin to avoid shell quoting issues.
            // args[0] should be '-p' (print mode), args[1] is the prompt text.
            const prompt = options.args.length >= 2 ? options.args[1] : undefined;
            const cliArgs = prompt ? ['-p'] : options.args;

            this.child = spawn(options.cli, cliArgs, {
                cwd: options.cwd,
                stdio: ['pipe', 'pipe', 'pipe'],
                windowsHide: true,
                shell: true,
                env: { ...process.env, FORCE_COLOR: '0' },
            });

            this.setStatus('running');

            // Pipe the prompt to stdin and close it so claude reads it
            if (prompt && this.child.stdin) {
                this.child.stdin.write(prompt + '\n');
                this.child.stdin.end();
            }

            this.child.stdout?.on('data', (chunk: Buffer) => {
                this.handleChunk(chunk.toString('utf8'));
            });

            this.child.stderr?.on('data', (chunk: Buffer) => {
                // Ignore the "no stdin data" warning from claude
                const text = chunk.toString('utf8');
                if (!text.includes('no stdin data received')) {
                    this.handleChunk(text);
                }
            });

            this.child.on('error', (err) => {
                this.handleChunk(`\n[Process error: ${err.message}]\n`);
                this.setStatus('error');
            });

            this.child.on('close', (code) => {
                this._exitCode = code;
                const flushed = this.buffer.flush();
                if (flushed.length > 0) {
                    this._onOutput.fire(flushed.join('\n'));
                }
                this.setStatus(code === 0 ? 'done' : 'error');
            });
        } catch (err) {
            const msg = err instanceof Error ? err.message : String(err);
            this.handleChunk(`[Failed to start ${options.cli}: ${msg}]\n`);
            this.setStatus('error');
        }
    }

    private handleChunk(text: string): void {
        const newLines = this.buffer.append(text);
        if (newLines.length > 0) {
            this._onOutput.fire(newLines.join('\n') + '\n');
        }
    }

    private setStatus(status: AgentStatus): void {
        if (this._status === status) { return; }
        this._status = status;
        this._onStatusChange.fire(status);
    }
}

// ── Registry ────────────────────────────────────────────────────────

export class AgentProcessRegistry implements vscode.Disposable {
    private readonly processes = new Map<string, AgentProcess>();

    spawn(id: string, options: AgentProcessOptions): AgentProcess {
        // Kill existing process with same ID
        const existing = this.processes.get(id);
        if (existing) {
            existing.dispose();
        }

        const proc = new AgentProcess(id, options);
        this.processes.set(id, proc);
        return proc;
    }

    get(id: string): AgentProcess | undefined {
        return this.processes.get(id);
    }

    getAll(): AgentProcess[] {
        return [...this.processes.values()];
    }

    killAll(): void {
        for (const proc of this.processes.values()) {
            proc.kill();
        }
    }

    dispose(): void {
        for (const proc of this.processes.values()) {
            proc.dispose();
        }
        this.processes.clear();
    }
}
