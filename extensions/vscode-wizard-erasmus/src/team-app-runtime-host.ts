import * as fsp from 'fs/promises';
import { spawn } from 'child_process';
import * as vscode from 'vscode';

import {
    buildAutomationPaths,
    filterActiveInstancesForArtifactRoot,
    loadTeamAppSettings,
    makeAutomationPrefix,
    readActiveInstances,
    resolveTeamAppRuntime,
} from './team-app-resolver';
import {
    TeamAppActiveInstance,
    TeamAppResolvedRuntime,
    TeamAppStoredConnection,
} from './team-app-types';

const DEFAULT_BEACON_STALE_MS = 15_000;

function beaconStaleMs(): number {
    const raw = (process.env.WIZARD_TEAM_APP_BEACON_STALE_MS || '').trim();
    if (!raw) {
        return DEFAULT_BEACON_STALE_MS;
    }
    const parsed = Number.parseInt(raw, 10);
    return Number.isFinite(parsed) && parsed > 0 ? parsed : DEFAULT_BEACON_STALE_MS;
}

function isFreshBeaconEntry(entry: TeamAppActiveInstance, nowMs: number, staleMs: number): boolean {
    const heartbeat = entry.heartbeat_ts || 0;
    if (heartbeat <= 0) {
        return true;
    }
    if (nowMs <= heartbeat) {
        return true;
    }
    return nowMs - heartbeat <= staleMs;
}

export interface TeamAppRuntimeHost {
    artifactRootOverride(): string | undefined;
    resolveRuntime(): TeamAppResolvedRuntime;
    listActiveInstances(): TeamAppActiveInstance[];
    launchRuntime(): Promise<TeamAppStoredConnection>;
}

export class FileTeamAppRuntimeHost implements TeamAppRuntimeHost {
    constructor(private readonly context: vscode.ExtensionContext) {}

    artifactRootOverride(): string | undefined {
        try {
            return this.resolveRuntime().artifactRoot;
        } catch {
            return loadTeamAppSettings(this.context).artifactRoot;
        }
    }

    resolveRuntime(): TeamAppResolvedRuntime {
        return resolveTeamAppRuntime(this.context);
    }

    listActiveInstances(): TeamAppActiveInstance[] {
        const nowMs = Date.now();
        const staleMs = beaconStaleMs();
        return filterActiveInstancesForArtifactRoot(
            readActiveInstances(),
            this.artifactRootOverride(),
        )
            .filter((entry) => isFreshBeaconEntry(entry, nowMs, staleMs))
            .sort((left, right) => (right.heartbeat_ts || 0) - (left.heartbeat_ts || 0));
    }

    async launchRuntime(): Promise<TeamAppStoredConnection> {
        const runtime = this.resolveRuntime();
        if (runtime.mode === 'extension') {
            throw new Error('The extension-local Wizard runtime does not launch an external process.');
        }
        const automationPrefix = makeAutomationPrefix(runtime.mode);
        const automation = buildAutomationPaths(automationPrefix, runtime.artifactRoot);

        await Promise.all([
            fsp.mkdir(automation.artifactDir, { recursive: true }),
            fsp.mkdir(automation.runArtifactDir, { recursive: true }),
            fsp.mkdir(automation.sharedRunArtifactRoot, { recursive: true }),
        ]);

        const env = {
            ...process.env,
            WIZARD_TEAM_APP_AUTOMATION_PREFIX: automationPrefix,
            WIZARD_TEAM_APP_HEADLESS_PROMPTS: '1',
            WIZARD_TEAM_APP_NO_ACTIVATE: '1',
            WIZARD_TEAM_APP_KEEP_AUTOMATION_ARTIFACTS: '1',
            WIZARD_TEAM_APP_TEMP_DIR: automation.artifactDir,
            WIZARD_TEAM_APP_RUN_ARTIFACT_DIR: automation.runArtifactDir,
            WIZARD_TEAM_APP_RUN_ARTIFACT_ROOT: automation.sharedRunArtifactRoot,
        };

        const child = spawn(runtime.executablePath, [], {
            cwd: runtime.repoRoot,
            env,
            detached: true,
            stdio: 'ignore',
        });
        child.unref();

        return {
            ...automation,
            repoRoot: runtime.repoRoot,
            runtimeMode: runtime.mode,
            runtimePath: runtime.executablePath,
            pid: child.pid,
        };
    }
}
