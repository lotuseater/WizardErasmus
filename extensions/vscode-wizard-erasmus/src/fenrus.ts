import type { TeamData } from './team-model';

export const DEFAULT_FENRUS_NAME = 'Fenrus';
export const DEFAULT_FENRUS_ROLE = 'reviewer';
export const FENRUS_TEAM_SUBTASK = 'Review Wizard plans, challenge weak assumptions, and redirect or fix team issues.';

export interface FenrusPromptOptions {
    teamId: string;
    teamName: string;
    task: string;
    subtasks: string[];
    fenrusName?: string;
    maxRounds?: number;
    maxBulletsPerTurn?: number;
}

export function buildFenrusProtocolText(maxRounds = 2, maxBulletsPerTurn = 3): string {
    return [
        'Plan Protocol:',
        '1. Wizard draft: goal, worker split, and top risks.',
        '2. Fenrus reply: objections, missing constraints, and a patched plan.',
        '3. Wizard resolution: accepted changes, rejected changes, and final plan.',
        `Limits: at most ${maxRounds} rounds total and ${maxBulletsPerTurn} bullets per side per turn.`,
        'Stop once the final plan is clear.',
    ].join('\n');
}

export function collectTeamSubtasks(team: TeamData): string[] {
    return (team.context || [])
        .filter((item) => item.key.startsWith('subtask_'))
        .sort((left, right) => left.key.localeCompare(right.key))
        .map((item) => item.value)
        .filter(Boolean);
}

export function buildFenrusInitialInstruction(options: FenrusPromptOptions): string {
    const fenrusName = options.fenrusName || DEFAULT_FENRUS_NAME;
    const subtasks = options.subtasks.length > 0
        ? options.subtasks.map((subtask, index) => `${index + 1}. ${subtask}`).join('\n')
        : '1. Review the task and propose a tighter worker split if needed.';

    return [
        `You are ${fenrusName}, the magic rat oversight partner for Wizard Erasmus.`,
        `Team: ${options.teamName} (${options.teamId})`,
        `Task: ${options.task}`,
        '',
        'Your job:',
        '1. Review Wizard\'s draft plan before workers commit.',
        '2. Argue briefly when there are missing risks, missing owners, or weak sequencing.',
        '3. If the team drifts, tell the specific worker what to fix or take the fix yourself.',
        '',
        buildFenrusProtocolText(options.maxRounds, options.maxBulletsPerTurn),
        '',
        'Known subtasks:',
        subtasks,
        '',
        'Output style: brief headings, direct bullets, no filler.',
    ].join('\n');
}
