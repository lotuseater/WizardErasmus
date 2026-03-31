/**
 * CLI Bridge — file-based IPC for Claude Code to interact with the plugin.
 *
 * State file:   <projectRoot>/.wizard-state.json  — dumped on every tree refresh
 * Command file: <projectRoot>/.wizard-cmd.json    — Claude writes, plugin reads & executes
 * Result file:  <projectRoot>/.wizard-result.json — plugin writes the command result
 *
 * This eliminates the need for DAB/OCR — Claude just reads/writes JSON files.
 */

import * as fs from 'fs';
import * as path from 'path';
import * as vscode from 'vscode';

import { AgentInfo, TeamData, TeamSnapshot } from './team-model';

// ── State dump ─────────────────────────────────────────────────────

export interface PluginState {
    ts: string;
    status: 'ok' | 'error' | 'empty';
    error?: string;
    teamCount: number;
    teams: Array<{
        id: string;
        name: string;
        status: string;
        task: string;
        memberCount: number;
        members: Array<{
            id: string;
            role: string;
            status: string;
            subtask: string;
        }>;
    }>;
    runtime?: {
        fenrusEnabled: boolean;
        fenrusAvailable: boolean;
        recoveryEnabled: boolean;
    };
}

export function snapshotToState(snapshot: TeamSnapshot | undefined, error?: string): PluginState {
    if (error || !snapshot) {
        return {
            ts: new Date().toISOString(),
            status: 'error',
            error: error || 'Snapshot unavailable',
            teamCount: 0,
            teams: [],
        };
    }

    const teams = (snapshot.teams || []).map((team) => flattenTeam(team)).flat();

    return {
        ts: new Date().toISOString(),
        status: teams.length > 0 ? 'ok' : 'empty',
        teamCount: teams.length,
        teams,
        runtime: snapshot.runtime ? {
            fenrusEnabled: snapshot.runtime.fenrusEnabled || false,
            fenrusAvailable: snapshot.runtime.fenrusAvailable || false,
            recoveryEnabled: snapshot.runtime.recoveryEnabled || false,
        } : undefined,
    };
}

function flattenTeam(team: TeamData): PluginState['teams'] {
    const members = (team.members || []).map((m: AgentInfo) => ({
        id: m.instance_id || m.id || '',
        role: m.role || 'worker',
        status: m.status || 'assigned',
        subtask: m.subtask || '',
    }));
    const result: PluginState['teams'] = [{
        id: team.id,
        name: team.name,
        status: team.status,
        task: team.task,
        memberCount: members.length,
        members,
    }];
    for (const sub of team.sub_teams || []) {
        result.push(...flattenTeam(sub));
    }
    return result;
}

// ── File I/O ───────────────────────────────────────────────────────

function stateFilePath(projectRoot: string): string {
    return path.join(projectRoot, '.wizard-state.json');
}

function cmdFilePath(projectRoot: string): string {
    return path.join(projectRoot, '.wizard-cmd.json');
}

function resultFilePath(projectRoot: string): string {
    return path.join(projectRoot, '.wizard-result.json');
}

export function dumpState(projectRoot: string, state: PluginState): void {
    try {
        fs.writeFileSync(stateFilePath(projectRoot), JSON.stringify(state, null, 2));
    } catch {
        // Non-critical — best effort
    }
}

export function writeResult(projectRoot: string, result: Record<string, unknown>): void {
    try {
        fs.writeFileSync(resultFilePath(projectRoot), JSON.stringify({ ts: new Date().toISOString(), ...result }, null, 2));
    } catch {
        // Non-critical
    }
}

// ── Command watcher ────────────────────────────────────────────────

export interface CmdHandler {
    // eslint-disable-next-line @typescript-eslint/no-explicit-any
    (action: string, args: Record<string, unknown>): Promise<any>;
}

export class CliBridge implements vscode.Disposable {
    private watcher: fs.FSWatcher | undefined;
    private processing = false;

    constructor(
        private readonly projectRoot: string,
        private readonly handler: CmdHandler,
        private readonly log: (msg: string) => void,
    ) {
        this.startWatcher();
        // Process any command that was already waiting
        void this.processCmd();
    }

    dispose(): void {
        this.watcher?.close();
    }

    dumpState(state: PluginState): void {
        dumpState(this.projectRoot, state);
    }

    private startWatcher(): void {
        const cmdPath = cmdFilePath(this.projectRoot);
        try {
            // Watch the directory for the command file
            const dir = path.dirname(cmdPath);
            const basename = path.basename(cmdPath);
            this.watcher = fs.watch(dir, (event, filename) => {
                if (filename === basename && event === 'rename') {
                    void this.processCmd();
                }
            });
        } catch {
            // Watcher not critical
        }
    }

    private async processCmd(): Promise<void> {
        if (this.processing) { return; }
        this.processing = true;

        const cmdPath = cmdFilePath(this.projectRoot);
        try {
            if (!fs.existsSync(cmdPath)) { return; }
            const raw = fs.readFileSync(cmdPath, 'utf8');
            fs.unlinkSync(cmdPath);

            const cmd = JSON.parse(raw) as { action: string; [key: string]: unknown };
            this.log(`CLI bridge: ${cmd.action}`);

            const result = await this.handler(cmd.action, cmd);
            writeResult(this.projectRoot, { action: cmd.action, ...result });
        } catch (error) {
            const msg = error instanceof Error ? error.message : String(error);
            writeResult(this.projectRoot, { action: 'error', error: msg });
        } finally {
            this.processing = false;
        }
    }
}
