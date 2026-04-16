import assert from 'node:assert/strict';
import { EventEmitter } from 'node:events';
import { describe, it } from 'node:test';

const moduleCtor = require('module') as { _load: (...args: unknown[]) => unknown };
const moduleLoad = moduleCtor._load.bind(moduleCtor);

class FakeEventEmitter<T> {
    private listeners: Array<(e: T) => void> = [];
    readonly event = (listener: (e: T) => void) => {
        this.listeners.push(listener);
        return { dispose: () => {} };
    };
    fire(data: T): void {
        for (const l of this.listeners) { l(data); }
    }
    dispose(): void { this.listeners = []; }
}

function loadWithMockVscode(overrides: { spawn?: (...args: unknown[]) => unknown } = {}) {
    moduleCtor._load = function patchedLoad(request: unknown, parent: unknown, isMain: unknown) {
        if (request === 'vscode') {
            return { EventEmitter: FakeEventEmitter };
        }
        if (request === 'child_process' && overrides.spawn) {
            return { spawn: overrides.spawn };
        }
        return moduleLoad(request, parent, isMain);
    };

    for (const key of Object.keys(require.cache)) {
        if (key.includes('agent-process')) {
            delete require.cache[key];
        }
    }

    return require('../src/agent-process') as typeof import('../src/agent-process');
}

describe('OutputBuffer', () => {
    it('appends lines from a single chunk', () => {
        const { OutputBuffer } = loadWithMockVscode();
        const buf = new OutputBuffer();
        const newLines = buf.append('hello\nworld\n');
        assert.deepEqual(newLines, ['hello', 'world']);
        assert.equal(buf.getText(), 'hello\nworld');
        assert.equal(buf.lineCount(), 2);
    });

    it('handles partial lines across chunks', () => {
        const { OutputBuffer } = loadWithMockVscode();
        const buf = new OutputBuffer();
        buf.append('hel');
        buf.append('lo\nwor');
        const newLines = buf.append('ld\n');
        assert.deepEqual(newLines, ['world']);
        assert.equal(buf.getText(), 'hello\nworld');
    });

    it('flushes the partial line', () => {
        const { OutputBuffer } = loadWithMockVscode();
        const buf = new OutputBuffer();
        buf.append('hello\npartial');
        assert.equal(buf.lineCount(), 2); // 1 full line + 1 partial
        const flushed = buf.flush();
        assert.deepEqual(flushed, ['partial']);
        assert.equal(buf.lineCount(), 2); // now 2 committed lines
    });

    it('flush with no partial returns empty', () => {
        const { OutputBuffer } = loadWithMockVscode();
        const buf = new OutputBuffer();
        buf.append('hello\n');
        const flushed = buf.flush();
        assert.deepEqual(flushed, []);
    });

    it('trims to MAX_OUTPUT_LINES (10000)', () => {
        const { OutputBuffer } = loadWithMockVscode();
        const buf = new OutputBuffer();
        const lines = Array.from({ length: 10500 }, (_, i) => `line-${i}`).join('\n') + '\n';
        buf.append(lines);
        assert.equal(buf.lineCount(), 10000);
        const all = buf.getAll();
        assert.equal(all[all.length - 1], 'line-10499');
        assert.equal(all[0], 'line-500');
    });

    it('handles \\r\\n line endings', () => {
        const { OutputBuffer } = loadWithMockVscode();
        const buf = new OutputBuffer();
        const newLines = buf.append('line1\r\nline2\r\n');
        assert.deepEqual(newLines, ['line1', 'line2']);
    });

    it('getAll includes partial line', () => {
        const { OutputBuffer } = loadWithMockVscode();
        const buf = new OutputBuffer();
        buf.append('full\npartial');
        assert.deepEqual(buf.getAll(), ['full', 'partial']);
    });

    it('getText joins all lines including partial', () => {
        const { OutputBuffer } = loadWithMockVscode();
        const buf = new OutputBuffer();
        buf.append('a\nb\nc');
        assert.equal(buf.getText(), 'a\nb\nc');
    });

    it('starts empty', () => {
        const { OutputBuffer } = loadWithMockVscode();
        const buf = new OutputBuffer();
        assert.equal(buf.getText(), '');
        assert.equal(buf.lineCount(), 0);
        assert.deepEqual(buf.getAll(), []);
    });

    it('handles empty string append', () => {
        const { OutputBuffer } = loadWithMockVscode();
        const buf = new OutputBuffer();
        const newLines = buf.append('');
        assert.deepEqual(newLines, []);
        assert.equal(buf.lineCount(), 0);
    });

    it('handles chunk that is just a newline', () => {
        const { OutputBuffer } = loadWithMockVscode();
        const buf = new OutputBuffer();
        buf.append('hello');
        const newLines = buf.append('\n');
        assert.deepEqual(newLines, ['hello']);
        assert.equal(buf.lineCount(), 1);
    });
});

describe('AgentProcessRegistry', () => {
    it('tracks and retrieves processes by id', () => {
        const { AgentProcessRegistry } = loadWithMockVscode();
        const registry = new AgentProcessRegistry();
        assert.equal(registry.get('nonexistent'), undefined);
        assert.deepEqual(registry.getAll(), []);
        registry.dispose();
    });

    it('spawn creates and tracks a process', () => {
        class FakeWritable extends EventEmitter {
            writable = true;
            destroyed = false;
            writableEnded = false;
            write() { return true; }
            end() { this.writableEnded = true; }
        }
        class FakeReadable extends EventEmitter {}
        class FakeChildProcess extends EventEmitter {
            stdin = new FakeWritable();
            stdout = new FakeReadable();
            stderr = new FakeReadable();
            killed = false;
            kill() {
                this.killed = true;
                return true;
            }
        }

        const { AgentProcessRegistry } = loadWithMockVscode({
            spawn: () => new FakeChildProcess(),
        });
        const registry = new AgentProcessRegistry();
        const proc = registry.spawn('test-1', {
            cli: 'echo', args: ['-p', 'hello'], cwd: '.', role: 'worker', subtask: 'test',
        });
        assert.equal(proc.id, 'test-1');
        assert.equal(proc.role, 'worker');
        assert.equal(proc.subtask, 'test');
        assert.equal(proc.cli, 'echo');
        assert.ok(registry.get('test-1'));
        assert.equal(registry.getAll().length, 1);
        registry.dispose();
    });

    it('spawn replaces existing process with same id', () => {
        class FakeWritable extends EventEmitter {
            writable = true;
            destroyed = false;
            writableEnded = false;
            write() { return true; }
            end() { this.writableEnded = true; }
        }
        class FakeReadable extends EventEmitter {}
        class FakeChildProcess extends EventEmitter {
            stdin = new FakeWritable();
            stdout = new FakeReadable();
            stderr = new FakeReadable();
            killed = false;
            kill() {
                this.killed = true;
                return true;
            }
        }

        const { AgentProcessRegistry } = loadWithMockVscode({
            spawn: () => new FakeChildProcess(),
        });
        const registry = new AgentProcessRegistry();
        const first = registry.spawn('dup', {
            cli: 'echo', args: [], cwd: '.', role: 'worker', subtask: 'first',
        });
        const second = registry.spawn('dup', {
            cli: 'echo', args: [], cwd: '.', role: 'worker', subtask: 'second',
        });
        assert.notEqual(first, second);
        assert.equal(registry.get('dup')?.subtask, 'second');
        assert.equal(registry.getAll().length, 1);
        registry.dispose();
    });

    it('killAll removes tracked processes immediately', () => {
        class FakeWritable extends EventEmitter {
            writable = true;
            destroyed = false;
            writableEnded = false;
            write() { return true; }
            end() { this.writableEnded = true; }
        }
        class FakeReadable extends EventEmitter {}
        class FakeChildProcess extends EventEmitter {
            stdin = new FakeWritable();
            stdout = new FakeReadable();
            stderr = new FakeReadable();
            killed = false;
            kill() {
                this.killed = true;
                return true;
            }
        }

        const { AgentProcessRegistry } = loadWithMockVscode({
            spawn: () => new FakeChildProcess(),
        });
        const registry = new AgentProcessRegistry();
        registry.spawn('a', { cli: 'echo', args: [], cwd: '.', role: 'worker', subtask: 'a' });
        registry.spawn('b', { cli: 'echo', args: [], cwd: '.', role: 'worker', subtask: 'b' });
        registry.killAll();
        assert.equal(registry.getAll().length, 0);
        assert.equal(registry.get('a'), undefined);
        assert.equal(registry.get('b'), undefined);
        registry.dispose();
    });

    it('dispose clears all tracked processes', () => {
        const { AgentProcessRegistry } = loadWithMockVscode();
        const registry = new AgentProcessRegistry();
        registry.spawn('x', { cli: 'echo', args: [], cwd: '.', role: 'worker', subtask: 'x' });
        registry.dispose();
        assert.deepEqual(registry.getAll(), []);
        assert.equal(registry.get('x'), undefined);
    });
});

describe('AgentProcess properties', () => {
    it('exposes status, output, and line count', () => {
        const { AgentProcessRegistry } = loadWithMockVscode();
        const registry = new AgentProcessRegistry();
        const proc = registry.spawn('test-props', {
            cli: 'echo', args: ['-p', 'hello'], cwd: '.', role: 'reviewer', subtask: 'review code',
        });
        assert.equal(proc.role, 'reviewer');
        assert.equal(proc.subtask, 'review code');
        assert.deepEqual(proc.args, ['-p', 'hello']);
        assert.equal(proc.cwd, '.');
        assert.equal(typeof proc.startedAt, 'number');
        assert.ok(proc.startedAt > 0);
        assert.equal(typeof proc.output, 'string');
        assert.equal(typeof proc.lineCount, 'number');
        assert.ok(Array.isArray(proc.getOutputLines()));
        registry.dispose();
    });

    it('passes launcher-specific args through to the child process unchanged on Unix-like hosts', () => {
        const spawnCalls: Array<{ cli: string; args: string[]; shell: boolean | string | undefined }> = [];

        class FakeWritable extends EventEmitter {
            writable = true;
            destroyed = false;
            writableEnded = false;
            write() { return true; }
            end() { this.writableEnded = true; }
        }

        class FakeReadable extends EventEmitter {}
        class FakeChildProcess extends EventEmitter {
            stdin = new FakeWritable();
            stdout = new FakeReadable();
            stderr = new FakeReadable();
            killed = false;
            kill() {
                this.killed = true;
                return true;
            }
        }

        const originalPlatform = process.platform;
        Object.defineProperty(process, 'platform', { value: 'linux', configurable: true });
        try {
            const { AgentProcessRegistry } = loadWithMockVscode({
                spawn: (...spawnArgs: unknown[]) => {
                    const cli = String(spawnArgs[0]);
                    const args = Array.isArray(spawnArgs[1]) ? spawnArgs[1].map((value) => String(value)) : [];
                    const options = spawnArgs[2] as { shell?: boolean | string } | undefined;
                    spawnCalls.push({ cli, args, shell: options?.shell });
                    return new FakeChildProcess();
                },
            });
            const registry = new AgentProcessRegistry();
            registry.spawn('codex-worker', {
                cli: 'codex',
                args: ['--model', 'gpt-5.4', '-c', 'model_reasoning_effort=\"xhigh\"', 'Ship it'],
                cwd: '.',
                role: 'worker',
                subtask: 'Ship it',
            });

            assert.deepEqual(spawnCalls, [{
                cli: 'codex',
                args: ['--model', 'gpt-5.4', '-c', 'model_reasoning_effort=\"xhigh\"', 'Ship it'],
                shell: false,
            }]);
            registry.dispose();
        } finally {
            Object.defineProperty(process, 'platform', { value: originalPlatform, configurable: true });
        }
    });

    it('keeps shell launching for Windows CLI wrappers', () => {
        const spawnCalls: Array<{ cli: string; args: string[]; shell: boolean | string | undefined }> = [];

        class FakeWritable extends EventEmitter {
            writable = true;
            destroyed = false;
            writableEnded = false;
            write() { return true; }
            end() { this.writableEnded = true; }
        }

        class FakeReadable extends EventEmitter {}
        class FakeChildProcess extends EventEmitter {
            stdin = new FakeWritable();
            stdout = new FakeReadable();
            stderr = new FakeReadable();
            killed = false;
            kill() {
                this.killed = true;
                return true;
            }
        }

        const originalPlatform = process.platform;
        Object.defineProperty(process, 'platform', { value: 'win32', configurable: true });
        try {
            const { AgentProcessRegistry } = loadWithMockVscode({
                spawn: (...spawnArgs: unknown[]) => {
                    const cli = String(spawnArgs[0]);
                    const args = Array.isArray(spawnArgs[1]) ? spawnArgs[1].map((value) => String(value)) : [];
                    const options = spawnArgs[2] as { shell?: boolean | string } | undefined;
                    spawnCalls.push({ cli, args, shell: options?.shell });
                    return new FakeChildProcess();
                },
            });
            const registry = new AgentProcessRegistry();
            registry.spawn('codex-worker-win', {
                cli: 'codex',
                args: ['exec', '--model', 'gpt-5.4', '[testing] task'],
                cwd: '.',
                role: 'worker',
                subtask: '[testing] task',
            });

            assert.deepEqual(spawnCalls, [{
                cli: 'codex',
                args: ['exec', '--model', 'gpt-5.4', '[testing] task'],
                shell: true,
            }]);
            registry.dispose();
        } finally {
            Object.defineProperty(process, 'platform', { value: originalPlatform, configurable: true });
        }
    });

    it('closes stdin immediately for one-shot launches', () => {
        const spawnCalls: Array<{ stdio: unknown }> = [];

        class FakeWritable extends EventEmitter {
            writable = true;
            destroyed = false;
            writableEnded = false;
            write() { return true; }
            end() { this.writableEnded = true; }
        }

        class FakeReadable extends EventEmitter {}
        class FakeChildProcess extends EventEmitter {
            stdin = new FakeWritable();
            stdout = new FakeReadable();
            stderr = new FakeReadable();
            killed = false;
            kill() {
                this.killed = true;
                return true;
            }
        }

        const child = new FakeChildProcess();
        const { AgentProcessRegistry } = loadWithMockVscode({
            spawn: (...spawnArgs: unknown[]) => {
                const options = spawnArgs[2] as { stdio?: unknown } | undefined;
                spawnCalls.push({ stdio: options?.stdio });
                return child;
            },
        });
        const registry = new AgentProcessRegistry();
        const proc = registry.spawn('codex-one-shot', {
            cli: 'codex',
            args: ['exec', 'Inspect the repo briefly and stop.'],
            cwd: '.',
            role: 'worker',
            subtask: 'Inspect',
            closeStdinOnStart: true,
        });

        assert.equal(proc.closeStdinOnStart, true);
        assert.deepEqual(spawnCalls, [{ stdio: ['ignore', 'pipe', 'pipe'] }]);
        registry.dispose();
    });

    it('ignores EPIPE from stdin when a running CLI rejects a follow-up write', async () => {
        class FakeWritable extends EventEmitter {
            writable = true;
            destroyed = false;
            writableEnded = false;

            write() {
                queueMicrotask(() => {
                    const error = new Error('write EPIPE') as NodeJS.ErrnoException;
                    error.code = 'EPIPE';
                    this.emit('error', error);
                });
                return true;
            }

            end() {
                this.writableEnded = true;
            }
        }

        class FakeReadable extends EventEmitter {}
        class FakeChildProcess extends EventEmitter {
            stdin = new FakeWritable();
            stdout = new FakeReadable();
            stderr = new FakeReadable();
            killed = false;
            kill() {
                this.killed = true;
                return true;
            }
        }

        const child = new FakeChildProcess();
        const { AgentProcessRegistry } = loadWithMockVscode({
            spawn: () => child,
        });
        const registry = new AgentProcessRegistry();
        const proc = registry.spawn('stdin-epipe', {
            cli: 'fake-cli',
            args: ['-p', 'prompt text'],
            cwd: '.',
            role: 'worker',
            subtask: 'prompt',
        });

        proc.sendInput('follow up');

        await new Promise((resolve) => setImmediate(resolve));

        assert.equal(proc.status, 'running');
        registry.dispose();
    });

    it('marks an intentionally killed process as stopped and removes it from the registry', async () => {
        class FakeWritable extends EventEmitter {
            writable = true;
            destroyed = false;
            writableEnded = false;
            write() { return true; }
            end() { this.writableEnded = true; }
        }

        class FakeReadable extends EventEmitter {}
        class FakeChildProcess extends EventEmitter {
            stdin = new FakeWritable();
            stdout = new FakeReadable();
            stderr = new FakeReadable();
            killed = false;
            kill() {
                this.killed = true;
                return true;
            }
        }

        const child = new FakeChildProcess();
        const { AgentProcessRegistry } = loadWithMockVscode({
            spawn: () => child,
        });
        const registry = new AgentProcessRegistry();
        const proc = registry.spawn('stopped-worker', {
            cli: 'fake-cli',
            args: ['prompt'],
            cwd: '.',
            role: 'worker',
            subtask: 'prompt',
        });

        proc.kill();
        child.emit('close', 143);

        await new Promise((resolve) => setImmediate(resolve));

        assert.equal(proc.status, 'stopped');
        assert.equal(proc.requestedStopReason, 'manual');
        assert.equal(registry.get('stopped-worker'), undefined);
        registry.dispose();
    });
});

// Restore
moduleCtor._load = moduleLoad;
