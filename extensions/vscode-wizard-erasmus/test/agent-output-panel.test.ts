import assert from 'node:assert/strict';
import { describe, it } from 'node:test';

const moduleCtor = require('module') as { _load: (...args: unknown[]) => unknown };
const moduleLoad = moduleCtor._load.bind(moduleCtor);

class FakeEventEmitter<T> {
    private listeners = new Set<(value: T) => void>();

    readonly event = (listener: (value: T) => void) => {
        this.listeners.add(listener);
        return { dispose: () => this.listeners.delete(listener) };
    };

    fire(value: T): void {
        for (const listener of this.listeners) {
            listener(value);
        }
    }
}

function flushAsync(rounds = 3): Promise<void> {
    return new Promise((resolve) => {
        const step = (remaining: number) => {
            if (remaining <= 0) {
                resolve();
                return;
            }
            setImmediate(() => step(remaining - 1));
        };
        step(rounds);
    });
}

function loadWithMockVscode() {
    const clipboardWrites: string[] = [];
    const postedMessages: Array<Record<string, unknown>> = [];
    let messageListener: ((message: Record<string, unknown>) => void) | undefined;

    const panel = {
        visible: true,
        title: 'Agent Terminal',
        webview: {
            html: '',
            postMessage: async (payload: Record<string, unknown>) => {
                postedMessages.push(payload);
                return undefined;
            },
            onDidReceiveMessage: (listener: (message: Record<string, unknown>) => void) => {
                messageListener = listener;
                return { dispose() {} };
            },
        },
        reveal: () => undefined,
        onDidDispose: () => ({ dispose() {} }),
        dispose: () => undefined,
    };

    moduleCtor._load = function patchedLoad(request: unknown, parent: unknown, isMain: unknown) {
        if (request === 'vscode') {
            return {
                ViewColumn: { One: 1, Beside: 2 },
                env: {
                    clipboard: {
                        writeText: async (value: string) => {
                            clipboardWrites.push(value);
                        },
                    },
                },
                window: {
                    createWebviewPanel: () => panel,
                },
            };
        }
        return moduleLoad(request, parent, isMain);
    };

    for (const key of Object.keys(require.cache)) {
        if (key.includes('agent-output-panel') || key.includes('agent-process') || key.includes('html-utils')) {
            delete require.cache[key];
        }
    }

    return {
        mod: require('../src/agent-output-panel') as typeof import('../src/agent-output-panel'),
        clipboardWrites,
        postedMessages,
        messageListener: () => messageListener,
    };
}

describe('agent-output-panel', () => {
    describe('esc (HTML escaping)', () => {
        it('escapes ampersands', () => {
            const { mod } = loadWithMockVscode();
            assert.equal(mod.esc('a & b'), 'a &amp; b');
        });

        it('escapes angle brackets', () => {
            const { mod } = loadWithMockVscode();
            assert.equal(mod.esc('<script>alert("xss")</script>'), '&lt;script&gt;alert(&quot;xss&quot;)&lt;/script&gt;');
        });

        it('escapes double quotes', () => {
            const { mod } = loadWithMockVscode();
            assert.equal(mod.esc('say "hello"'), 'say &quot;hello&quot;');
        });

        it('handles empty string', () => {
            const { mod } = loadWithMockVscode();
            assert.equal(mod.esc(''), '');
        });

        it('leaves safe text unchanged', () => {
            const { mod } = loadWithMockVscode();
            assert.equal(mod.esc('hello world 123'), 'hello world 123');
        });

        it('escapes multiple special chars in sequence', () => {
            const { mod } = loadWithMockVscode();
            assert.equal(mod.esc('a&b<c>d"e'), 'a&amp;b&lt;c&gt;d&quot;e');
        });

        it('preserves newlines and whitespace', () => {
            const { mod } = loadWithMockVscode();
            assert.equal(mod.esc('line1\nline2\ttab'), 'line1\nline2\ttab');
        });

        it('handles string with only special characters', () => {
            const { mod } = loadWithMockVscode();
            assert.equal(mod.esc('<>&"'), '&lt;&gt;&amp;&quot;');
        });

        it('handles unicode characters', () => {
            const { mod } = loadWithMockVscode();
            assert.equal(mod.esc('hello \u{1F600} <world>'), 'hello \u{1F600} &lt;world&gt;');
        });
    });

    it('returns false from reveal when no panel exists for the agent', () => {
        const { mod } = loadWithMockVscode();
        assert.equal(mod.AgentOutputPanel.reveal('nonexistent-agent'), false);
    });

    it('opens a relay-backed shared panel and exposes an inspectable state', async () => {
        const { mod, messageListener, postedMessages, clipboardWrites } = loadWithMockVscode();
        const sentInputs: string[] = [];
        let traceValue = false;
        const client = {
            onDidChangeState: () => ({ dispose() {} }),
            getState: () => ({ selectedTerminalAgentId: 'worker-1' }),
        };

        mod.AgentOutputPanel.openShared({} as never, client as never, () => ({
            key: 'relay:worker-1',
            snapshot: {
                agentId: 'worker-1',
                title: 'Worker 1',
                role: 'worker',
                subtask: 'Inspect the runtime',
                mode: 'relay',
                modeLabel: 'Relay transcript',
                tone: 'watch',
                status: 'running',
                statusDetail: 'relay-backed transcript',
                provider: 'codex',
                backend: 'stream_json',
                cwd: '/repo',
                launchCommand: 'codex --cd /repo',
                traceVisible: false,
                traceLabel: 'Trace filtered',
                output: 'relay output',
                lineCount: 1,
                canSendInput: true,
                canStop: false,
                canRestart: false,
                canRefresh: true,
                canToggleTrace: true,
                relayHint: 'Relay-backed terminal.',
                emptyText: 'Waiting for relay output...',
            },
            sendInput(text: string) {
                sentInputs.push(text);
            },
            refresh() {},
            toggleTrace(enabled: boolean) {
                traceValue = enabled;
            },
        }));
        await flushAsync();

        const listener = messageListener();
        assert.ok(listener, 'expected a webview listener for panel actions');
        listener?.({ action: 'sendInput', text: 'status please' });
        listener?.({ action: 'copyOutput' });
        listener?.({ action: 'toggleTrace', enabled: true });
        await flushAsync();

        const inspect = mod.AgentOutputPanel.inspect();
        assert.equal(inspect.open, true);
        assert.equal(inspect.visible, true);
        assert.equal(inspect.agentId, 'worker-1');
        assert.equal(inspect.mode, 'relay');
        assert.equal(inspect.canSendInput, true);
        assert.equal(inspect.canRefresh, true);
        assert.equal(inspect.canRestart, false);
        assert.deepEqual(sentInputs, ['status please']);
        assert.equal(traceValue, true);
        assert.deepEqual(clipboardWrites, ['relay output']);
        assert.ok(postedMessages.some((entry) => entry.type === 'snapshot'));
        assert.ok(postedMessages.some((entry) => entry.type === 'echo'));
    });

    it('rebuilds fixed local panel state after restart and refresh actions', async () => {
        const { mod, messageListener } = loadWithMockVscode();
        const outputEmitter = new FakeEventEmitter<string>();
        const statusEmitter = new FakeEventEmitter<void>();
        const sentInputs: string[] = [];
        const killCalls: string[] = [];
        const spawnCalls: string[] = [];

        let currentProc = {
            id: 'worker-2',
            cli: 'codex',
            args: ['--cd', '/repo'],
            cwd: '/repo',
            role: 'worker',
            subtask: 'Check logs',
            output: 'before restart',
            lineCount: 1,
            startedAt: 10,
            status: 'running' as const,
            closeStdinOnStart: false,
            onOutput: outputEmitter.event,
            onStatusChange: statusEmitter.event,
            sendInput(text: string) {
                sentInputs.push(text);
            },
            kill() {
                killCalls.push('kill');
            },
        };

        const registry = {
            spawn(id: string) {
                spawnCalls.push(id);
                currentProc = {
                    ...currentProc,
                    output: 'after restart',
                    lineCount: 2,
                    startedAt: 20,
                };
                return currentProc;
            },
        };

        mod.AgentOutputPanel.open(
            {} as never,
            {
                instance_id: 'worker-2',
                project_name: 'Worker 2',
                role: 'worker',
                subtask: 'Check logs',
            } as never,
            currentProc as never,
            registry as never,
        );
        await flushAsync();

        let inspect = mod.AgentOutputPanel.inspect();
        assert.equal(inspect.mode, 'fixed-local');
        assert.equal(inspect.canRestart, true);
        assert.equal(inspect.lineCount, 1);

        const listener = messageListener();
        assert.ok(listener, 'expected a webview listener for panel actions');
        listener?.({ action: 'sendInput', text: 'tail -n 20 build.log' });
        listener?.({ action: 'restart' });
        await flushAsync();

        inspect = mod.AgentOutputPanel.inspect();
        assert.deepEqual(sentInputs, ['tail -n 20 build.log']);
        assert.deepEqual(spawnCalls, ['worker-2']);
        assert.equal(inspect.lineCount, 2);
        assert.equal(inspect.outputLength, 'after restart'.length);

        statusEmitter.fire();
        await flushAsync();

        listener?.({ action: 'stop' });
        await flushAsync();

        assert.deepEqual(killCalls, ['kill']);
    });
});

moduleCtor._load = moduleLoad;
