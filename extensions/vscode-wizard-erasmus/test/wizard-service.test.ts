import assert from 'node:assert/strict';
import { describe, it } from 'node:test';

const moduleCtor = require('module') as { _load: (...args: unknown[]) => unknown };
const moduleLoad = moduleCtor._load.bind(moduleCtor);

function loadWizardService() {
    moduleCtor._load = function patchedLoad(request: unknown, parent: unknown, isMain: unknown) {
        if (request === 'vscode') {
            return {
                workspace: {
                    workspaceFolders: [],
                    getConfiguration: () => ({
                        get: <T>(_key: string, fallback: T) => fallback,
                    }),
                },
                window: {
                    createOutputChannel: () => ({ appendLine() {}, dispose() {} }),
                    openTextDocument: async () => ({}),
                    showTextDocument: async () => undefined,
                },
            };
        }
        return moduleLoad(request, parent, isMain);
    };

    for (const key of Object.keys(require.cache)) {
        if (key.includes('wizard-service')) {
            delete require.cache[key];
        }
    }

    return require('../src/wizard-service') as typeof import('../src/wizard-service');
}

describe('buildLocalAgentLaunchSpec', () => {
    it('splits codex commands with extra args before appending the prompt flags', () => {
        const { buildLocalAgentLaunchSpec } = loadWizardService();

        const launch = buildLocalAgentLaunchSpec({
            cli: 'codex --cd /repo --config profile=dev',
            prompt: 'Ship it',
            model: 'gpt-5.4',
            reasoningEffort: 'high',
            dangerousMode: true,
        });

        assert.equal(launch.cli, 'codex');
        assert.deepEqual(launch.args, [
            '--cd',
            '/repo',
            '--config',
            'profile=dev',
            '--dangerously-bypass-approvals-and-sandbox',
            '--model',
            'gpt-5.4',
            '-c',
            'model_reasoning_effort="high"',
            'Ship it',
        ]);
    });

    it('recognizes codex family from a quoted Windows path and preserves the path', () => {
        const { buildLocalAgentLaunchSpec } = loadWizardService();

        const launch = buildLocalAgentLaunchSpec({
            cli: '"C:\\Program Files\\Codex\\codex.exe" --cd "C:\\repo root"',
            prompt: 'Fix the build',
            model: 'gpt-5.4',
            reasoningEffort: 'xhigh',
            dangerousMode: true,
        });

        assert.equal(launch.cli, 'C:\\Program Files\\Codex\\codex.exe');
        assert.deepEqual(launch.args, [
            '--cd',
            'C:\\repo root',
            '--dangerously-bypass-approvals-and-sandbox',
            '--model',
            'gpt-5.4',
            '-c',
            'model_reasoning_effort="xhigh"',
            'Fix the build',
        ]);
    });

    it('recognizes claude family from an absolute path and keeps its prompt flag', () => {
        const { buildLocalAgentLaunchSpec } = loadWizardService();

        const launch = buildLocalAgentLaunchSpec({
            cli: '"/Applications/Claude.app/Contents/MacOS/claude" --verbose',
            prompt: 'Review the patch',
            model: 'sonnet',
            reasoningEffort: 'medium',
            dangerousMode: true,
        });

        assert.equal(launch.cli, '/Applications/Claude.app/Contents/MacOS/claude');
        assert.deepEqual(launch.args, [
            '--verbose',
            '--dangerously-skip-permissions',
            '--model',
            'sonnet',
            '--effort',
            'medium',
            '-p',
            'Review the patch',
        ]);
    });
});

moduleCtor._load = moduleLoad;
