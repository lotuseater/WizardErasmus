import assert from 'node:assert/strict';
import { describe, it } from 'node:test';

const moduleCtor = require('module') as { _load: (...args: unknown[]) => unknown };
const moduleLoad = moduleCtor._load.bind(moduleCtor);

function loadWithMockVscode() {
    moduleCtor._load = function patchedLoad(request: unknown, parent: unknown, isMain: unknown) {
        if (request === 'vscode') {
            return {
                ViewColumn: { One: 1 },
                window: {
                    createWebviewPanel: () => ({
                        webview: { html: '', postMessage: async () => undefined, onDidReceiveMessage: () => ({ dispose() {} }) },
                        reveal: () => undefined,
                        onDidDispose: () => ({ dispose() {} }),
                        dispose: () => undefined,
                    }),
                },
            };
        }
        return moduleLoad(request, parent, isMain);
    };

    for (const key of Object.keys(require.cache)) {
        if (key.includes('agent-output-panel') || key.includes('agent-process')) {
            delete require.cache[key];
        }
    }

    return require('../src/agent-output-panel') as typeof import('../src/agent-output-panel');
}

describe('agent-output-panel', () => {
    describe('esc (HTML escaping)', () => {
        it('escapes ampersands', () => {
            const mod = loadWithMockVscode();
            assert.equal(mod.esc('a & b'), 'a &amp; b');
        });

        it('escapes angle brackets', () => {
            const mod = loadWithMockVscode();
            assert.equal(mod.esc('<script>alert("xss")</script>'), '&lt;script&gt;alert(&quot;xss&quot;)&lt;/script&gt;');
        });

        it('escapes double quotes', () => {
            const mod = loadWithMockVscode();
            assert.equal(mod.esc('say "hello"'), 'say &quot;hello&quot;');
        });

        it('handles empty string', () => {
            const mod = loadWithMockVscode();
            assert.equal(mod.esc(''), '');
        });

        it('leaves safe text unchanged', () => {
            const mod = loadWithMockVscode();
            assert.equal(mod.esc('hello world 123'), 'hello world 123');
        });

        it('escapes multiple special chars in sequence', () => {
            const mod = loadWithMockVscode();
            assert.equal(mod.esc('a&b<c>d"e'), 'a&amp;b&lt;c&gt;d&quot;e');
        });

        it('preserves newlines and whitespace', () => {
            const mod = loadWithMockVscode();
            assert.equal(mod.esc('line1\nline2\ttab'), 'line1\nline2\ttab');
        });

        it('handles string with only special characters', () => {
            const mod = loadWithMockVscode();
            assert.equal(mod.esc('<>&"'), '&lt;&gt;&amp;&quot;');
        });

        it('handles unicode characters', () => {
            const mod = loadWithMockVscode();
            assert.equal(mod.esc('hello \u{1F600} <world>'), 'hello \u{1F600} &lt;world&gt;');
        });
    });

    describe('AgentOutputPanel.reveal', () => {
        it('returns false when no panel exists for the agent', () => {
            const mod = loadWithMockVscode();
            assert.equal(mod.AgentOutputPanel.reveal('nonexistent-agent'), false);
        });
    });
});

// Restore
moduleCtor._load = moduleLoad;
