import * as fs from 'fs';
import * as os from 'os';
import * as path from 'path';
import * as vscode from 'vscode';

import { defaultWizardSearchRoots, findWizardRoot } from './paths';
import {
    TeamAppActiveInstance,
    TeamAppAutomationPaths,
    TeamAppModeSetting,
    TeamAppRuntimeMode,
    TeamAppResolvedRuntime,
} from './team-app-types';

export interface TeamAppExtensionSettings {
    projectRoot?: string;
    pythonPath: string;
    mode: TeamAppModeSetting;
    standalonePath?: string;
    consolePath?: string;
    artifactRoot?: string;
}

function existingFile(candidate: string | undefined): string | undefined {
    if (!candidate) {
        return undefined;
    }
    const resolved = path.resolve(candidate);
    return fs.existsSync(resolved) ? resolved : undefined;
}

function candidateRoots(repoRoot: string): string[] {
    return [
        path.join(repoRoot, 'build-mac', 'debug'),
        path.join(repoRoot, 'build-mac', 'release'),
        path.join(repoRoot, 'build-mac'),
        path.join(repoRoot, 'build-host', 'debug'),
        path.join(repoRoot, 'build-host', 'release'),
        path.join(repoRoot, 'build-host'),
        path.join(repoRoot, 'build'),
    ];
}

function macStandaloneCandidates(repoRoot: string): string[] {
    return candidateRoots(repoRoot).flatMap((root) => ([
        path.join(root, 'wizard_team_app.app', 'Contents', 'MacOS', 'wizard_team_app'),
        path.join(root, 'src', 'team_app', 'wizard_team_app.app', 'Contents', 'MacOS', 'wizard_team_app'),
    ]));
}

function consoleCandidates(repoRoot: string): string[] {
    const base = process.platform === 'win32' ? 'wizard_team_app_console.exe' : 'wizard_team_app_console';
    return candidateRoots(repoRoot).flatMap((root) => ([
        path.join(root, base),
        path.join(root, 'src', 'team_app', base),
    ]));
}

function standaloneCandidates(repoRoot: string): string[] {
    if (process.platform === 'darwin') {
        return macStandaloneCandidates(repoRoot);
    }
    const base = process.platform === 'win32' ? 'wizard_team_app.exe' : 'wizard_team_app';
    return candidateRoots(repoRoot).flatMap((root) => ([
        path.join(root, base),
        path.join(root, 'src', 'team_app', base),
    ]));
}

function firstExisting(candidates: string[]): string | undefined {
    for (const candidate of candidates) {
        if (fs.existsSync(candidate)) {
            return candidate;
        }
    }
    return undefined;
}

function pathWithinRoot(candidatePath: string | undefined, rootPath: string): boolean {
    if (!candidatePath) {
        return false;
    }
    const relative = path.relative(rootPath, path.resolve(candidatePath));
    return relative === '' || (!relative.startsWith('..') && !path.isAbsolute(relative));
}

export function filterActiveInstancesForArtifactRoot(
    entries: TeamAppActiveInstance[],
    artifactRoot?: string,
): TeamAppActiveInstance[] {
    if (!artifactRoot) {
        return entries;
    }
    const resolvedRoot = path.resolve(artifactRoot);
    return entries.filter((entry) => (
        pathWithinRoot(entry.artifact_dir, resolvedRoot)
        || pathWithinRoot(entry.cmd_path, resolvedRoot)
        || pathWithinRoot(entry.resp_path, resolvedRoot)
        || pathWithinRoot(entry.events_path, resolvedRoot)
        || pathWithinRoot(entry.run_artifact_dir, resolvedRoot)
        || pathWithinRoot(entry.restore_state_path, resolvedRoot)
    ));
}

export function loadTeamAppSettings(context: vscode.ExtensionContext): TeamAppExtensionSettings {
    const config = vscode.workspace.getConfiguration('wizard-erasmus');
    return {
        projectRoot: config.get<string>('projectRoot') || undefined,
        pythonPath: config.get<string>('pythonPath', 'python'),
        mode: config.get<TeamAppModeSetting>('teamApp.mode', 'extension'),
        standalonePath: config.get<string>('teamApp.standalonePath') || undefined,
        consolePath: config.get<string>('teamApp.consolePath') || undefined,
        artifactRoot: config.get<string>('teamApp.harnessArtifactRoot') || undefined,
    };
}

export function resolveTeamAppRuntime(context: vscode.ExtensionContext): TeamAppResolvedRuntime {
    const settings = loadTeamAppSettings(context);
    const workspaceFolders = (vscode.workspace.workspaceFolders || []).map((folder) => folder.uri.fsPath);
    const repoRoot = findWizardRoot(defaultWizardSearchRoots(
        context.extensionPath,
        workspaceFolders,
        settings.projectRoot,
    ));

    if (!repoRoot) {
        throw new Error('Could not locate the Wizard Erasmus repository root.');
    }

    const explicitStandalone = existingFile(settings.standalonePath);
    const explicitConsole = existingFile(settings.consolePath);
    const detectedStandalone = explicitStandalone || firstExisting(standaloneCandidates(repoRoot));
    const detectedConsole = explicitConsole || firstExisting(consoleCandidates(repoRoot));

    const useMode = settings.mode === 'auto'
        ? 'extension'
        : settings.mode;

    if (useMode === 'extension') {
        return {
            repoRoot,
            mode: 'extension',
            executablePath: '',
            standalonePath: detectedStandalone,
            consolePath: detectedConsole,
            artifactRoot: settings.artifactRoot,
        };
    }

    if (useMode === 'standalone') {
        if (!detectedStandalone) {
            throw new Error('The standalone Wizard runtime was requested but no executable was found.');
        }
        return {
            repoRoot,
            mode: 'standalone',
            executablePath: detectedStandalone,
            standalonePath: detectedStandalone,
            consolePath: detectedConsole,
            artifactRoot: settings.artifactRoot,
        };
    }

    if (!detectedConsole) {
        if (detectedStandalone) {
            return {
                repoRoot,
                mode: 'standalone',
                executablePath: detectedStandalone,
                standalonePath: detectedStandalone,
                consolePath: detectedConsole,
                artifactRoot: settings.artifactRoot,
            };
        }
        throw new Error('The Wizard console runtime was requested but no executable was found.');
    }

    return {
        repoRoot,
        mode: 'console',
        executablePath: detectedConsole,
        standalonePath: detectedStandalone,
        consolePath: detectedConsole,
        artifactRoot: settings.artifactRoot,
    };
}

export function makeAutomationPrefix(tag = 'vscode'): string {
    return `_wizard_ext_${tag}_${process.pid}_${Date.now().toString(36)}`;
}

export function buildAutomationPaths(prefix: string, artifactRootOverride?: string): TeamAppAutomationPaths {
    const artifactRoot = artifactRootOverride
        ? path.resolve(artifactRootOverride)
        : path.join(os.tmpdir(), 'wizard_vscode_extension');
    const rootDir = path.join(artifactRoot, prefix);
    const artifactDir = path.join(rootDir, 'transient');
    const runArtifactDir = path.join(rootDir, 'runs');
    const sharedRunArtifactRoot = path.join(artifactRoot, 'shared_runs');

    return {
        automationPrefix: prefix,
        rootDir,
        artifactDir,
        runArtifactDir,
        sharedRunArtifactRoot,
        cmdPath: path.join(artifactDir, `${prefix}_cmd.json`),
        respPath: path.join(artifactDir, `${prefix}_resp.jsonl`),
        eventsPath: path.join(artifactDir, `${prefix}_events.jsonl`),
    };
}

export function activeBeaconPath(): string {
    return path.join(os.tmpdir(), 'wizard_team_app', 'active_instances.json');
}

export function readActiveInstances(): TeamAppActiveInstance[] {
    const beacon = activeBeaconPath();
    if (!fs.existsSync(beacon)) {
        return [];
    }
    try {
        const payload = JSON.parse(fs.readFileSync(beacon, 'utf-8'));
        if (!Array.isArray(payload)) {
            return [];
        }
        return payload
            .filter((entry): entry is Record<string, unknown> => !!entry && typeof entry === 'object')
            .map((entry) => ({
                runtime_mode: (entry.runtime_mode === 'console' ? 'console' : 'standalone') as TeamAppRuntimeMode,
                instance_id: typeof entry.instance_id === 'string' ? entry.instance_id : '',
                session_id: typeof entry.session_id === 'string' ? entry.session_id : '',
                automation_prefix: typeof entry.automation_prefix === 'string' ? entry.automation_prefix : '',
                pid: typeof entry.pid === 'number' ? entry.pid : 0,
                hwnd: typeof entry.hwnd === 'number' ? entry.hwnd : 0,
                phase: typeof entry.phase === 'string' ? entry.phase : '',
                cmd_path: typeof entry.cmd_path === 'string' ? entry.cmd_path : '',
                resp_path: typeof entry.resp_path === 'string' ? entry.resp_path : '',
                events_path: typeof entry.events_path === 'string' ? entry.events_path : '',
                artifact_dir: typeof entry.artifact_dir === 'string' ? entry.artifact_dir : '',
                run_artifact_dir: typeof entry.run_artifact_dir === 'string' ? entry.run_artifact_dir : '',
                run_log_path: typeof entry.run_log_path === 'string' ? entry.run_log_path : '',
                restore_state_path: typeof entry.restore_state_path === 'string' ? entry.restore_state_path : '',
                heartbeat_ts: typeof entry.heartbeat_ts === 'number' ? entry.heartbeat_ts : 0,
                last_activity_ts: typeof entry.last_activity_ts === 'number' ? entry.last_activity_ts : 0,
            }))
            .filter((entry) => entry.cmd_path && entry.resp_path);
    } catch {
        return [];
    }
}
