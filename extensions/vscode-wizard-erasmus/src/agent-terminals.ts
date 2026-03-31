import * as vscode from 'vscode';
import { AgentInfo, getAgentId, isFenrusAgent } from './team-model';

// ── ANSI helpers ────────────────────────────────────────────────────

const ESC = '\x1b';
const CYAN = `${ESC}[36m`;
const YELLOW = `${ESC}[33m`;
const GREEN = `${ESC}[32m`;
const BOLD = `${ESC}[1m`;
const DIM = `${ESC}[2m`;
const RESET = `${ESC}[0m`;

// ── ASCII Art Banners ───────────────────────────────────────────────

export const WIZARD_BANNER = [
    `${CYAN}${BOLD}`,
    '        /\\',
    '       /  \\       WIZARD ERASMUS',
    '      / ** \\      Lead Director & Orchestrator',
    '     /______\\     "Knowledge is the greatest magic."',
    `${RESET}`,
].join('\n');

export const FENRUS_BANNER = [
    `${YELLOW}${BOLD}`,
    '      /\\_/\\        F E N R U S',
    '     ( o.o )       Co-Director & Reviewer',
    '      > ^ <        "I see what you missed, Wizard."',
    `${RESET}`,
].join('\n');

export function workerBanner(name: string, subtask: string): string {
    const crop = (s: string, n: number) => s.length > n ? s.substring(0, n - 3) + '...' : s;
    return [
        `${GREEN}${BOLD}`,
        `  Agent: ${crop(name, 50)}`,
        `  Task:  ${crop(subtask, 50)}`,
        `${RESET}`,
    ].join('\n');
}

// ── Shell-safe quoting ──────────────────────────────────────────────

/** Build a CLI launch command with an embedded prompt.
 *  For Claude: `claude -p "escaped instruction"`
 *  For Codex:  `codex "escaped instruction"`
 *  The instruction is shell-escaped for both PowerShell and bash.
 */
export function buildLaunchWithPrompt(cli: string, instruction?: string): string {
    if (!instruction) {
        return cli;
    }

    // Collapse multi-line instruction into a single line
    const oneLine = instruction.replace(/\r?\n/g, ' ').replace(/\s+/g, ' ').trim();
    // Truncate to avoid shell limits (max ~4000 chars for Windows)
    const truncated = oneLine.length > 3500 ? oneLine.substring(0, 3500) + '...' : oneLine;
    // Escape for shell: replace double quotes and backticks
    const escaped = truncated.replace(/"/g, '\\"').replace(/`/g, '\\`').replace(/\$/g, '\\$');

    const binary = cli.trim().split(/\s/)[0].toLowerCase();
    if (binary === 'claude') {
        // Claude CLI: -p sends a prompt in print mode, --verbose keeps output visible
        return `claude -p "${escaped}"`;
    }
    // Codex and other CLIs: pass as first positional argument
    return `${cli} "${escaped}"`;
}

// ── Terminal Manager ────────────────────────────────────────────────

export class AgentTerminalManager implements vscode.Disposable {
    private readonly terminals = new Map<string, vscode.Terminal>();
    private readonly disposables: vscode.Disposable[] = [];

    constructor() {
        this.disposables.push(
            vscode.window.onDidCloseTerminal((closed) => {
                for (const [key, terminal] of this.terminals) {
                    if (terminal === closed) {
                        this.terminals.delete(key);
                        break;
                    }
                }
            }),
        );
    }

    dispose(): void {
        for (const d of this.disposables) {
            d.dispose();
        }
        this.terminals.clear();
    }

    hasTerminal(agentId: string): boolean {
        const t = this.terminals.get(agentId);
        if (t && t.exitStatus !== undefined) {
            this.terminals.delete(agentId);
            return false;
        }
        return Boolean(t);
    }

    focusTerminal(agentId: string): boolean {
        const t = this.terminals.get(agentId);
        if (!t || t.exitStatus !== undefined) {
            this.terminals.delete(agentId);
            return false;
        }
        t.show(false);
        return true;
    }

    createFenrusTerminal(launchCommand: string, cwd?: string, instruction?: string): vscode.Terminal {
        if (this.hasTerminal('fenrus')) {
            return this.terminals.get('fenrus')!;
        }
        const engine = launchCommand.trim().split(/\s/)[0] || 'unknown';
        const terminal = vscode.window.createTerminal({
            name: `\u{1F400} Fenrus [${engine}]`,
            message: FENRUS_BANNER,
            cwd,
            iconPath: new vscode.ThemeIcon('hubot'),
            color: new vscode.ThemeColor('terminal.ansiYellow'),
        });
        this.terminals.set('fenrus', terminal);

        // Launch CLI with instruction embedded in the command
        const cmd = buildLaunchWithPrompt(launchCommand, instruction);
        terminal.sendText(cmd, true);

        return terminal;
    }

    createWorkerTerminal(agentId: string, options: {
        name: string;
        subtask?: string;
        launchCommand?: string;
        cwd?: string;
    }): vscode.Terminal {
        if (this.hasTerminal(agentId)) {
            return this.terminals.get(agentId)!;
        }

        const cli = options.launchCommand || 'claude';
        const engine = cli.trim().split(/\s/)[0];
        const banner = workerBanner(
            options.name,
            options.subtask || 'Awaiting assignment',
        );

        const terminal = vscode.window.createTerminal({
            name: `\u{1F916} ${options.name}`,
            message: banner,
            cwd: options.cwd,
            iconPath: new vscode.ThemeIcon('symbol-event'),
            color: new vscode.ThemeColor('terminal.ansiGreen'),
        });
        this.terminals.set(agentId, terminal);

        // Launch CLI with subtask as the prompt
        const cmd = buildLaunchWithPrompt(cli, options.subtask);
        terminal.sendText(cmd, true);

        return terminal;
    }

    resolveAgentId(agent: AgentInfo, fenrusName: string): string {
        if (isFenrusAgent(agent, fenrusName)) {
            return 'fenrus';
        }
        if (agent.role === 'overseer') {
            return 'wizard-erasmus';
        }
        return getAgentId(agent);
    }
}
