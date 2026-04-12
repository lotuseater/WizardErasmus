import assert from 'node:assert/strict';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { describe, it } from 'node:test';

const moduleCtor = require('module') as { _load: (...args: unknown[]) => unknown };
const moduleLoad = moduleCtor._load.bind(moduleCtor);

const ACTIVE_CONNECTION_KEY = 'wizard-erasmus.teamApp.activeConnection';

function delay(ms: number): Promise<void> {
    return new Promise((resolve) => setTimeout(resolve, ms));
}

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

function makeContext(initial: Map<string, unknown>) {
    return {
        extensionPath: '/tmp/wizard-extension',
        workspaceState: {
            get: <T>(key: string, fallback: T) => (initial.has(key) ? initial.get(key) : fallback) as T,
            update: async (key: string, value: unknown) => {
                initial.set(key, value);
            },
        },
    };
}

function makeConnection(root: string, name: string) {
    const dir = path.join(root, name);
    fs.mkdirSync(dir, { recursive: true });
    const cmdPath = path.join(dir, `${name}_cmd.json`);
    const respPath = path.join(dir, `${name}_resp.jsonl`);
    const eventsPath = path.join(dir, `${name}_events.jsonl`);
    fs.writeFileSync(cmdPath, '', 'utf-8');
    fs.writeFileSync(respPath, '', 'utf-8');
    return {
        automationPrefix: name,
        rootDir: dir,
        artifactDir: dir,
        runArtifactDir: path.join(dir, 'runs'),
        sharedRunArtifactRoot: root,
        cmdPath,
        respPath,
        eventsPath,
        repoRoot: '/repo',
        runtimeMode: 'standalone' as const,
        runtimePath: '/repo/build-host/wizard_team_app',
        instanceId: `${name}-instance`,
    };
}

function beaconTimestamps(ageMs = 100, activityAgeMs = Math.max(0, ageMs - 25)) {
    const now = Date.now();
    return {
        heartbeat_ts: now - ageMs,
        last_activity_ts: now - activityAgeMs,
    };
}

async function respondOnce(cmdPath: string, respPath: string, payload: object): Promise<void> {
    const deadline = Date.now() + 5000;
    while (Date.now() < deadline) {
        if (fs.existsSync(cmdPath)) {
            const content = fs.readFileSync(cmdPath, 'utf-8');
            if (content.trim()) {
                fs.appendFileSync(respPath, `${JSON.stringify(payload)}\n`, 'utf-8');
                return;
            }
        }
        await delay(25);
    }
    throw new Error(`timed out waiting for request file ${cmdPath}`);
}

async function respondWhen(
    cmdPath: string,
    respPath: string,
    predicate: (request: Record<string, unknown>) => boolean,
    payload: Record<string, unknown>,
): Promise<void> {
    const deadline = Date.now() + 5000;
    while (Date.now() < deadline) {
        if (fs.existsSync(cmdPath)) {
            const content = fs.readFileSync(cmdPath, 'utf-8');
            if (content.trim()) {
                const request = JSON.parse(content) as Record<string, unknown>;
                if (predicate(request)) {
                    const response = {
                        ...payload,
                        seq: typeof payload.seq === 'number' ? payload.seq : request.seq,
                    };
                    fs.appendFileSync(respPath, `${JSON.stringify(response)}\n`, 'utf-8');
                    return;
                }
            }
        }
        await delay(25);
    }
    throw new Error(`timed out waiting for matching request file ${cmdPath}`);
}

async function respondAndCaptureWhen(
    cmdPath: string,
    respPath: string,
    predicate: (request: Record<string, unknown>) => boolean,
    payload: Record<string, unknown>,
): Promise<Record<string, unknown>> {
    const deadline = Date.now() + 5000;
    while (Date.now() < deadline) {
        if (fs.existsSync(cmdPath)) {
            const content = fs.readFileSync(cmdPath, 'utf-8');
            if (content.trim()) {
                const request = JSON.parse(content) as Record<string, unknown>;
                if (predicate(request)) {
                    const response = {
                        ...payload,
                        seq: typeof payload.seq === 'number' ? payload.seq : request.seq,
                    };
                    fs.appendFileSync(respPath, `${JSON.stringify(response)}\n`, 'utf-8');
                    return request;
                }
            }
        }
        await delay(25);
    }
    throw new Error(`timed out waiting for matching request file ${cmdPath}`);
}

function loadTeamAppClientModule(overrides: {
    readActiveInstances?: () => unknown[];
    resolveTeamAppRuntime?: () => unknown;
    spawn?: () => { pid?: number; unref: () => void };
    artifactRoot?: string;
}) {
    const mockVscode = {
        EventEmitter: makeEmitterClass(),
    };

    moduleCtor._load = function patchedLoad(request: unknown, parent: unknown, isMain: unknown) {
        if (request === 'vscode') {
            return mockVscode;
        }
        if (request === './team-app-resolver') {
            const actualResolver = moduleLoad(request, parent, isMain) as typeof import('../src/team-app-resolver');
            return {
                activeBeaconPath: () => '/tmp/active_instances.json',
                buildAutomationPaths: actualResolver.buildAutomationPaths,
                filterActiveInstancesForArtifactRoot: actualResolver.filterActiveInstancesForArtifactRoot,
                loadTeamAppSettings: () => ({
                    projectRoot: undefined,
                    pythonPath: 'python',
                    mode: 'auto',
                    standalonePath: undefined,
                    consolePath: undefined,
                    artifactRoot: overrides.artifactRoot,
                }),
                makeAutomationPrefix: actualResolver.makeAutomationPrefix,
                readActiveInstances: overrides.readActiveInstances || (() => []),
                resolveTeamAppRuntime: overrides.resolveTeamAppRuntime || (() => ({
                    repoRoot: '/repo',
                    mode: 'standalone',
                    executablePath: '/repo/build-host/wizard_team_app',
                    artifactRoot: overrides.artifactRoot,
                })),
            };
        }
        if (request === 'child_process') {
            return {
                spawn: overrides.spawn || (() => ({ pid: 1234, unref() {} })),
            };
        }
        return moduleLoad(request, parent, isMain);
    };

    for (const key of Object.keys(require.cache)) {
        if (key.includes('team-app-client') || key.includes('team-app-resolver') || key.includes('team-app-runtime-host')) {
            delete require.cache[key];
        }
    }

    return require('../src/team-app-client') as typeof import('../src/team-app-client');
}

describe('team-app client', () => {
    it('refreshes from a saved connection by sending inspect over the automation files', async () => {
        const tempRoot = fs.mkdtempSync(path.join(os.tmpdir(), 'wizard-team-app-client-'));
        const connection = makeConnection(tempRoot, 'saved');
        const store = new Map<string, unknown>([[ACTIVE_CONNECTION_KEY, connection]]);
        const context = makeContext(store);
        const output = { appendLine() {} };

        const activeInstances = [{
            runtime_mode: 'standalone' as const,
            instance_id: 'saved-instance',
            session_id: 'saved-session',
            automation_prefix: 'saved',
            pid: 111,
            hwnd: 222,
            phase: 'running',
            cmd_path: connection.cmdPath,
            resp_path: connection.respPath,
            events_path: connection.eventsPath,
            artifact_dir: connection.artifactDir,
            run_artifact_dir: connection.runArtifactDir,
            run_log_path: path.join(connection.runArtifactDir, 'run.log'),
            restore_state_path: path.join(connection.runArtifactDir, 'restore.json'),
            ...beaconTimestamps(50, 40),
        }];

        const mod = loadTeamAppClientModule({
            readActiveInstances: () => activeInstances,
        });

        const responder = respondOnce(connection.cmdPath, connection.respPath, {
            seq: 1,
            status: 'ok',
            instance_id: 'saved-instance',
            snapshot: {
                session_title: 'Saved Session',
                phase: 'running',
                prompt: 'Inspect this',
                team_mode: 'full',
                selected_agent: 'erasmus',
                selected_terminal_id: 'erasmus',
                active_provider_by_agent: { erasmus: 'codex' },
                session_backend_by_agent: { erasmus: 'pty' },
                agent_status_by_agent: { erasmus: 'running' },
                tree_children_by_agent: { erasmus: [] },
            },
            chat: [{ sender: 'Erasmus', text: 'hello' }],
            summary_text: 'summary',
            terminals_by_agent: { erasmus: 'terminal text' },
        });

        const client = new mod.TeamAppClient(context as never, output as never);
        const state = await client.refresh({ autoLaunch: false });
        await responder;

        const sent = JSON.parse(fs.readFileSync(connection.cmdPath, 'utf-8'));
        assert.equal(sent.cmd, 'inspect');
        assert.equal(state.sessionTitle, 'Saved Session');
        assert.equal(state.chat.length, 1);
        assert.equal(state.activeInstances.length, 1);

        fs.rmSync(tempRoot, { recursive: true, force: true });
        moduleCtor._load = moduleLoad;
    });

    it('attaches to a selected active instance from the beacon list', async () => {
        const tempRoot = fs.mkdtempSync(path.join(os.tmpdir(), 'wizard-team-app-client-'));
        const first = makeConnection(tempRoot, 'first');
        const second = makeConnection(tempRoot, 'second');
        const instances = [
            {
                runtime_mode: 'standalone' as const,
                instance_id: 'instance-1',
                session_id: 'session-1',
                automation_prefix: 'first',
                pid: 1,
                hwnd: 1,
                phase: 'idle',
                cmd_path: first.cmdPath,
                resp_path: first.respPath,
                events_path: first.eventsPath,
                artifact_dir: first.artifactDir,
                run_artifact_dir: first.runArtifactDir,
                run_log_path: path.join(first.runArtifactDir, 'run.log'),
                restore_state_path: path.join(first.runArtifactDir, 'restore.json'),
                ...beaconTimestamps(120, 110),
            },
            {
                runtime_mode: 'standalone' as const,
                instance_id: 'instance-2',
                session_id: 'session-2',
                automation_prefix: 'second',
                pid: 2,
                hwnd: 2,
                phase: 'running',
                cmd_path: second.cmdPath,
                resp_path: second.respPath,
                events_path: second.eventsPath,
                artifact_dir: second.artifactDir,
                run_artifact_dir: second.runArtifactDir,
                run_log_path: path.join(second.runArtifactDir, 'run.log'),
                restore_state_path: path.join(second.runArtifactDir, 'restore.json'),
                ...beaconTimestamps(80, 70),
            },
        ];

        const mod = loadTeamAppClientModule({
            readActiveInstances: () => instances,
        });
        const responder = respondOnce(second.cmdPath, second.respPath, {
            seq: 1,
            status: 'ok',
            instance_id: 'instance-2',
            snapshot: {
                session_title: 'Attached Session',
                phase: 'running',
                active_provider_by_agent: {},
                session_backend_by_agent: {},
                agent_status_by_agent: {},
                tree_children_by_agent: {},
            },
            terminals_by_agent: {},
        });

        const store = new Map<string, unknown>();
        const client = new mod.TeamAppClient(makeContext(store) as never, { appendLine() {} } as never);
        const state = await client.attachToActiveInstance('instance-2');
        await responder;

        assert.equal(state.sessionTitle, 'Attached Session');
        assert.equal(state.runtimeMode, 'standalone');
        assert.equal(store.get(ACTIVE_CONNECTION_KEY) !== undefined, true);
        assert.equal(JSON.parse(fs.readFileSync(second.cmdPath, 'utf-8')).cmd, 'inspect');

        fs.rmSync(tempRoot, { recursive: true, force: true });
        moduleCtor._load = moduleLoad;
    });

    it('infers console runtime details when attaching from the beacon on a fresh client', async () => {
        const tempRoot = fs.mkdtempSync(path.join(os.tmpdir(), 'wizard-team-app-client-'));
        const connection = makeConnection(tempRoot, 'console');
        const instances = [{
            runtime_mode: 'console' as const,
            instance_id: 'console-instance',
            session_id: 'console-session',
            automation_prefix: 'console',
            pid: 3,
            hwnd: 3,
            phase: 'running',
            cmd_path: connection.cmdPath,
            resp_path: connection.respPath,
            events_path: connection.eventsPath,
            artifact_dir: connection.artifactDir,
            run_artifact_dir: connection.runArtifactDir,
            run_log_path: path.join(connection.runArtifactDir, 'run.log'),
            restore_state_path: path.join(connection.runArtifactDir, 'restore.json'),
            ...beaconTimestamps(60, 50),
        }];

        const mod = loadTeamAppClientModule({
            readActiveInstances: () => instances,
            resolveTeamAppRuntime: () => ({
                repoRoot: '/repo',
                mode: 'console',
                executablePath: '/repo/build-host/wizard_team_app_console',
                artifactRoot: tempRoot,
            }),
        });
        const responder = respondOnce(connection.cmdPath, connection.respPath, {
            seq: 1,
            status: 'ok',
            instance_id: 'console-instance',
            snapshot: {
                session_title: 'Console Session',
                phase: 'running',
                active_provider_by_agent: {},
                session_backend_by_agent: {},
                agent_status_by_agent: {},
                tree_children_by_agent: {},
            },
            terminals_by_agent: {},
        });

        const client = new mod.TeamAppClient(makeContext(new Map()) as never, { appendLine() {} } as never);
        const state = await client.attachToActiveInstance('console-instance');
        await responder;

        assert.equal(state.runtimeMode, 'console');
        assert.equal(state.runtimePath, '/repo/build-host/wizard_team_app_console');
        assert.equal(state.repoRoot, '/repo');

        fs.rmSync(tempRoot, { recursive: true, force: true });
        moduleCtor._load = moduleLoad;
    });

    it('auto-launches when requested and no connection is available', async () => {
        const tempRoot = fs.mkdtempSync(path.join(os.tmpdir(), 'wizard-team-app-client-'));
        const connection = makeConnection(tempRoot, 'launched');

        const mod = loadTeamAppClientModule({
            readActiveInstances: () => [],
        });
        const client = new mod.TeamAppClient(makeContext(new Map()) as never, { appendLine() {} } as never);
        let launchCalls = 0;
        const responder = respondOnce(connection.cmdPath, connection.respPath, {
            seq: 1,
            status: 'ok',
            instance_id: 'launched-instance',
            snapshot: {
                session_title: 'Launched Session',
                phase: 'idle',
                active_provider_by_agent: {},
                session_backend_by_agent: {},
                agent_status_by_agent: {},
                tree_children_by_agent: {},
            },
            terminals_by_agent: {},
        });

        (client as unknown as {
            launchRuntime: () => Promise<unknown>;
            connection: unknown;
        }).launchRuntime = async () => {
            launchCalls += 1;
            (client as unknown as { connection: unknown }).connection = connection;
            return connection;
        };

        const state = await client.refresh({ autoLaunch: true });
        await responder;

        assert.equal(launchCalls, 1);
        assert.equal(state.sessionTitle, 'Launched Session');

        fs.rmSync(tempRoot, { recursive: true, force: true });
        moduleCtor._load = moduleLoad;
    });

    it('uses the injected transport boundary for inspect requests', async () => {
        const tempRoot = fs.mkdtempSync(path.join(os.tmpdir(), 'wizard-team-app-client-'));
        const connection = makeConnection(tempRoot, 'transport');
        const store = new Map<string, unknown>([[ACTIVE_CONNECTION_KEY, connection]]);
        const context = makeContext(store);
        const output = { appendLine() {} };

        const mod = loadTeamAppClientModule({
            readActiveInstances: () => [{
                runtime_mode: 'standalone' as const,
                instance_id: 'transport-instance',
                session_id: 'transport-session',
                automation_prefix: 'transport',
                pid: 321,
                hwnd: 0,
                phase: 'running',
                cmd_path: connection.cmdPath,
                resp_path: connection.respPath,
                events_path: connection.eventsPath,
                artifact_dir: connection.artifactDir,
                run_artifact_dir: connection.runArtifactDir,
                run_log_path: path.join(connection.runArtifactDir, 'run.log'),
                restore_state_path: path.join(connection.runArtifactDir, 'restore.json'),
                ...beaconTimestamps(70, 55),
            }],
        });

        const requests: Array<{ seq: number; cmd: string; include_chat?: boolean }> = [];
        const transport = {
            async maxKnownSeq() {
                return 4;
            },
            async sendRequest(_: unknown, request: { seq: number; cmd: string; include_chat?: boolean }) {
                requests.push(request);
                return {
                    seq: request.seq,
                    status: 'ok',
                    instance_id: 'transport-instance',
                    snapshot: {
                        session_title: 'Transport Inspect Session',
                        phase: 'running',
                        active_provider_by_agent: {},
                        session_backend_by_agent: {},
                        agent_status_by_agent: {},
                        tree_children_by_agent: {},
                    },
                    chat: [{ sender: 'Erasmus', text: 'transport path' }],
                    terminals_by_agent: {},
                };
            },
        };

        const client = new mod.TeamAppClient(context as never, output as never, transport as never);
        const state = await client.refresh({ autoLaunch: false });

        assert.equal(requests.length, 1);
        assert.equal(requests[0]?.cmd, 'inspect');
        assert.equal(requests[0]?.seq, 5);
        assert.equal(requests[0]?.include_chat, true);
        assert.equal(state.sessionTitle, 'Transport Inspect Session');
        assert.equal(state.chat[0]?.text, 'transport path');

        fs.rmSync(tempRoot, { recursive: true, force: true });
        moduleCtor._load = moduleLoad;
    });

    it('launches an isolated console runtime for additional console-mode sessions', async () => {
        const tempRoot = fs.mkdtempSync(path.join(os.tmpdir(), 'wizard-team-app-client-'));
        const connection = {
            ...makeConnection(tempRoot, 'console-child'),
            runtimeMode: 'console' as const,
            runtimePath: '/repo/build-host/wizard_team_app_console',
        };
        const client = new (loadTeamAppClientModule({
            resolveTeamAppRuntime: () => ({
                repoRoot: '/repo',
                mode: 'console',
                executablePath: '/repo/build-host/wizard_team_app_console',
                artifactRoot: tempRoot,
            }),
        }).TeamAppClient)(makeContext(new Map()) as never, { appendLine() {} } as never);

        let launchCalls = 0;
        (client as unknown as {
            launchRuntime: () => Promise<unknown>;
            connection: unknown;
        }).launchRuntime = async () => {
            launchCalls += 1;
            (client as unknown as { connection: unknown }).connection = connection;
            return connection;
        };

        const result = await client.launchInstance();

        assert.equal(launchCalls, 1);
        assert.equal(result.status, 'ok');
        assert.equal(result.launched_runtime, true);
        assert.equal(fs.readFileSync(connection.cmdPath, 'utf-8'), '');

        fs.rmSync(tempRoot, { recursive: true, force: true });
        moduleCtor._load = moduleLoad;
    });

    it('filters active instances to the configured harness artifact root', async () => {
        const tempRoot = fs.mkdtempSync(path.join(os.tmpdir(), 'wizard-team-app-client-'));
        const harnessRoot = path.join(tempRoot, 'harness-root');
        const harnessConnection = makeConnection(harnessRoot, 'harness');
        const foreignConnection = makeConnection(path.join(tempRoot, 'foreign-root'), 'foreign');

        const activeInstances = [
            {
                runtime_mode: 'standalone' as const,
                instance_id: 'foreign-instance',
                session_id: 'foreign-session',
                automation_prefix: 'foreign',
                pid: 200,
                hwnd: 0,
                phase: 'running',
                cmd_path: foreignConnection.cmdPath,
                resp_path: foreignConnection.respPath,
                events_path: foreignConnection.eventsPath,
                artifact_dir: foreignConnection.artifactDir,
                run_artifact_dir: foreignConnection.runArtifactDir,
                run_log_path: path.join(foreignConnection.runArtifactDir, 'run.log'),
                restore_state_path: path.join(foreignConnection.runArtifactDir, 'restore.json'),
                ...beaconTimestamps(100, 85),
            },
            {
                runtime_mode: 'console' as const,
                instance_id: 'harness-instance',
                session_id: 'harness-session',
                automation_prefix: 'harness',
                pid: 201,
                hwnd: 0,
                phase: 'running',
                cmd_path: harnessConnection.cmdPath,
                resp_path: harnessConnection.respPath,
                events_path: harnessConnection.eventsPath,
                artifact_dir: harnessConnection.artifactDir,
                run_artifact_dir: harnessConnection.runArtifactDir,
                run_log_path: path.join(harnessConnection.runArtifactDir, 'run.log'),
                restore_state_path: path.join(harnessConnection.runArtifactDir, 'restore.json'),
                ...beaconTimestamps(75, 65),
            },
        ];

        const mod = loadTeamAppClientModule({
            readActiveInstances: () => activeInstances,
            artifactRoot: harnessRoot,
        });
        const client = new mod.TeamAppClient(makeContext(new Map()) as never, { appendLine() {} } as never);
        const responder = respondOnce(harnessConnection.cmdPath, harnessConnection.respPath, {
            seq: 1,
            status: 'ok',
            instance_id: 'harness-instance',
            snapshot: {
                session_title: 'Harness Session',
                phase: 'running',
                active_provider_by_agent: {},
                session_backend_by_agent: {},
                agent_status_by_agent: {},
                tree_children_by_agent: {},
            },
            terminals_by_agent: {},
        });
        const state = await client.refresh({ autoLaunch: false });
        await responder;

        assert.equal(state.activeInstances.length, 1);
        assert.equal(state.activeInstances[0]?.instance_id, 'harness-instance');

        fs.rmSync(tempRoot, { recursive: true, force: true });
        moduleCtor._load = moduleLoad;
    });

    it('sends terminal input to the selected agent through the automation files', async () => {
        const tempRoot = fs.mkdtempSync(path.join(os.tmpdir(), 'wizard-team-app-client-'));
        const connection = makeConnection(tempRoot, 'terminal');
        const store = new Map<string, unknown>([[ACTIVE_CONNECTION_KEY, connection]]);
        const context = makeContext(store);
        const output = { appendLine() {} };

        const mod = loadTeamAppClientModule({
            readActiveInstances: () => [{
                runtime_mode: 'console' as const,
                instance_id: 'terminal-instance',
                session_id: 'terminal-session',
                automation_prefix: 'terminal',
                pid: 111,
                hwnd: 222,
                phase: 'running',
                cmd_path: connection.cmdPath,
                resp_path: connection.respPath,
                events_path: connection.eventsPath,
                artifact_dir: connection.artifactDir,
                run_artifact_dir: connection.runArtifactDir,
                run_log_path: path.join(connection.runArtifactDir, 'run.log'),
                restore_state_path: path.join(connection.runArtifactDir, 'restore.json'),
                ...beaconTimestamps(50, 40),
            }],
        });

        const client = new mod.TeamAppClient(context as never, output as never);
        const inspectResponder = respondOnce(connection.cmdPath, connection.respPath, {
            seq: 1,
            status: 'ok',
            instance_id: 'terminal-instance',
            snapshot: {
                session_title: 'Terminal Session',
                phase: 'running',
                selected_agent: 'erasmus',
                selected_terminal_id: 'erasmus',
                active_provider_by_agent: { erasmus: 'codex' },
                session_backend_by_agent: { erasmus: 'pty' },
                agent_status_by_agent: { erasmus: 'running' },
                tree_children_by_agent: { erasmus: [] },
            },
            terminals_by_agent: { erasmus: 'before' },
        });
        await client.refresh({ autoLaunch: false });
        await inspectResponder;
        fs.writeFileSync(connection.cmdPath, '', 'utf-8');

        const sendResponder = respondOnce(connection.cmdPath, connection.respPath, {
            seq: 2,
            status: 'ok',
            instance_id: 'terminal-instance',
        });
        (client as unknown as { refresh: (options?: { autoLaunch?: boolean }) => Promise<unknown> }).refresh =
            async () => ({
                ...client.getState(),
                terminalBody: 'after',
            });

        const state = await client.sendTerminalText('pytest -q', 'erasmus');
        await sendResponder;

        const sent = JSON.parse(fs.readFileSync(connection.cmdPath, 'utf-8'));
        assert.equal(sent.cmd, 'send_terminal');
        assert.equal(sent.agent_id, 'erasmus');
        assert.equal(sent.text, 'pytest -q');
        assert.equal(state.terminalBody, 'after');

        fs.rmSync(tempRoot, { recursive: true, force: true });
        moduleCtor._load = moduleLoad;
    });

    it('sends model override requests through the automation files', async () => {
        const tempRoot = fs.mkdtempSync(path.join(os.tmpdir(), 'wizard-team-app-client-'));
        const connection = makeConnection(tempRoot, 'model');
        const store = new Map<string, unknown>([[ACTIVE_CONNECTION_KEY, connection]]);
        const context = makeContext(store);
        const output = { appendLine() {} };
        const waitForSeq = async (seq: number): Promise<void> => {
            const deadline = Date.now() + 5000;
            while (Date.now() < deadline) {
                if (fs.existsSync(connection.cmdPath)) {
                    const content = fs.readFileSync(connection.cmdPath, 'utf-8').trim();
                    if (content) {
                        const payload = JSON.parse(content);
                        if (payload.seq === seq) {
                            return;
                        }
                    }
                }
                await delay(25);
            }
            throw new Error(`timed out waiting for request seq=${seq}`);
        };

        const mod = loadTeamAppClientModule({
            readActiveInstances: () => [{
                runtime_mode: 'console' as const,
                instance_id: 'model-instance',
                session_id: 'model-session',
                automation_prefix: 'model',
                pid: 333,
                hwnd: 0,
                phase: 'running',
                cmd_path: connection.cmdPath,
                resp_path: connection.respPath,
                events_path: connection.eventsPath,
                artifact_dir: connection.artifactDir,
                run_artifact_dir: connection.runArtifactDir,
                run_log_path: path.join(connection.runArtifactDir, 'run.log'),
                restore_state_path: path.join(connection.runArtifactDir, 'restore.json'),
                ...beaconTimestamps(90, 75),
            }],
        });

        const responder = (async () => {
            await waitForSeq(1);
            fs.appendFileSync(connection.respPath, `${JSON.stringify({
                seq: 1,
                status: 'ok',
                agent_id: 'worker-1',
                model: 'gpt-5.4',
            })}\n`, 'utf-8');
            await waitForSeq(2);
            fs.appendFileSync(connection.respPath, `${JSON.stringify({
                seq: 2,
                status: 'ok',
                instance_id: 'model-instance',
                snapshot: {
                    instance_id: 'model-instance',
                    session_title: 'Model Session',
                    selected_agent: 'worker-1',
                    active_provider_by_agent: { 'worker-1': 'codex' },
                    session_backend_by_agent: { 'worker-1': 'stream_json' },
                    agent_status_by_agent: { 'worker-1': 'running' },
                    desired_launch_profile_by_agent: {
                        'worker-1': { preset: 'codex', model: 'gpt-5.4', use_default: false },
                    },
                    tree_children_by_agent: { 'worker-1': [] },
                },
            })}\n`, 'utf-8');
        })();

        const client = new mod.TeamAppClient(context as never, output as never);
        const state = await client.setAgentModelOverride('gpt-5.4', 'worker-1');
        await responder;

        assert.equal(state.selectedAgentDetails?.model, 'gpt-5.4');
        assert.equal(state.selectedAgentDetails?.usesDefaultProfile, false);

        fs.rmSync(tempRoot, { recursive: true, force: true });
        moduleCtor._load = moduleLoad;
    });

    it('sends terminal trace visibility requests through the automation files', async () => {
        const tempRoot = fs.mkdtempSync(path.join(os.tmpdir(), 'wizard-team-app-client-'));
        const connection = makeConnection(tempRoot, 'terminal-trace');
        const store = new Map<string, unknown>([[ACTIVE_CONNECTION_KEY, connection]]);
        const context = makeContext(store);
        const output = { appendLine() {} };

        const mod = loadTeamAppClientModule({
            readActiveInstances: () => [{
                runtime_mode: 'console' as const,
                instance_id: 'terminal-trace-instance',
                session_id: 'terminal-trace-session',
                automation_prefix: 'terminal-trace',
                pid: 444,
                hwnd: 0,
                phase: 'running',
                cmd_path: connection.cmdPath,
                resp_path: connection.respPath,
                events_path: connection.eventsPath,
                artifact_dir: connection.artifactDir,
                run_artifact_dir: connection.runArtifactDir,
                run_log_path: path.join(connection.runArtifactDir, 'run.log'),
                restore_state_path: path.join(connection.runArtifactDir, 'restore.json'),
                ...beaconTimestamps(90, 75),
            }],
        });

        const inspectResponder = respondOnce(connection.cmdPath, connection.respPath, {
            seq: 1,
            status: 'ok',
            instance_id: 'terminal-trace-instance',
            snapshot: {
                session_title: 'Terminal Trace Session',
                phase: 'running',
                selected_agent: 'erasmus',
                selected_terminal_id: 'erasmus',
                terminal_show_low_signal: false,
                active_provider_by_agent: { erasmus: 'codex' },
                session_backend_by_agent: { erasmus: 'pty' },
                agent_status_by_agent: { erasmus: 'running' },
                tree_children_by_agent: { erasmus: [] },
            },
            terminals_by_agent: { erasmus: 'before' },
        });
        const client = new mod.TeamAppClient(context as never, output as never);
        await client.refresh({ autoLaunch: false });
        await inspectResponder;
        fs.writeFileSync(connection.cmdPath, '', 'utf-8');

        const requestResponder = respondOnce(connection.cmdPath, connection.respPath, {
            seq: 2,
            status: 'ok',
            enabled: true,
        });
        (client as unknown as { refresh: (options?: { autoLaunch?: boolean }) => Promise<unknown> }).refresh =
            async () => ({
                ...client.getState(),
                terminalShowLowSignal: true,
                terminalMeta: 'codex · pty · trace shown',
            });

        const state = await client.setTerminalLowSignal(true);
        await requestResponder;

        const sent = JSON.parse(fs.readFileSync(connection.cmdPath, 'utf-8'));
        assert.equal(sent.cmd, 'set_terminal_low_signal');
        assert.equal(sent.enabled, true);
        assert.equal(state.terminalShowLowSignal, true);

        fs.rmSync(tempRoot, { recursive: true, force: true });
        moduleCtor._load = moduleLoad;
    });

    it('sends startup profile updates through the automation files', async () => {
        const tempRoot = fs.mkdtempSync(path.join(os.tmpdir(), 'wizard-team-app-client-'));
        const connection = makeConnection(tempRoot, 'startup-profile');
        const store = new Map<string, unknown>([[ACTIVE_CONNECTION_KEY, connection]]);
        const context = makeContext(store);
        const output = { appendLine() {} };

        const mod = loadTeamAppClientModule({
            readActiveInstances: () => [{
                runtime_mode: 'console' as const,
                instance_id: 'startup-profile-instance',
                session_id: 'startup-profile-session',
                automation_prefix: 'startup-profile',
                pid: 555,
                hwnd: 0,
                phase: 'running',
                cmd_path: connection.cmdPath,
                resp_path: connection.respPath,
                events_path: connection.eventsPath,
                artifact_dir: connection.artifactDir,
                run_artifact_dir: connection.runArtifactDir,
                run_log_path: path.join(connection.runArtifactDir, 'run.log'),
                restore_state_path: path.join(connection.runArtifactDir, 'restore.json'),
                ...beaconTimestamps(90, 75),
            }],
        });

        const inspectResponder = respondOnce(connection.cmdPath, connection.respPath, {
            seq: 1,
            status: 'ok',
            instance_id: 'startup-profile-instance',
            snapshot: {
                session_title: 'Startup Profile Session',
                phase: 'running',
                team_mode: 'simple',
                default_profile: {
                    preset: 'claude-code',
                    dangerous_mode: true,
                    command: 'claude',
                    model: 'best',
                    reasoning_effort: 'max',
                },
                fenrus_launcher_selection: 'default',
                active_provider_by_agent: { erasmus: 'claude-code' },
                session_backend_by_agent: { erasmus: 'stream_json' },
                agent_status_by_agent: { erasmus: 'running' },
                tree_children_by_agent: { erasmus: [] },
            },
        });
        const client = new mod.TeamAppClient(context as never, output as never);
        await client.refresh({ autoLaunch: false });
        await inspectResponder;
        fs.writeFileSync(connection.cmdPath, '', 'utf-8');

        const requestResponder = respondOnce(connection.cmdPath, connection.respPath, {
            seq: 2,
            status: 'ok',
            team_mode: 'full',
            default_profile: {
                preset: 'codex',
                dangerous_mode: false,
            },
        });
        (client as unknown as { refresh: (options?: { autoLaunch?: boolean }) => Promise<unknown> }).refresh =
            async () => ({
                ...client.getState(),
                teamMode: 'full',
                startupProfile: {
                    ...client.getState().startupProfile,
                    teamMode: 'full',
                    launcherPreset: 'codex',
                    fenrusLauncherSelection: 'default',
                    dangerousMode: false,
                    command: 'codex',
                    model: 'gpt-5.4',
                    reasoningEffort: 'high',
                },
            });

        const state = await client.setStartupProfile({
            teamMode: 'full',
            launcherPreset: 'codex',
            fenrusLauncherSelection: 'default',
            dangerousMode: false,
            command: 'codex',
            model: 'gpt-5.4',
            reasoningEffort: 'high',
        });
        await requestResponder;

        const sent = JSON.parse(fs.readFileSync(connection.cmdPath, 'utf-8'));
        assert.equal(sent.cmd, 'set_startup_profile');
        assert.equal(sent.team_mode, 'full');
        assert.equal(sent.launcher_preset, 'codex');
        assert.equal(sent.fenrus_launcher, 'default');
        assert.equal(sent.dangerous_mode, false);
        assert.equal(sent.command, 'codex');
        assert.equal(sent.model, 'gpt-5.4');
        assert.equal(sent.reasoning_effort, 'high');
        assert.equal(state.startupProfile?.launcherPreset, 'codex');

        fs.rmSync(tempRoot, { recursive: true, force: true });
        moduleCtor._load = moduleLoad;
    });

    it('invokes runtime actions through ui_invoke and refreshes state', async () => {
        const tempRoot = fs.mkdtempSync(path.join(os.tmpdir(), 'wizard-team-app-client-'));
        const connection = makeConnection(tempRoot, 'runtime-action');
        const store = new Map<string, unknown>([[ACTIVE_CONNECTION_KEY, connection]]);
        const context = makeContext(store);
        const output = { appendLine() {} };

        const mod = loadTeamAppClientModule({
            readActiveInstances: () => [{
                runtime_mode: 'console' as const,
                instance_id: 'runtime-instance',
                session_id: 'runtime-instance',
                automation_prefix: 'runtime-action',
                pid: 111,
                hwnd: 222,
                phase: 'running',
                cmd_path: connection.cmdPath,
                resp_path: connection.respPath,
                events_path: connection.eventsPath,
                artifact_dir: connection.artifactDir,
                run_artifact_dir: connection.runArtifactDir,
                run_log_path: path.join(connection.runArtifactDir, 'run.log'),
                restore_state_path: path.join(connection.runArtifactDir, 'restore.json'),
                ...beaconTimestamps(50, 40),
            }],
        });

        const client = new mod.TeamAppClient(context as never, output as never);
        const inspectResponder = respondOnce(connection.cmdPath, connection.respPath, {
            seq: 1,
            status: 'ok',
            instance_id: 'runtime-instance',
            snapshot: {
                session_title: 'Runtime Action Session',
                phase: 'running',
                active_provider_by_agent: {},
                session_backend_by_agent: {},
                agent_status_by_agent: {},
                tree_children_by_agent: {},
            },
            terminals_by_agent: {},
        });
        await client.refresh({ autoLaunch: false });
        await inspectResponder;
        fs.writeFileSync(connection.cmdPath, '', 'utf-8');

        const actionResponder = respondOnce(connection.cmdPath, connection.respPath, {
            seq: 2,
            status: 'ok',
            instance_id: 'runtime-instance',
        });
        (client as unknown as { refresh: (options?: { autoLaunch?: boolean }) => Promise<unknown> }).refresh =
            async () => ({
                ...client.getState(),
                openIncidentCount: 0,
                watchdogState: 'healthy',
            });

        const state = await client.invokeRuntimeAction('force_oversight');
        await actionResponder;

        const sent = JSON.parse(fs.readFileSync(connection.cmdPath, 'utf-8'));
        assert.equal(sent.cmd, 'ui_invoke');
        assert.equal(sent.instance_id, 'runtime-instance');
        assert.equal(sent.action, 'force_oversight');
        assert.equal((state as { watchdogState?: string }).watchdogState, 'healthy');

        fs.rmSync(tempRoot, { recursive: true, force: true });
        moduleCtor._load = moduleLoad;
    });

    it('approves pending project trust through the automation contract', async () => {
        const tempRoot = fs.mkdtempSync(path.join(os.tmpdir(), 'wizard-team-app-client-'));
        const connection = makeConnection(tempRoot, 'trust-approval');
        const store = new Map<string, unknown>([[ACTIVE_CONNECTION_KEY, connection]]);
        const context = makeContext(store);
        const output = { appendLine() {} };

        const mod = loadTeamAppClientModule({
            readActiveInstances: () => [{
                runtime_mode: 'standalone' as const,
                instance_id: 'trust-instance',
                session_id: 'trust-instance',
                automation_prefix: 'trust-approval',
                pid: 111,
                hwnd: 222,
                phase: 'planning',
                cmd_path: connection.cmdPath,
                resp_path: connection.respPath,
                events_path: connection.eventsPath,
                artifact_dir: connection.artifactDir,
                run_artifact_dir: connection.runArtifactDir,
                run_log_path: path.join(connection.runArtifactDir, 'run.log'),
                restore_state_path: path.join(connection.runArtifactDir, 'restore.json'),
                ...beaconTimestamps(50, 40),
            }],
        });

        const firstInspectResponder = respondWhen(connection.cmdPath, connection.respPath, (request) => (
            request.cmd === 'inspect' && request.seq === 1
        ), {
            status: 'ok',
            instance_id: 'trust-instance',
            snapshot: {
                session_title: 'Trust Prompt Session',
                phase: 'planning',
                trust_status: 'prompt_required',
                pending_trust_project: '/repo',
                active_provider_by_agent: {},
                session_backend_by_agent: {},
                agent_status_by_agent: {},
                tree_children_by_agent: {},
            },
            terminals_by_agent: {},
        });
        const approvalResponder = respondAndCaptureWhen(connection.cmdPath, connection.respPath, (request) => (
            request.cmd === 'answer_trust_prompt' && request.seq === 2
        ), {
            status: 'ok',
            trust_status: 'trusted',
            pending_trust_project: '',
        });
        const finalInspectResponder = respondWhen(connection.cmdPath, connection.respPath, (request) => (
            request.cmd === 'inspect' && request.seq === 3
        ), {
            status: 'ok',
            instance_id: 'trust-instance',
            snapshot: {
                session_title: 'Trust Prompt Session',
                phase: 'planning',
                trust_status: 'trusted',
                pending_trust_project: '',
                active_provider_by_agent: {},
                session_backend_by_agent: {},
                agent_status_by_agent: {},
                tree_children_by_agent: {},
            },
            terminals_by_agent: {},
        });

        const client = new mod.TeamAppClient(context as never, output as never);
        const state = await client.approvePendingTrust();
        const sentApproval = await approvalResponder;
        await Promise.all([firstInspectResponder, finalInspectResponder]);

        assert.equal(sentApproval.cmd, 'answer_trust_prompt');
        assert.equal(sentApproval.approved, true);
        assert.equal(state.trustStatus, 'trusted');
        assert.equal(state.pendingTrustProject, '');

        fs.rmSync(tempRoot, { recursive: true, force: true });
        moduleCtor._load = moduleLoad;
    });

    it('requests project trust through the automation contract', async () => {
        const tempRoot = fs.mkdtempSync(path.join(os.tmpdir(), 'wizard-team-app-client-'));
        const connection = makeConnection(tempRoot, 'trust-request');
        const store = new Map<string, unknown>([[ACTIVE_CONNECTION_KEY, connection]]);
        const context = makeContext(store);
        const output = { appendLine() {} };

        const mod = loadTeamAppClientModule({
            readActiveInstances: () => [{
                runtime_mode: 'standalone' as const,
                instance_id: 'trust-request-instance',
                session_id: 'trust-request-instance',
                automation_prefix: 'trust-request',
                pid: 111,
                hwnd: 222,
                phase: 'planning',
                cmd_path: connection.cmdPath,
                resp_path: connection.respPath,
                events_path: connection.eventsPath,
                artifact_dir: connection.artifactDir,
                run_artifact_dir: connection.runArtifactDir,
                run_log_path: path.join(connection.runArtifactDir, 'run.log'),
                restore_state_path: path.join(connection.runArtifactDir, 'restore.json'),
                ...beaconTimestamps(50, 40),
            }],
        });

        const firstInspectResponder = respondWhen(connection.cmdPath, connection.respPath, (request) => (
            request.cmd === 'inspect' && request.seq === 1
        ), {
            status: 'ok',
            instance_id: 'trust-request-instance',
            snapshot: {
                session_title: 'Trust Request Session',
                phase: 'planning',
                trust_status: 'denied',
                pending_trust_project: '/repo',
                active_provider_by_agent: {},
                session_backend_by_agent: {},
                agent_status_by_agent: {},
                tree_children_by_agent: {},
            },
            terminals_by_agent: {},
        });
        const requestResponder = respondAndCaptureWhen(connection.cmdPath, connection.respPath, (request) => (
            request.cmd === 'request_project_trust' && request.seq === 2
        ), {
            status: 'ok',
            trust_status: 'prompt_required',
            pending_trust_project: '/repo',
        });
        const finalInspectResponder = respondWhen(connection.cmdPath, connection.respPath, (request) => (
            request.cmd === 'inspect' && request.seq === 3
        ), {
            status: 'ok',
            instance_id: 'trust-request-instance',
            snapshot: {
                session_title: 'Trust Request Session',
                phase: 'planning',
                trust_status: 'prompt_required',
                pending_trust_project: '/repo',
                active_provider_by_agent: {},
                session_backend_by_agent: {},
                agent_status_by_agent: {},
                tree_children_by_agent: {},
            },
            terminals_by_agent: {},
        });

        const client = new mod.TeamAppClient(context as never, output as never);
        const state = await client.requestProjectTrust();
        const sentRequest = await requestResponder;
        await Promise.all([firstInspectResponder, finalInspectResponder]);

        assert.equal(sentRequest.cmd, 'request_project_trust');
        assert.equal(sentRequest.cwd, '/repo');
        assert.equal(state.trustStatus, 'prompt_required');
        assert.equal(state.pendingTrustProject, '/repo');

        fs.rmSync(tempRoot, { recursive: true, force: true });
        moduleCtor._load = moduleLoad;
    });

    it('disconnects from a stale instance when a runtime action reports instance not found', async () => {
        const tempRoot = fs.mkdtempSync(path.join(os.tmpdir(), 'wizard-team-app-client-'));
        const connection = makeConnection(tempRoot, 'runtime-stale');
        const store = new Map<string, unknown>([[ACTIVE_CONNECTION_KEY, connection]]);
        const context = makeContext(store);
        const outputLines: string[] = [];
        const output = { appendLine(message: string) { outputLines.push(message); } };

        const activeInstances = [{
            runtime_mode: 'console' as const,
            instance_id: 'replacement-instance',
            session_id: 'replacement-instance',
            automation_prefix: 'runtime-stale',
            pid: 111,
            hwnd: 222,
            phase: 'running',
            cmd_path: connection.cmdPath,
            resp_path: connection.respPath,
            events_path: connection.eventsPath,
            artifact_dir: connection.artifactDir,
            run_artifact_dir: connection.runArtifactDir,
            run_log_path: path.join(connection.runArtifactDir, 'run.log'),
            restore_state_path: path.join(connection.runArtifactDir, 'restore.json'),
            ...beaconTimestamps(50, 40),
        }];

        const mod = loadTeamAppClientModule({
            readActiveInstances: () => activeInstances,
        });

        const client = new mod.TeamAppClient(context as never, output as never);
        const inspectResponder = respondOnce(connection.cmdPath, connection.respPath, {
            seq: 1,
            status: 'ok',
            instance_id: 'stale-instance',
            snapshot: {
                session_title: 'Runtime Action Session',
                phase: 'running',
                active_provider_by_agent: {},
                session_backend_by_agent: {},
                agent_status_by_agent: {},
                tree_children_by_agent: {},
            },
            terminals_by_agent: {},
        });
        await client.refresh({ autoLaunch: false });
        await inspectResponder;
        fs.writeFileSync(connection.cmdPath, '', 'utf-8');

        const refreshResponder = respondWhen(connection.cmdPath, connection.respPath, (request) => (
            request.cmd === 'inspect' && request.seq === 2
        ), {
            status: 'ok',
            instance_id: 'stale-instance',
            snapshot: {
                session_title: 'Runtime Action Session',
                phase: 'running',
                active_provider_by_agent: {},
                session_backend_by_agent: {},
                agent_status_by_agent: {},
                tree_children_by_agent: {},
            },
            terminals_by_agent: {},
        });
        const actionResponder = respondWhen(connection.cmdPath, connection.respPath, (request) => (
            request.cmd === 'ui_invoke' && request.seq === 3
        ), {
            status: 'error',
            error: { message: 'Recovery action failed: Instance not found' },
        });

        await assert.rejects(
            () => client.invokeRuntimeAction('resume_pending_agents'),
            /The selected Wizard session is no longer available/,
        );
        await refreshResponder;
        await actionResponder;

        const state = client.getState();
        assert.equal(state.connected, false);
        assert.equal(state.activeInstances.length, 1);
        assert.equal(state.activeInstances[0]?.instance_id, 'replacement-instance');
        assert.equal(store.get(ACTIVE_CONNECTION_KEY), null);
        assert.equal(outputLines.some((line) => line.includes('targeted a missing instance')), true);

        fs.rmSync(tempRoot, { recursive: true, force: true });
        moduleCtor._load = moduleLoad;
    });
});
