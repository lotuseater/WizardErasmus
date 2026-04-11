import assert from 'node:assert/strict';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { describe, it } from 'node:test';

const moduleCtor = require('module') as { _load: (...args: unknown[]) => unknown };
const moduleLoad = moduleCtor._load.bind(moduleCtor);

function makeEmitterClass() {
    return class MockEventEmitter<T> {
        private listeners = new Set<(value: T) => void>();
        readonly event = (listener: (value: T) => void) => {
            this.listeners.add(listener);
            return { dispose: () => this.listeners.delete(listener) };
        };
        fire(value: T) {
            for (const listener of this.listeners) {
                listener(value);
            }
        }
        dispose() {
            this.listeners.clear();
        }
    };
}

function makeContext() {
    const workspaceState = new Map<string, unknown>();
    return {
        extensionPath: '/repo/extensions/vscode-wizard-erasmus',
        workspaceState: {
            get: <T>(key: string, fallback: T) => (workspaceState.has(key) ? workspaceState.get(key) : fallback) as T,
            update: async (key: string, value: unknown) => {
                workspaceState.set(key, value);
            },
        },
    };
}

function loadModule(artifactRoot = fs.mkdtempSync(path.join(os.tmpdir(), 'wizard-embedded-test-'))) {
    const mockVscode = {
        EventEmitter: makeEmitterClass(),
    };

    moduleCtor._load = function patchedLoad(request: unknown, parent: unknown, isMain: unknown) {
        if (request === 'vscode') {
            return mockVscode;
        }
        if (request === './team-app-resolver') {
            const actual = moduleLoad(request, parent, isMain) as typeof import('../src/team-app-resolver');
            return {
                ...actual,
                loadTeamAppSettings: () => ({
                    projectRoot: undefined,
                    pythonPath: 'python',
                    mode: 'extension',
                    standalonePath: undefined,
                    consolePath: undefined,
                    artifactRoot,
                }),
            };
        }
        return moduleLoad(request, parent, isMain);
    };

    for (const key of Object.keys(require.cache)) {
        if (key.includes('embedded-wizard-client') || key.includes('team-app-resolver')) {
            delete require.cache[key];
        }
    }

    return require('../src/embedded-wizard-client') as typeof import('../src/embedded-wizard-client');
}

function removeArtifactRoot(artifactRoot: string): void {
    fs.rmSync(artifactRoot, {
        recursive: true,
        force: true,
        maxRetries: 5,
        retryDelay: 25,
    });
}

describe('embedded wizard client', () => {
    it('marks noisy codex startup as waiting and hides low-signal warnings in the normal terminal view', async () => {
        const artifactRoot = fs.mkdtempSync(path.join(os.tmpdir(), 'wizard-embedded-codex-waiting-'));
        const mod = loadModule(artifactRoot);
        const now = Date.now();
        const service = {
            getRuntimeConfig: () => ({
                projectRoot: '/repo',
                fenrus: { projectName: 'Fenrus' },
                recovery: { staleMinutes: 8 },
                team: { workerLaunchCommand: 'codex' },
            }),
            loadSnapshot: async () => ({
                generatedAt: now,
                teams: [{
                    id: 'team-codex-waiting',
                    name: 'Codex Waiting',
                    task: 'Wait for worker progress',
                    status: 'running',
                    depth: 0,
                    parent_team_id: null,
                    members: [
                        { instance_id: 'worker-1', role: 'worker', status: 'working', subtask: 'Inspect tests', launch_command: 'codex' },
                    ],
                    context: [],
                    sub_teams: [],
                }],
                instances: [],
                soloInstances: [],
                events: [],
                alerts: [],
                stats: {
                    rootTeams: 1,
                    totalTeams: 1,
                    totalMembers: 1,
                    staleWorkers: 0,
                    stuckWorkers: 0,
                    soloInstances: 0,
                    fenrusPresent: false,
                },
            }),
            createTeam: async () => ({ team_id: 'team-codex-waiting' }),
            sendTeamReminder: async () => undefined,
            sendWorkerReminder: async () => undefined,
            loadResumePacket: async () => undefined,
            runHealthCheck: async () => ({ ok: true }),
            ensureLocalAgentProcess: () => ({ output: '', sendInput() {}, kill() {} }),
            processRegistry: {
                get: (id: string) => id === 'worker-1'
                    ? {
                        output: [
                            'Reading additional input from stdin...',
                            'OpenAI Codex v0.119.0-alpha.28 (research preview)',
                            '--------',
                            'workdir: /repo',
                            'model: gpt-5.4',
                            'user',
                            '[testing] Inspect tests',
                            '2026-04-11T20:57:12.358539Z  WARN codex_core::plugins::manifest: ignoring interface.defaultPrompt: prompt must be at most 128 characters',
                        ].join('\n'),
                        startedAt: now - 5_000,
                        status: 'running',
                        sendInput() {},
                        kill() {},
                    }
                    : undefined,
                getAll: () => [{ id: 'worker-1' }],
                killAll() {},
            },
        };
        const client = new mod.EmbeddedWizardClient(makeContext() as never, { appendLine() {} } as never, service as never);

        const state = await client.launchRuntime();

        assert.equal(state.selectedAgentId, 'worker-1');
        assert.match(state.terminalBody, /Waiting for local Codex worker to report progress/);
        assert.equal(state.selectedAgentDetails?.approvalState, 'starting locally');
        assert.equal(state.selectedAgentDetails?.waitingForServer, true);
        assert.ok((state.selectedAgentDetails?.serverWaitMs || 0) >= 5_000);
        assert.match(state.selectedAgentDetails?.statusReason || '', /Waiting for the local worker to report progress/);

        moduleCtor._load = moduleLoad;
        removeArtifactRoot(artifactRoot);
    });

    it('surfaces meaningful codex progress once the local worker starts producing it', async () => {
        const artifactRoot = fs.mkdtempSync(path.join(os.tmpdir(), 'wizard-embedded-codex-progress-'));
        const mod = loadModule(artifactRoot);
        const service = {
            getRuntimeConfig: () => ({
                projectRoot: '/repo',
                fenrus: { projectName: 'Fenrus' },
                recovery: { staleMinutes: 8 },
                team: { workerLaunchCommand: 'codex' },
            }),
            loadSnapshot: async () => ({
                generatedAt: Date.now(),
                teams: [{
                    id: 'team-codex-progress',
                    name: 'Codex Progress',
                    task: 'Show worker progress',
                    status: 'running',
                    depth: 0,
                    parent_team_id: null,
                    members: [
                        { instance_id: 'worker-1', role: 'worker', status: 'working', subtask: 'Inspect tests', launch_command: 'codex' },
                    ],
                    context: [],
                    sub_teams: [],
                }],
                instances: [],
                soloInstances: [],
                events: [],
                alerts: [],
                stats: {
                    rootTeams: 1,
                    totalTeams: 1,
                    totalMembers: 1,
                    staleWorkers: 0,
                    stuckWorkers: 0,
                    soloInstances: 0,
                    fenrusPresent: false,
                },
            }),
            createTeam: async () => ({ team_id: 'team-codex-progress' }),
            sendTeamReminder: async () => undefined,
            sendWorkerReminder: async () => undefined,
            loadResumePacket: async () => undefined,
            runHealthCheck: async () => ({ ok: true }),
            ensureLocalAgentProcess: () => ({ output: '', sendInput() {}, kill() {} }),
            processRegistry: {
                get: (id: string) => id === 'worker-1'
                    ? {
                        output: [
                            'Reading additional input from stdin...',
                            'OpenAI Codex v0.119.0-alpha.28 (research preview)',
                            'user',
                            '[testing] Inspect tests',
                            'codex',
                            'I’m tracing the test surface first.',
                            'exec',
                            '/bin/zsh -lc "pwd"',
                            ' succeeded in 0ms:',
                        ].join('\n'),
                        startedAt: Date.now() - 2_000,
                        status: 'running',
                        sendInput() {},
                        kill() {},
                    }
                    : undefined,
                getAll: () => [{ id: 'worker-1' }],
                killAll() {},
            },
        };
        const client = new mod.EmbeddedWizardClient(makeContext() as never, { appendLine() {} } as never, service as never);

        const state = await client.launchRuntime();

        assert.equal(state.selectedAgentId, 'worker-1');
        assert.doesNotMatch(state.terminalBody, /Reading additional input from stdin/);
        assert.match(state.terminalBody, /I’m tracing the test surface first\./);
        assert.match(state.terminalBody, /exec/);
        assert.equal(state.selectedAgentDetails?.approvalState, 'running locally');
        assert.equal(state.selectedAgentDetails?.waitingForServer, false);

        moduleCtor._load = moduleLoad;
        removeArtifactRoot(artifactRoot);
    });

    it('builds extension-local shell state from the local snapshot and process registry', async () => {
        const artifactRoot = fs.mkdtempSync(path.join(os.tmpdir(), 'wizard-embedded-state-'));
        const mod = loadModule(artifactRoot);
        const inputs: string[] = [];
        const ensured: Array<{ launchCommand?: string; prompt?: string }> = [];
        const service = {
            getRuntimeConfig: () => ({
                projectRoot: '/repo',
                fenrus: { projectName: 'Fenrus' },
                recovery: { staleMinutes: 8 },
                team: { workerLaunchCommand: 'claude' },
            }),
            loadSnapshot: async () => ({
                generatedAt: 100,
                teams: [{
                    id: 'team-1',
                    name: 'Runtime Session',
                    task: 'Ship the extension-local runtime',
                    status: 'running',
                    depth: 0,
                    parent_team_id: null,
                    members: [
                        { instance_id: 'erasmus', role: 'overseer', status: 'running', subtask: 'Coordinate', progress: 'Reviewing worker output.' },
                        { instance_id: 'worker-1', role: 'worker', status: 'working', subtask: 'Implement the shell client.' },
                    ],
                    context: [],
                    sub_teams: [],
                }],
                instances: [],
                soloInstances: [],
                events: [
                    {
                        id: 1,
                        team_id: 'team-1',
                        instance_id: 'worker-1',
                        event_type: 'worker_progress',
                        severity: 'info',
                        summary: 'Worker updated the embedded runtime shell.',
                        created_at: 101,
                    },
                ],
                alerts: [],
                stats: {
                    rootTeams: 1,
                    totalTeams: 1,
                    totalMembers: 2,
                    staleWorkers: 0,
                    stuckWorkers: 0,
                    soloInstances: 0,
                    fenrusPresent: false,
                },
            }),
            createTeam: async () => ({ team_id: 'team-1' }),
            sendTeamReminder: async () => undefined,
            sendWorkerReminder: async () => undefined,
            loadResumePacket: async () => undefined,
            runHealthCheck: async () => ({ ok: true }),
            ensureLocalAgentProcess: (_agent: unknown, options?: { launchCommand?: string; prompt?: string }) => {
                ensured.push(options || {});
                return {
                    output: 'local terminal output',
                    sendInput(text: string) { inputs.push(text); },
                    kill() {},
                };
            },
            processRegistry: {
                get: (id: string) => id === 'erasmus'
                    ? {
                        output: 'local terminal output',
                        sendInput(text: string) { inputs.push(text); },
                        kill() {},
                    }
                    : undefined,
                getAll: () => [{ id: 'erasmus' }],
                killAll() {},
            },
        };
        const context = makeContext();
        const client = new mod.EmbeddedWizardClient(context as never, { appendLine() {} } as never, service as never);

        const state = await client.launchRuntime();

        assert.equal(state.runtimeMode, 'extension');
        assert.equal(state.sessionTitle, 'Runtime Session');
        assert.equal(state.selectedAgentId, 'erasmus');
        assert.equal(state.selectedTerminalAgentId, 'erasmus');
        assert.equal(state.activeInstanceCount, 1);
        assert.match(state.runtimePath, /vscode-wizard-erasmus$/);
        assert.match(state.summaryText, /Ship the extension-local runtime/);
        assert.match(state.terminalBody, /local terminal output/);
        assert.equal(state.chat.length, 1);

        await client.sendTerminalText('status?');
        assert.deepEqual(inputs, ['status?']);
        assert.deepEqual(ensured, []);

        moduleCtor._load = moduleLoad;
        removeArtifactRoot(artifactRoot);
    });

    it('stays detached from stored-state sessions until the user starts or attaches one explicitly', async () => {
        const artifactRoot = fs.mkdtempSync(path.join(os.tmpdir(), 'wizard-embedded-detached-'));
        const mod = loadModule(artifactRoot);
        const service = {
            getRuntimeConfig: () => ({
                projectRoot: '/repo',
                fenrus: { projectName: 'Fenrus' },
                recovery: { staleMinutes: 8 },
                team: { workerLaunchCommand: 'claude' },
            }),
            loadSnapshot: async () => ({
                generatedAt: 100,
                teams: [{
                    id: 'team-stored',
                    name: 'Stored Session',
                    task: 'Do not auto-attach to me',
                    status: 'running',
                    depth: 0,
                    parent_team_id: null,
                    members: [
                        { instance_id: 'wizard-main', role: 'overseer', status: 'assigned', subtask: 'Coordinate' },
                        { instance_id: 'worker-1', role: 'worker', status: 'assigned', subtask: 'Inspect files' },
                    ],
                    context: [],
                    sub_teams: [],
                }],
                instances: [],
                soloInstances: [],
                events: [],
                alerts: [],
                stats: {
                    rootTeams: 1,
                    totalTeams: 1,
                    totalMembers: 2,
                    staleWorkers: 0,
                    stuckWorkers: 0,
                    soloInstances: 0,
                    fenrusPresent: false,
                },
            }),
            createTeam: async () => ({ team_id: 'team-stored' }),
            sendTeamReminder: async () => undefined,
            loadResumePacket: async () => undefined,
            runHealthCheck: async () => ({ ok: true }),
            ensureLocalAgentProcess: () => ({ output: '', sendInput() {}, kill() {} }),
            processRegistry: {
                get: () => undefined,
                getAll: () => [],
                killAll() {},
            },
        };
        const client = new mod.EmbeddedWizardClient(makeContext() as never, { appendLine() {} } as never, service as never);

        const state = await client.launchRuntime();

        assert.equal(state.connected, false);
        assert.equal(state.activeInstanceCount, 1);
        assert.match(state.statusLine, /Start a new in-editor Wizard session or attach/);

        moduleCtor._load = moduleLoad;
        removeArtifactRoot(artifactRoot);
    });

    it('records operator prompts locally when starting and continuing a session', async () => {
        const artifactRoot = fs.mkdtempSync(path.join(os.tmpdir(), 'wizard-embedded-prompts-'));
        const mod = loadModule(artifactRoot);
        const createdPrompts: string[] = [];
        const createdOptions: Array<{
            workerLaunchCommand?: string;
            fenrusLaunchCommand?: string;
            workerModel?: string;
            workerReasoningEffort?: string;
            dangerousMode?: boolean;
        }> = [];
        const reminders: string[] = [];
        let snapshotPhase: 'empty' | 'created' = 'empty';
        const service = {
            getRuntimeConfig: () => ({
                projectRoot: '/repo',
                fenrus: { projectName: 'Fenrus' },
                recovery: { staleMinutes: 8 },
                team: { workerLaunchCommand: 'codex' },
            }),
            loadSnapshot: async () => snapshotPhase === 'empty'
                ? {
                    generatedAt: 1,
                    teams: [],
                    instances: [],
                    soloInstances: [],
                    events: [],
                    alerts: [],
                    stats: {
                        rootTeams: 0,
                        totalTeams: 0,
                        totalMembers: 0,
                        staleWorkers: 0,
                        stuckWorkers: 0,
                        soloInstances: 0,
                        fenrusPresent: false,
                    },
                }
                : {
                    generatedAt: 2,
                    teams: [{
                        id: 'team-started',
                        name: 'ship-the-shell',
                        task: 'Ship the shell',
                        status: 'running',
                        depth: 0,
                        parent_team_id: null,
                        members: [{ instance_id: 'erasmus', role: 'overseer', status: 'running', subtask: 'Coordinate' }],
                        context: [],
                        sub_teams: [],
                    }],
                    instances: [],
                    soloInstances: [],
                    events: [],
                    alerts: [],
                    stats: {
                        rootTeams: 1,
                        totalTeams: 1,
                        totalMembers: 1,
                        staleWorkers: 0,
                        stuckWorkers: 0,
                        soloInstances: 0,
                        fenrusPresent: false,
                    },
                },
            createTeam: async (
                _name: string,
                task: string,
                options?: {
                    workerLaunchCommand?: string;
                    fenrusLaunchCommand?: string;
                    workerModel?: string;
                    workerReasoningEffort?: string;
                    dangerousMode?: boolean;
                },
            ) => {
                createdPrompts.push(task);
                createdOptions.push(options || {});
                snapshotPhase = 'created';
                return { team_id: 'team-started' };
            },
            sendTeamReminder: async (_team: unknown, message: string) => { reminders.push(message); },
            sendWorkerReminder: async () => undefined,
            loadResumePacket: async () => undefined,
            runHealthCheck: async () => ({ ok: true }),
            ensureLocalAgentProcess: () => ({ output: '', sendInput() {}, kill() {} }),
            processRegistry: {
                get: () => undefined,
                getAll: () => [],
                killAll() {},
            },
        };
        const context = makeContext();
        await context.workspaceState.update('wizard-erasmus.embedded.startupProfile', {
            teamMode: 'full',
            launcherPreset: 'codex',
            fenrusLauncherSelection: 'default',
            fenrusLauncherFollowsSharedProfile: true,
            dangerousMode: false,
            command: 'codex',
            model: 'gpt-5.3-codex',
            reasoningEffort: 'xhigh',
        });
        const client = new mod.EmbeddedWizardClient(context as never, { appendLine() {} } as never, service as never);

        const started = await client.submitInitialPrompt('Ship the shell');
        const followed = await client.submitFollowUp('Also summarize the blockers');

        assert.deepEqual(createdPrompts, ['Ship the shell']);
        assert.deepEqual(createdOptions, [{
            workerLaunchCommand: 'codex',
            fenrusLaunchCommand: 'codex',
            workerModel: 'gpt-5.3-codex',
            workerReasoningEffort: 'xhigh',
            dangerousMode: false,
        }]);
        assert.deepEqual(reminders, ['Also summarize the blockers']);
        assert.equal(started.runtimeMode, 'extension');
        assert.equal(followed.chat.length, 2);
        assert.equal(followed.chat[0].sender, 'Operator');
        assert.equal(followed.chat[1].sender, 'Operator');

        moduleCtor._load = moduleLoad;
        removeArtifactRoot(artifactRoot);
    });

    it('spawns a local process on demand for stored-state terminals', async () => {
        const artifactRoot = fs.mkdtempSync(path.join(os.tmpdir(), 'wizard-embedded-terminal-'));
        const mod = loadModule(artifactRoot);
        const ensured: Array<{
            launchCommand?: string;
            prompt?: string;
            model?: string;
            reasoningEffort?: string;
            dangerousMode?: boolean;
        }> = [];
        const sent: string[] = [];
        const service = {
            getRuntimeConfig: () => ({
                projectRoot: '/repo',
                fenrus: { projectName: 'Fenrus' },
                recovery: { staleMinutes: 8 },
                team: { workerLaunchCommand: 'claude' },
            }),
            loadSnapshot: async () => ({
                generatedAt: 5,
                teams: [{
                    id: 'team-on-demand',
                    name: 'On demand',
                    task: 'Keep the shell local',
                    status: 'running',
                    depth: 0,
                    parent_team_id: null,
                    members: [{ instance_id: 'worker-7', role: 'worker', status: 'assigned', subtask: 'Inspect tests', launch_command: 'codex' }],
                    context: [],
                    sub_teams: [],
                }],
                instances: [],
                soloInstances: [],
                events: [],
                alerts: [],
                stats: {
                    rootTeams: 1,
                    totalTeams: 1,
                    totalMembers: 1,
                    staleWorkers: 0,
                    stuckWorkers: 0,
                    soloInstances: 0,
                    fenrusPresent: false,
                },
            }),
            createTeam: async () => ({ team_id: 'team-on-demand' }),
            sendTeamReminder: async () => undefined,
            sendWorkerReminder: async () => undefined,
            loadResumePacket: async () => undefined,
            runHealthCheck: async () => ({ ok: true }),
            ensureLocalAgentProcess: (
                _agent: unknown,
                options?: {
                    launchCommand?: string;
                    prompt?: string;
                    model?: string;
                    reasoningEffort?: string;
                    dangerousMode?: boolean;
                },
            ) => {
                ensured.push(options || {});
                return {
                    output: '',
                    sendInput(text: string) { sent.push(text); },
                    kill() {},
                };
            },
            processRegistry: {
                get: () => undefined,
                getAll: () => [],
                killAll() {},
            },
        };
        const context = makeContext();
        const client = new mod.EmbeddedWizardClient(context as never, { appendLine() {} } as never, service as never);

        await client.launchRuntime();
        await client.setStartupProfile({
            model: 'gpt-5.4',
            reasoningEffort: 'high',
            dangerousMode: false,
        });
        await client.setAgentModelOverride('gpt-5.4-mini', 'worker-7');
        await client.selectTerminalAgent('worker-7');
        await client.sendTerminalText('tail -n 20 build.log');

        assert.deepEqual(ensured, [{
            forceRespawn: true,
            launchCommand: 'codex',
            prompt: 'Inspect tests\n\nOperator follow-up:\ntail -n 20 build.log',
            model: 'gpt-5.4-mini',
            reasoningEffort: 'high',
            dangerousMode: false,
        }]);
        assert.deepEqual(sent, []);

        moduleCtor._load = moduleLoad;
        removeArtifactRoot(artifactRoot);
    });

    it('keeps the configured startup profile visible while the in-editor runtime is idle', async () => {
        const artifactRoot = fs.mkdtempSync(path.join(os.tmpdir(), 'wizard-embedded-fenrus-profile-'));
        const mod = loadModule(artifactRoot);
        const service = {
            getRuntimeConfig: () => ({
                projectRoot: '/repo',
                fenrus: { projectName: 'Fenrus' },
                recovery: { staleMinutes: 8 },
                team: { workerLaunchCommand: 'codex' },
            }),
            loadSnapshot: async () => ({
                generatedAt: 1,
                teams: [],
                instances: [],
                soloInstances: [],
                events: [],
                alerts: [],
                stats: {
                    rootTeams: 0,
                    totalTeams: 0,
                    totalMembers: 0,
                    staleWorkers: 0,
                    stuckWorkers: 0,
                    soloInstances: 0,
                    fenrusPresent: false,
                },
            }),
            createTeam: async () => ({ team_id: 'team-profile' }),
            sendTeamReminder: async () => undefined,
            sendWorkerReminder: async () => undefined,
            loadResumePacket: async () => undefined,
            runHealthCheck: async () => ({ ok: true }),
            ensureLocalAgentProcess: () => ({ output: '', sendInput() {}, kill() {} }),
            processRegistry: {
                get: () => undefined,
                getAll: () => [],
                killAll() {},
            },
        };
        const context = makeContext();
        await context.workspaceState.update('wizard-erasmus.embedded.startupProfile', {
            teamMode: 'full',
            launcherPreset: 'codex',
            fenrusLauncherSelection: 'default',
            fenrusLauncherFollowsSharedProfile: false,
            dangerousMode: true,
            command: 'codex',
            model: '',
            reasoningEffort: '',
        });
        const client = new mod.EmbeddedWizardClient(context as never, { appendLine() {} } as never, service as never);

        const state = await client.setStartupProfile({
            model: 'gpt-5.4',
            reasoningEffort: 'high',
        });

        assert.equal(state.startupProfile.fenrusLauncherSelection, 'default');
        assert.equal(state.startupProfile.fenrusLauncherFollowsSharedProfile, false);

        moduleCtor._load = moduleLoad;
        removeArtifactRoot(artifactRoot);
    });

    it('preserves detached fenrus launcher follow state in connected inspect snapshots', async () => {
        const artifactRoot = fs.mkdtempSync(path.join(os.tmpdir(), 'wizard-embedded-fenrus-snapshot-'));
        const mod = loadModule(artifactRoot);
        const service = {
            getRuntimeConfig: () => ({
                projectRoot: '/repo',
                fenrus: { projectName: 'Fenrus' },
                recovery: { staleMinutes: 8 },
                team: { workerLaunchCommand: 'codex' },
            }),
            loadSnapshot: async () => ({
                generatedAt: 1,
                teams: [{
                    id: 'team-profile',
                    name: 'Profile Session',
                    task: 'Keep startup profile state stable',
                    status: 'running',
                    depth: 0,
                    parent_team_id: null,
                    members: [
                        { instance_id: 'worker-1', role: 'worker', status: 'working', subtask: 'Inspect startup profile', launch_command: 'codex' },
                    ],
                    context: [],
                    sub_teams: [],
                }],
                instances: [],
                soloInstances: [],
                events: [],
                alerts: [],
                stats: {
                    rootTeams: 1,
                    totalTeams: 1,
                    totalMembers: 1,
                    staleWorkers: 0,
                    stuckWorkers: 0,
                    soloInstances: 0,
                    fenrusPresent: false,
                },
            }),
            createTeam: async () => ({ team_id: 'team-profile' }),
            sendTeamReminder: async () => undefined,
            sendWorkerReminder: async () => undefined,
            loadResumePacket: async () => undefined,
            runHealthCheck: async () => ({ ok: true }),
            ensureLocalAgentProcess: () => ({ output: '', sendInput() {}, kill() {} }),
            processRegistry: {
                get: () => undefined,
                getAll: () => [{ id: 'worker-1' }],
                killAll() {},
            },
        };
        const context = makeContext();
        await context.workspaceState.update('wizard-erasmus.embedded.startupProfile', {
            teamMode: 'full',
            launcherPreset: 'codex',
            fenrusLauncherSelection: 'default',
            fenrusLauncherFollowsSharedProfile: false,
            dangerousMode: true,
            command: 'codex',
            model: '',
            reasoningEffort: '',
        });
        const client = new mod.EmbeddedWizardClient(context as never, { appendLine() {} } as never, service as never);

        await client.launchRuntime();
        const state = await client.setStartupProfile({
            model: 'gpt-5.4',
            reasoningEffort: 'high',
        });
        const inspectPayload = await client.exportInspectPayload();

        assert.equal(state.startupProfile.fenrusLauncherSelection, 'default');
        assert.equal(state.startupProfile.fenrusLauncherFollowsSharedProfile, false);
        assert.equal((inspectPayload.startupProfile as { fenrusLauncherFollowsSharedProfile: boolean }).fenrusLauncherFollowsSharedProfile, false);
        assert.equal((inspectPayload.snapshot as { fenrus_launcher_follows_shared_profile: boolean }).fenrus_launcher_follows_shared_profile, false);

        moduleCtor._load = moduleLoad;
        removeArtifactRoot(artifactRoot);
    });

    it('restores the latest embedded session snapshot after a fresh extension-local reload', async () => {
        const artifactRoot = fs.mkdtempSync(path.join(os.tmpdir(), 'wizard-embedded-restore-'));
        const mod = loadModule(artifactRoot);
        let snapshotPhase: 'empty' | 'created' = 'empty';
        let killedDuringClose = 0;
        const runtimeConfig = {
            projectRoot: '/repo',
            fenrus: { projectName: 'Fenrus' },
            recovery: { staleMinutes: 8 },
            team: { workerLaunchCommand: 'claude' },
        };
        const liveService = {
            getRuntimeConfig: () => ({
                ...runtimeConfig,
            }),
            loadSnapshot: async () => snapshotPhase === 'empty'
                ? {
                    generatedAt: 1,
                    teams: [],
                    instances: [],
                    soloInstances: [],
                    events: [],
                    alerts: [],
                    stats: {
                        rootTeams: 0,
                        totalTeams: 0,
                        totalMembers: 0,
                        staleWorkers: 0,
                        stuckWorkers: 0,
                        soloInstances: 0,
                        fenrusPresent: false,
                    },
                }
                : {
                    generatedAt: 2,
                    teams: [
                        {
                            id: 'team-restore',
                            name: 'restoreable session',
                            task: 'Restore local state',
                            status: 'running',
                            depth: 0,
                            parent_team_id: null,
                            members: [{ instance_id: 'erasmus', role: 'overseer', status: 'running', subtask: 'Coordinate restore' }],
                            context: [],
                            sub_teams: [],
                        },
                        {
                            id: 'team-unrelated',
                            name: 'unrelated session',
                            task: 'Do not bleed into restore view',
                            status: 'running',
                            depth: 0,
                            parent_team_id: null,
                            members: [{ instance_id: 'worker-other', role: 'worker', status: 'working', subtask: 'Other task' }],
                            context: [],
                            sub_teams: [],
                        },
                    ],
                    instances: [],
                    soloInstances: [],
                    events: [],
                    alerts: [],
                    stats: {
                        rootTeams: 2,
                        totalTeams: 2,
                        totalMembers: 2,
                        staleWorkers: 0,
                        stuckWorkers: 0,
                        soloInstances: 0,
                        fenrusPresent: false,
                    },
                },
            createTeam: async () => {
                snapshotPhase = 'created';
                return { team_id: 'team-restore' };
            },
            sendTeamReminder: async () => undefined,
            sendWorkerReminder: async () => undefined,
            loadResumePacket: async () => undefined,
            runHealthCheck: async () => ({ ok: true }),
            ensureLocalAgentProcess: () => ({ output: '', sendInput() {}, kill() {} }),
            processRegistry: {
                get: () => undefined,
                getAll: () => [],
                killAll() {
                    killedDuringClose += 1;
                },
            },
        };
        const ensured: Array<{
            launchCommand?: string;
            prompt?: string;
            model?: string;
            reasoningEffort?: string;
            dangerousMode?: boolean;
        }> = [];
        const sent: string[] = [];
        const reminders: string[] = [];
        const idleService = {
            getRuntimeConfig: () => ({
                ...runtimeConfig,
            }),
            loadSnapshot: async () => ({
                generatedAt: 3,
                teams: [{
                    id: 'team-live-other',
                    name: 'live unrelated session',
                    task: 'Should not replace restored session',
                    status: 'running',
                    depth: 0,
                    parent_team_id: null,
                    members: [{ instance_id: 'worker-live', role: 'worker', status: 'working', subtask: 'Stay isolated' }],
                    context: [],
                    sub_teams: [],
                }],
                instances: [],
                soloInstances: [],
                events: [],
                alerts: [],
                stats: {
                    rootTeams: 1,
                    totalTeams: 1,
                    totalMembers: 1,
                    staleWorkers: 0,
                    stuckWorkers: 0,
                    soloInstances: 0,
                    fenrusPresent: false,
                },
            }),
            createTeam: async () => ({ team_id: 'unused' }),
            sendTeamReminder: async (_team: unknown, message: string) => {
                reminders.push(message);
            },
            sendWorkerReminder: async () => undefined,
            loadResumePacket: async () => undefined,
            runHealthCheck: async () => ({ ok: true }),
            ensureLocalAgentProcess: (
                _agent: unknown,
                options?: {
                    launchCommand?: string;
                    prompt?: string;
                    model?: string;
                    reasoningEffort?: string;
                    dangerousMode?: boolean;
                },
            ) => {
                ensured.push(options || {});
                return {
                    output: 'restored terminal',
                    sendInput(text: string) {
                        sent.push(text);
                    },
                    kill() {},
                };
            },
            processRegistry: {
                get: () => undefined,
                getAll: () => [],
                killAll() {},
            },
        };
        const context = makeContext();
        const client = new mod.EmbeddedWizardClient(context as never, { appendLine() {} } as never, liveService as never);

        await client.submitInitialPrompt('Restore local state');
        const paused = await client.closeRuntime();

        const restoredClient = new mod.EmbeddedWizardClient(makeContext() as never, { appendLine() {} } as never, idleService as never);
        const restored = await restoredClient.invokeRuntimeAction('restore_latest_session');

        assert.equal(paused.connected, false);
        assert.equal(killedDuringClose, 1);
        assert.equal(restored.connected, true);
        assert.equal(restored.sessionTitle, 'restoreable session');
        assert.equal(restored.activeInstanceCount, 1);
        assert.deepEqual(restored.activeInstances.map((entry) => entry.instance_id), ['team-restore']);
        assert.ok(restored.recentRestoreSessions.length >= 1);
        assert.match(restored.summaryText, /Restore local state/);
        assert.equal(restored.selectedAgentDetails?.agentId, 'erasmus');

        await restoredClient.setStartupProfile({
            model: 'claude-3-7-sonnet',
            reasoningEffort: 'max',
            dangerousMode: false,
        });
        await restoredClient.sendTerminalText('status update', 'erasmus');
        await restoredClient.submitFollowUp('Please continue the restore plan.');
        assert.deepEqual(ensured, [{
            launchCommand: 'claude',
            prompt: 'Coordinate restore',
            model: 'claude-3-7-sonnet',
            reasoningEffort: 'max',
            dangerousMode: false,
        }]);
        assert.deepEqual(sent, ['status update']);
        assert.deepEqual(reminders, ['Please continue the restore plan.']);

        moduleCtor._load = moduleLoad;
        removeArtifactRoot(artifactRoot);
    });

    it('kills managed processes when the embedded client is disposed', async () => {
        const artifactRoot = fs.mkdtempSync(path.join(os.tmpdir(), 'wizard-embedded-dispose-'));
        const mod = loadModule(artifactRoot);
        let killAllCount = 0;
        const service = {
            getRuntimeConfig: () => ({
                projectRoot: '/repo',
                fenrus: { projectName: 'Fenrus' },
                recovery: { staleMinutes: 8 },
                team: { workerLaunchCommand: 'claude' },
            }),
            loadSnapshot: async () => ({
                generatedAt: 1,
                teams: [],
                instances: [],
                soloInstances: [],
                events: [],
                alerts: [],
                stats: {
                    rootTeams: 0,
                    totalTeams: 0,
                    totalMembers: 0,
                    staleWorkers: 0,
                    stuckWorkers: 0,
                    soloInstances: 0,
                    fenrusPresent: false,
                },
            }),
            createTeam: async () => ({ team_id: 'unused' }),
            sendTeamReminder: async () => undefined,
            loadResumePacket: async () => undefined,
            runHealthCheck: async () => ({ ok: true }),
            ensureLocalAgentProcess: () => ({ output: '', sendInput() {}, kill() {} }),
            processRegistry: {
                get: () => undefined,
                getAll: () => [],
                killAll() {
                    killAllCount += 1;
                },
            },
        };
        const client = new mod.EmbeddedWizardClient(makeContext() as never, { appendLine() {} } as never, service as never);

        client.dispose();

        assert.equal(killAllCount, 1);

        moduleCtor._load = moduleLoad;
        removeArtifactRoot(artifactRoot);
    });

    it('does not keep stale process ids after closing the in-editor runtime', async () => {
        const artifactRoot = fs.mkdtempSync(path.join(os.tmpdir(), 'wizard-embedded-close-state-'));
        const mod = loadModule(artifactRoot);
        const liveIds = ['worker-1', 'worker-2'];
        const service = {
            getRuntimeConfig: () => ({
                projectRoot: '/repo',
                fenrus: { projectName: 'Fenrus' },
                recovery: { staleMinutes: 8 },
                team: { workerLaunchCommand: 'claude' },
            }),
            loadSnapshot: async () => ({
                generatedAt: 1,
                teams: [],
                instances: [],
                soloInstances: [],
                events: [],
                alerts: [],
                stats: {
                    rootTeams: 0,
                    totalTeams: 0,
                    totalMembers: 0,
                    staleWorkers: 0,
                    stuckWorkers: 0,
                    soloInstances: 0,
                    fenrusPresent: false,
                },
            }),
            createTeam: async () => ({ team_id: 'unused' }),
            sendTeamReminder: async () => undefined,
            loadResumePacket: async () => undefined,
            runHealthCheck: async () => ({ ok: true }),
            ensureLocalAgentProcess: () => ({ output: '', sendInput() {}, kill() {} }),
            processRegistry: {
                get: () => undefined,
                getAll: () => liveIds.map((id) => ({ id })),
                killAll() {
                    liveIds.splice(0, liveIds.length);
                },
            },
        };
        const client = new mod.EmbeddedWizardClient(makeContext() as never, { appendLine() {} } as never, service as never);

        await client.launchRuntime();
        await client.closeRuntime();
        const payload = await client.exportInspectPayload();
        const diagnostics = payload.runtimeDiagnostics as { processRegistryIds?: string[] };
        const state = payload.state as { connected?: boolean };

        assert.deepEqual(diagnostics.processRegistryIds, []);
        assert.equal(state.connected, false);

        moduleCtor._load = moduleLoad;
        removeArtifactRoot(artifactRoot);
    });
});
