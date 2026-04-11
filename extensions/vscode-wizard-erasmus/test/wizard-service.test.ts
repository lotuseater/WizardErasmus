import assert from 'node:assert/strict';
import { describe, it } from 'node:test';
import * as os from 'os';
import * as path from 'path';

const moduleCtor = require('module') as { _load: (...args: unknown[]) => unknown };
const moduleLoad = moduleCtor._load.bind(moduleCtor);

function loadWizardService(options?: {
    teamAppMode?: string;
    artifactRoot?: string;
    globalStoragePath?: string;
}) {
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
        if (request === './team-app-resolver') {
            return {
                loadTeamAppSettings: () => ({
                    projectRoot: undefined,
                    pythonPath: 'python',
                    mode: options?.teamAppMode || 'extension',
                    standalonePath: undefined,
                    consolePath: undefined,
                    artifactRoot: options?.artifactRoot,
                }),
            };
        }
        return moduleLoad(request, parent, isMain);
    };

    for (const key of Object.keys(require.cache)) {
        if (key.includes('wizard-service') || key.includes('team-app-resolver')) {
            delete require.cache[key];
        }
    }

    const wizardService = require('../src/wizard-service') as typeof import('../src/wizard-service');
    return {
        wizardService,
        context: {
            extensionPath: '/Users/oleh/Documents/GitHub/Wizard_Erasmus/extensions/vscode-wizard-erasmus',
            globalStorageUri: options?.globalStoragePath ? { fsPath: options.globalStoragePath } : undefined,
            subscriptions: [] as unknown[],
        },
    };
}

describe('buildLocalAgentLaunchSpec', () => {
    it('splits codex commands with extra args before appending the prompt flags', () => {
        const { wizardService } = loadWizardService();
        const { buildLocalAgentLaunchSpec } = wizardService;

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
        const { wizardService } = loadWizardService();
        const { buildLocalAgentLaunchSpec } = wizardService;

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
        const { wizardService } = loadWizardService();
        const { buildLocalAgentLaunchSpec } = wizardService;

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

describe('WizardService runtime config', () => {
    it('uses an isolated extension-local db inside the configured artifact root', () => {
        const artifactRoot = '/tmp/wizard-harness';
        const { wizardService, context } = loadWizardService({
            teamAppMode: 'extension',
            artifactRoot,
        });

        const service = new wizardService.WizardService(context as never);
        const runtime = service.getRuntimeConfig();

        assert.equal(runtime.dbPath, path.join(artifactRoot, 'wizard_extension_state.db'));
    });

    it('falls back to global storage for the extension-local db path', () => {
        const globalStoragePath = '/tmp/wizard-global-storage';
        const { wizardService, context } = loadWizardService({
            teamAppMode: 'extension',
            globalStoragePath,
        });

        const service = new wizardService.WizardService(context as never);
        const runtime = service.getRuntimeConfig();

        assert.equal(runtime.dbPath, path.join(globalStoragePath, 'wizard_extension_state.db'));
    });

    it('keeps the shared repo db for console mode', () => {
        const { wizardService, context } = loadWizardService({
            teamAppMode: 'console',
        });

        const service = new wizardService.WizardService(context as never);
        const runtime = service.getRuntimeConfig();

        assert.equal(runtime.dbPath, path.join(runtime.projectRoot, 'wizard_state.db'));
        assert.notEqual(runtime.dbPath, path.join(os.tmpdir(), 'wizard_extension_state.db'));
    });
});

moduleCtor._load = moduleLoad;
