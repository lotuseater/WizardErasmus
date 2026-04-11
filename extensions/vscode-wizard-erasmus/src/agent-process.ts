import { spawn, ChildProcess } from 'child_process';
import * as vscode from 'vscode';

// ── Types ───────────────────────────────────────────────────────────

export type AgentStatus = 'starting' | 'running' | 'done' | 'error' | 'stopped';
export type AgentStopReason = 'manual' | 'dispose' | 'replace';

export interface AgentProcessOptions {
    cli: string;
    args: string[];
    cwd: string;
    role: string;
    subtask: string;
    closeStdinOnStart?: boolean;
}

function shouldUseShellForCli(cli: string): boolean {
    if (process.platform !== 'win32') {
        return false;
    }

    const normalized = cli.trim().toLowerCase();
    if (!normalized) {
        return true;
    }

    return normalized.endsWith('.cmd') || normalized.endsWith('.bat') || !normalized.includes('.');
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
    readonly args: string[];
    readonly cwd: string;
    readonly closeStdinOnStart: boolean;
    readonly startedAt = Date.now();

    private _status: AgentStatus = 'starting';
    private _exitCode: number | null = null;
    private child: ChildProcess | null = null;
    private readonly buffer = new OutputBuffer();
    private stopReason: AgentStopReason | undefined;

    private readonly _onOutput = new vscode.EventEmitter<string>();
    readonly onOutput = this._onOutput.event;

    private readonly _onStatusChange = new vscode.EventEmitter<AgentStatus>();
    readonly onStatusChange = this._onStatusChange.event;

    constructor(id: string, options: AgentProcessOptions) {
        this.id = id;
        this.role = options.role;
        this.subtask = options.subtask;
        this.cli = options.cli;
        this.args = [...options.args];
        this.cwd = options.cwd;
        this.closeStdinOnStart = options.closeStdinOnStart === true;

        this.doSpawn(options);
    }

    get status(): AgentStatus { return this._status; }
    get exitCode(): number | null { return this._exitCode; }
    get output(): string { return this.buffer.getText(); }
    get lineCount(): number { return this.buffer.lineCount(); }
    get requestedStopReason(): AgentStopReason | undefined { return this.stopReason; }

    getOutputLines(): string[] {
        return this.buffer.getAll();
    }

    /** Send text to the agent's stdin (for follow-up questions). */
    sendInput(text: string): void {
        this.writeToStdin(text, false);
    }

    kill(reason: AgentStopReason = 'manual'): void {
        this.stopReason = this.stopReason || reason;
        if (this.child && !this.child.killed) {
            this.child.kill();
        }
    }

    dispose(reason: AgentStopReason = 'dispose'): void {
        this.kill(reason);
        this._onOutput.dispose();
        this._onStatusChange.dispose();
    }

    // ── Private ─────────────────────────────────────────────────────

    private doSpawn(options: AgentProcessOptions): void {
        try {
            // Keep argv intact on Unix-like systems so prompts are not re-parsed by a shell.
            // On Windows, npm-installed CLIs are often .cmd wrappers, so we still need the shell.
            const stdinMode = this.closeStdinOnStart ? 'ignore' : 'pipe';
            this.child = spawn(options.cli, options.args, {
                cwd: options.cwd,
                stdio: [stdinMode, 'pipe', 'pipe'],
                windowsHide: true,
                shell: shouldUseShellForCli(options.cli),
                env: { ...process.env, FORCE_COLOR: '0' },
            });
            this.installStdinGuard();

            this.setStatus('running');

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
                if (this.stopReason) {
                    this.setStatus('stopped');
                } else {
                    this.setStatus(code === 0 ? 'done' : 'error');
                }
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

    private installStdinGuard(): void {
        this.child?.stdin?.on('error', (error: NodeJS.ErrnoException) => {
            if (this.isIgnorableStdinError(error)) {
                return;
            }
            this.handleChunk(`\n[stdin error: ${error.message}]\n`);
            this.setStatus('error');
        });
    }

    private writeToStdin(text: string, closeAfterWrite: boolean): void {
        const stdin = this.child?.stdin;
        if (!stdin || !stdin.writable || stdin.destroyed || stdin.writableEnded) {
            return;
        }
        try {
            stdin.write(text + '\n');
            if (closeAfterWrite) {
                stdin.end();
            }
        } catch (error) {
            if (!this.isIgnorableStdinError(error)) {
                throw error;
            }
        }
    }

    private isIgnorableStdinError(error: unknown): boolean {
        const err = error as NodeJS.ErrnoException | undefined;
        const message = err?.message || String(error);
        return err?.code === 'EPIPE'
            || message.includes('EPIPE')
            || message.includes('write after end')
            || message.includes('stream is closed');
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
            existing.dispose('replace');
        }

        const proc = new AgentProcess(id, options);
        this.processes.set(id, proc);
        const sub = proc.onStatusChange((status) => {
            if (status !== 'done' && status !== 'error' && status !== 'stopped') {
                return;
            }
            sub.dispose();
            if (this.processes.get(id) === proc) {
                this.processes.delete(id);
            }
        });
        return proc;
    }

    get(id: string): AgentProcess | undefined {
        return this.processes.get(id);
    }

    getAll(): AgentProcess[] {
        return [...this.processes.values()];
    }

    killAll(): void {
        const procs = [...this.processes.values()];
        this.processes.clear();
        for (const proc of procs) {
            proc.kill('manual');
        }
    }

    dispose(): void {
        const procs = [...this.processes.values()];
        this.processes.clear();
        for (const proc of procs) {
            proc.dispose('dispose');
        }
    }
}
