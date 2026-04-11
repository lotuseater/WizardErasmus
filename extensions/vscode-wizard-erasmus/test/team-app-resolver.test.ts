import assert from 'node:assert/strict';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { describe, it } from 'node:test';

const moduleCtor = require('module') as { _load: (...args: unknown[]) => unknown };
const moduleLoad = moduleCtor._load.bind(moduleCtor);

function withResolverMocks<T>(
    repoRoot: string,
    run: (resolver: typeof import('../src/team-app-resolver')) => T,
    settings: { mode?: string } = {},
): T {
    const mockVscode = {
        workspace: {
            getConfiguration: () => ({
                get: <R>(key: string, fallback: R) => (key === 'teamApp.mode' && settings.mode ? settings.mode : fallback) as R,
            }),
            workspaceFolders: [],
        },
    };

    moduleCtor._load = function patchedLoad(request: unknown, parent: unknown, isMain: unknown) {
        if (request === 'vscode') {
            return mockVscode;
        }
        if (request === './paths') {
            return {
                defaultWizardSearchRoots: () => [repoRoot],
                findWizardRoot: () => repoRoot,
            };
        }
        return moduleLoad(request, parent, isMain);
    };

    for (const key of Object.keys(require.cache)) {
        if (key.includes('team-app-resolver')) {
            delete require.cache[key];
        }
    }

    const resolver = require('../src/team-app-resolver') as typeof import('../src/team-app-resolver');
    try {
        return run(resolver);
    } finally {
        moduleCtor._load = moduleLoad;
    }
}

describe('team-app resolver', () => {
    it('defaults the extension runtime mode to extension', () => {
        withResolverMocks('/repo', (resolver) => {
            const settings = resolver.loadTeamAppSettings({} as never);
            assert.equal(settings.mode, 'extension');
        });
    });

    it('resolves the extension-local runtime without requiring binaries', () => {
        withResolverMocks('/repo', (resolver) => {
            const runtime = resolver.resolveTeamAppRuntime({} as never);
            assert.equal(runtime.mode, 'extension');
            assert.equal(runtime.executablePath, '');
            assert.equal(runtime.repoRoot, '/repo');
        });
    });

    it('builds isolated automation paths', () => {
        withResolverMocks('/repo', (resolver) => {
            const paths = resolver.buildAutomationPaths('_demo', '/tmp/wizard-harness');
            assert.equal(paths.automationPrefix, '_demo');
            assert.equal(paths.artifactDir, path.join('/tmp/wizard-harness', '_demo', 'transient'));
            assert.equal(paths.runArtifactDir, path.join('/tmp/wizard-harness', '_demo', 'runs'));
            assert.equal(paths.cmdPath, path.join('/tmp/wizard-harness', '_demo', 'transient', '_demo_cmd.json'));
        });
    });

    it('reads active instances from the beacon file', () => {
        const tempRoot = fs.mkdtempSync(path.join(os.tmpdir(), 'wizard-resolver-'));
        const beaconDir = path.join(tempRoot, 'wizard_team_app');
        fs.mkdirSync(beaconDir, { recursive: true });
        const beaconPath = path.join(beaconDir, 'active_instances.json');
        fs.writeFileSync(beaconPath, JSON.stringify([
            {
                runtime_mode: 'console',
                instance_id: 'instance-1',
                session_id: 'session-1',
                automation_prefix: '_auto_1',
                pid: 123,
                hwnd: 456,
                phase: 'running',
                cmd_path: '/tmp/a_cmd.json',
                resp_path: '/tmp/a_resp.jsonl',
                events_path: '/tmp/a_events.jsonl',
                artifact_dir: '/tmp/a',
                run_artifact_dir: '/tmp/a/runs',
                run_log_path: '/tmp/a/run.log',
                restore_state_path: '/tmp/a/restore.json',
                heartbeat_ts: 99,
                last_activity_ts: 100
            }
        ]), 'utf-8');

        const originalTmpdir = os.tmpdir;
        (os as typeof os & { tmpdir: () => string }).tmpdir = () => tempRoot;

        try {
            withResolverMocks('/repo', (resolver) => {
                const entries = resolver.readActiveInstances();
                assert.equal(entries.length, 1);
                assert.equal(entries[0].runtime_mode, 'console');
                assert.equal(entries[0].instance_id, 'instance-1');
                assert.equal(entries[0].cmd_path, '/tmp/a_cmd.json');
            });
        } finally {
            (os as typeof os & { tmpdir: () => string }).tmpdir = originalTmpdir;
            fs.rmSync(tempRoot, { recursive: true, force: true });
        }
    });

    it('still resolves console explicitly when requested', () => {
        const repoRoot = fs.mkdtempSync(path.join(os.tmpdir(), 'wizard-resolver-auto-'));
        fs.mkdirSync(path.join(repoRoot, 'build-host'), { recursive: true });
        fs.writeFileSync(path.join(repoRoot, 'build-host', 'wizard_team_app_console'), '', 'utf-8');
        fs.writeFileSync(path.join(repoRoot, 'build-host', 'wizard_team_app'), '', 'utf-8');

        withResolverMocks(repoRoot, (resolver) => {
            const runtime = resolver.resolveTeamAppRuntime({} as never);
            assert.equal(runtime.mode, 'console');
            assert.match(runtime.executablePath, /wizard_team_app_console$/);
        }, { mode: 'console' });

        fs.rmSync(repoRoot, { recursive: true, force: true });
    });
});
