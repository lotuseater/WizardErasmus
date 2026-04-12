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
    runPythonFunction?: (request: Record<string, unknown>) => Promise<unknown>;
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
        if (request === './python-bridge') {
            return {
                runPythonFunction: options?.runPythonFunction || (async () => undefined),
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
        if (key.includes('wizard-service') || key.includes('team-app-resolver') || key.includes('python-bridge')) {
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
            'exec',
            '--dangerously-bypass-approvals-and-sandbox',
            '--model',
            'gpt-5.4',
            '-c',
            'model_reasoning_effort="high"',
            'Ship it',
        ]);
        assert.equal(launch.closeStdinOnStart, true);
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
            'exec',
            '--dangerously-bypass-approvals-and-sandbox',
            '--model',
            'gpt-5.4',
            '-c',
            'model_reasoning_effort="xhigh"',
            'Fix the build',
        ]);
        assert.equal(launch.closeStdinOnStart, true);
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
        assert.equal(launch.closeStdinOnStart, false);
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

    it('records a stopped worker without appending a failure event', () => {
        const calls: Array<Record<string, unknown>> = [];
        const { wizardService, context } = loadWizardService({
            runPythonFunction: async (request) => {
                calls.push(request);
                return undefined;
            },
        });

        const service = new wizardService.WizardService(context as never) as any;
        let listener: ((status: string) => void) | undefined;
        const proc = {
            exitCode: 143,
            getOutputLines: () => [],
            onStatusChange(callback: (status: string) => void) {
                listener = callback;
                return { dispose() {} };
            },
        };

        service.watchProcessCompletion(proc, 'team-1', 'worker-1');
        listener?.('stopped');

        assert.equal(calls.length, 1);
        assert.equal(calls[0]?.functionName, 'update_instance');
        assert.deepEqual(calls[0]?.kwargs, {
            instance_id: 'worker-1',
            state: 'stopped',
            last_output: '',
        });
    });

    it('still appends worker_failed for real runtime errors', () => {
        const calls: Array<Record<string, unknown>> = [];
        const { wizardService, context } = loadWizardService({
            runPythonFunction: async (request) => {
                calls.push(request);
                return undefined;
            },
        });

        const service = new wizardService.WizardService(context as never) as any;
        let listener: ((status: string) => void) | undefined;
        const proc = {
            exitCode: 1,
            getOutputLines: () => ['boom'],
            onStatusChange(callback: (status: string) => void) {
                listener = callback;
                return { dispose() {} };
            },
        };

        service.watchProcessCompletion(proc, 'team-1', 'worker-1');
        listener?.('error');

        assert.equal(calls.length, 2);
        assert.equal(calls[0]?.functionName, 'update_instance');
        assert.equal(calls[1]?.functionName, 'append_team_event');
        assert.deepEqual(calls[1]?.kwargs, {
            team_id: 'team-1',
            event_type: 'worker_failed',
            severity: 'warning',
            summary: 'worker-1 error',
            details_json: JSON.stringify({ exit_code: 1, output_lines: 1 }),
        });
    });

    it('registers fenrus with a team-scoped id and context marker', async () => {
        const calls: Array<Record<string, unknown>> = [];
        const { wizardService, context } = loadWizardService({
            runPythonFunction: async (request) => {
                calls.push(request);
                if (request.functionName === 'create_instance') {
                    return 'fenrus-team-1';
                }
                return undefined;
            },
        });

        const service = new wizardService.WizardService(context as never) as any;
        const instanceId = await service.registerFenrusAttachment('team-1', '/repo', 'codex');

        assert.equal(instanceId, 'fenrus-team-1');
        assert.deepEqual(
            calls.map((entry) => entry.functionName),
            ['create_instance', 'add_team_member', 'set_team_context', 'update_instance'],
        );
        assert.deepEqual(calls[0]?.kwargs, {
            project_path: '/repo',
            project_name: 'Fenrus',
            launch_command: 'codex',
            instance_id: 'fenrus-team-1',
        });
        assert.deepEqual(calls[1]?.kwargs, {
            team_id: 'team-1',
            instance_id: 'fenrus-team-1',
            role: 'reviewer',
            subtask: 'Co-director oversight',
        });
        assert.deepEqual(calls[2]?.kwargs, {
            team_id: 'team-1',
            key: 'fenrus_instance_id',
            value: 'fenrus-team-1',
            priority: 'high',
            source_instance_id: 'wizard-main',
        });
        const fenrusUpdate = (calls[3]?.kwargs || {}) as Record<string, unknown>;
        assert.equal(fenrusUpdate.instance_id, 'fenrus-team-1');
        assert.equal(fenrusUpdate.project_name, 'Fenrus');
        assert.equal(fenrusUpdate.launch_command, 'codex');
        assert.equal(fenrusUpdate.current_task, 'Co-director oversight');
    });
});

moduleCtor._load = moduleLoad;
