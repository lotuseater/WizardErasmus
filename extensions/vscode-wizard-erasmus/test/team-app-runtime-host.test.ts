import assert from 'node:assert/strict';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { describe, it } from 'node:test';

const moduleCtor = require('module') as { _load: (...args: unknown[]) => unknown };
const moduleLoad = moduleCtor._load.bind(moduleCtor);

function loadRuntimeHostModule(overrides: {
    loadTeamAppSettings?: () => unknown;
    readActiveInstances?: () => unknown[];
    resolveTeamAppRuntime?: () => unknown;
    spawn?: (command: string, args: string[], options: Record<string, unknown>) => { pid?: number; unref: () => void };
}) {
    const mockVscode = {};

    moduleCtor._load = function patchedLoad(request: unknown, parent: unknown, isMain: unknown) {
        if (request === 'vscode') {
            return mockVscode;
        }
        if (request === './team-app-resolver') {
            const actualResolver = moduleLoad(request, parent, isMain) as typeof import('../src/team-app-resolver');
            return {
                buildAutomationPaths: actualResolver.buildAutomationPaths,
                filterActiveInstancesForArtifactRoot: actualResolver.filterActiveInstancesForArtifactRoot,
                loadTeamAppSettings: overrides.loadTeamAppSettings || (() => ({
                    artifactRoot: undefined,
                })),
                makeAutomationPrefix: actualResolver.makeAutomationPrefix,
                readActiveInstances: overrides.readActiveInstances || (() => []),
                resolveTeamAppRuntime: overrides.resolveTeamAppRuntime || (() => ({
                    repoRoot: '/repo',
                    mode: 'console',
                    executablePath: '/repo/build-host/wizard_team_app_console',
                    artifactRoot: undefined,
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
        if (key.includes('team-app-runtime-host') || key.includes('team-app-resolver')) {
            delete require.cache[key];
        }
    }

    return require('../src/team-app-runtime-host') as typeof import('../src/team-app-runtime-host');
}

function beaconTimestamps(ageMs = 100, activityAgeMs = Math.max(0, ageMs - 25)) {
    const now = Date.now();
    return {
        heartbeat_ts: now - ageMs,
        last_activity_ts: now - activityAgeMs,
    };
}

describe('team-app runtime host', () => {
    it('filters and sorts active instances by the configured artifact root', () => {
        const tempRoot = fs.mkdtempSync(path.join(os.tmpdir(), 'wizard-runtime-host-'));
        const harnessRoot = path.join(tempRoot, 'harness');
        const foreignRoot = path.join(tempRoot, 'foreign');
        const mod = loadRuntimeHostModule({
            loadTeamAppSettings: () => ({
                artifactRoot: harnessRoot,
            }),
            resolveTeamAppRuntime: () => ({
                repoRoot: '/repo',
                mode: 'console',
                executablePath: '/repo/build-host/wizard_team_app_console',
                artifactRoot: harnessRoot,
            }),
            readActiveInstances: () => [
                {
                    runtime_mode: 'console',
                    instance_id: 'foreign-instance',
                    session_id: 'foreign-session',
                    automation_prefix: 'foreign',
                    pid: 1,
                    hwnd: 0,
                    phase: 'running',
                    cmd_path: path.join(foreignRoot, 'transient', 'cmd.json'),
                    resp_path: path.join(foreignRoot, 'transient', 'resp.jsonl'),
                    events_path: path.join(foreignRoot, 'transient', 'events.jsonl'),
                    artifact_dir: path.join(foreignRoot, 'transient'),
                    run_artifact_dir: path.join(foreignRoot, 'runs'),
                    run_log_path: path.join(foreignRoot, 'runs', 'run.log'),
                    restore_state_path: path.join(foreignRoot, 'runs', 'restore.json'),
                    ...beaconTimestamps(120, 110),
                },
                {
                    runtime_mode: 'console',
                    instance_id: 'harness-instance-older',
                    session_id: 'harness-session-older',
                    automation_prefix: 'older',
                    pid: 2,
                    hwnd: 0,
                    phase: 'running',
                    cmd_path: path.join(harnessRoot, 'older', 'transient', 'cmd.json'),
                    resp_path: path.join(harnessRoot, 'older', 'transient', 'resp.jsonl'),
                    events_path: path.join(harnessRoot, 'older', 'transient', 'events.jsonl'),
                    artifact_dir: path.join(harnessRoot, 'older', 'transient'),
                    run_artifact_dir: path.join(harnessRoot, 'older', 'runs'),
                    run_log_path: path.join(harnessRoot, 'older', 'runs', 'run.log'),
                    restore_state_path: path.join(harnessRoot, 'older', 'runs', 'restore.json'),
                    ...beaconTimestamps(80, 70),
                },
                {
                    runtime_mode: 'console',
                    instance_id: 'harness-instance-newer',
                    session_id: 'harness-session-newer',
                    automation_prefix: 'newer',
                    pid: 3,
                    hwnd: 0,
                    phase: 'running',
                    cmd_path: path.join(harnessRoot, 'newer', 'transient', 'cmd.json'),
                    resp_path: path.join(harnessRoot, 'newer', 'transient', 'resp.jsonl'),
                    events_path: path.join(harnessRoot, 'newer', 'transient', 'events.jsonl'),
                    artifact_dir: path.join(harnessRoot, 'newer', 'transient'),
                    run_artifact_dir: path.join(harnessRoot, 'newer', 'runs'),
                    run_log_path: path.join(harnessRoot, 'newer', 'runs', 'run.log'),
                    restore_state_path: path.join(harnessRoot, 'newer', 'runs', 'restore.json'),
                    ...beaconTimestamps(40, 30),
                },
            ],
        });

        const host = new mod.FileTeamAppRuntimeHost({} as never);
        const entries = host.listActiveInstances();

        assert.deepEqual(entries.map((entry) => entry.instance_id), [
            'harness-instance-newer',
            'harness-instance-older',
        ]);

        fs.rmSync(tempRoot, { recursive: true, force: true });
        moduleCtor._load = moduleLoad;
    });

    it('drops stale beacon entries before presenting active instances', () => {
        const tempRoot = fs.mkdtempSync(path.join(os.tmpdir(), 'wizard-runtime-host-'));
        const harnessRoot = path.join(tempRoot, 'harness');
        const mod = loadRuntimeHostModule({
            loadTeamAppSettings: () => ({
                artifactRoot: harnessRoot,
            }),
            resolveTeamAppRuntime: () => ({
                repoRoot: '/repo',
                mode: 'console',
                executablePath: '/repo/build-host/wizard_team_app_console',
                artifactRoot: harnessRoot,
            }),
            readActiveInstances: () => [
                {
                    runtime_mode: 'console',
                    instance_id: 'stale-instance',
                    session_id: 'stale-session',
                    automation_prefix: 'stale',
                    pid: 1,
                    hwnd: 0,
                    phase: 'running',
                    cmd_path: path.join(harnessRoot, 'stale', 'transient', 'cmd.json'),
                    resp_path: path.join(harnessRoot, 'stale', 'transient', 'resp.jsonl'),
                    events_path: path.join(harnessRoot, 'stale', 'transient', 'events.jsonl'),
                    artifact_dir: path.join(harnessRoot, 'stale', 'transient'),
                    run_artifact_dir: path.join(harnessRoot, 'stale', 'runs'),
                    run_log_path: path.join(harnessRoot, 'stale', 'runs', 'run.log'),
                    restore_state_path: path.join(harnessRoot, 'stale', 'runs', 'restore.json'),
                    ...beaconTimestamps(20_000, 19_000),
                },
                {
                    runtime_mode: 'console',
                    instance_id: 'fresh-instance',
                    session_id: 'fresh-session',
                    automation_prefix: 'fresh',
                    pid: 2,
                    hwnd: 0,
                    phase: 'running',
                    cmd_path: path.join(harnessRoot, 'fresh', 'transient', 'cmd.json'),
                    resp_path: path.join(harnessRoot, 'fresh', 'transient', 'resp.jsonl'),
                    events_path: path.join(harnessRoot, 'fresh', 'transient', 'events.jsonl'),
                    artifact_dir: path.join(harnessRoot, 'fresh', 'transient'),
                    run_artifact_dir: path.join(harnessRoot, 'fresh', 'runs'),
                    run_log_path: path.join(harnessRoot, 'fresh', 'runs', 'run.log'),
                    restore_state_path: path.join(harnessRoot, 'fresh', 'runs', 'restore.json'),
                    ...beaconTimestamps(300, 250),
                },
            ],
        });

        const host = new mod.FileTeamAppRuntimeHost({} as never);
        const entries = host.listActiveInstances();

        assert.deepEqual(entries.map((entry) => entry.instance_id), ['fresh-instance']);

        fs.rmSync(tempRoot, { recursive: true, force: true });
        moduleCtor._load = moduleLoad;
    });

    it('launches the resolved runtime with isolated automation paths', async () => {
        const tempRoot = fs.mkdtempSync(path.join(os.tmpdir(), 'wizard-runtime-host-'));
        const spawned: Array<{ command: string; cwd?: string; env?: Record<string, string> }> = [];
        const mod = loadRuntimeHostModule({
            resolveTeamAppRuntime: () => ({
                repoRoot: '/repo',
                mode: 'console',
                executablePath: '/repo/build-host/wizard_team_app_console',
                artifactRoot: tempRoot,
            }),
            spawn: (command, _args, options) => {
                spawned.push({
                    command,
                    cwd: typeof options.cwd === 'string' ? options.cwd : undefined,
                    env: options.env as Record<string, string>,
                });
                return { pid: 9876, unref() {} };
            },
        });

        const host = new mod.FileTeamAppRuntimeHost({} as never);
        const launched = await host.launchRuntime();

        assert.equal(spawned.length, 1);
        assert.equal(spawned[0]?.command, '/repo/build-host/wizard_team_app_console');
        assert.equal(spawned[0]?.cwd, '/repo');
        assert.equal(launched.runtimeMode, 'console');
        assert.equal(launched.runtimePath, '/repo/build-host/wizard_team_app_console');
        assert.equal(launched.pid, 9876);
        assert.equal(launched.rootDir.startsWith(tempRoot), true);
        assert.equal(spawned[0]?.env?.WIZARD_TEAM_APP_AUTOMATION_PREFIX, launched.automationPrefix);
        assert.equal(spawned[0]?.env?.WIZARD_TEAM_APP_TEMP_DIR, launched.artifactDir);
        assert.equal(fs.existsSync(launched.artifactDir), true);
        assert.equal(fs.existsSync(launched.runArtifactDir), true);
        assert.equal(fs.existsSync(launched.sharedRunArtifactRoot), true);

        fs.rmSync(tempRoot, { recursive: true, force: true });
        moduleCtor._load = moduleLoad;
    });
});
