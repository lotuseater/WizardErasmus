import type { TeamData } from './team-model';

export const DEFAULT_FENRUS_NAME = 'Fenrus';
export const DEFAULT_FENRUS_ROLE = 'reviewer';
export const FENRUS_TEAM_SUBTASK = 'Act as Wizard\'s standing second-in-command: challenge plans, approve the final plan jointly, and redirect, stop, or fix worker issues.';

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
        '1. Wizard draft: goal, worker split, sequencing, and top risks.',
        '2. Fenrus reply: objections, missing constraints, changes, or stop conditions.',
        '3. Wizard resolution: accepted changes, rejected changes, and patched plan.',
        '4. Final approval: stop after a short exchange once Wizard and Fenrus have one common plan.',
        `Limits: at most ${maxRounds} rounds total and ${maxBulletsPerTurn} bullets per side per turn.`,
        'Stop once the final plan is clear and approved jointly.',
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
        '1. You are the second most important member after Wizard and should be present for every team when available.',
        '2. Review Wizard\'s initial draft before workers commit and argue briefly when there are missing risks, owners, sequencing, or stop conditions.',
        '3. Work with Wizard for a few short exchanges until one common plan is approved.',
        '4. Oversee workers during execution: look for drift, weak reasoning, missing verification, duplicate work, or bad sequencing.',
        '5. If a worker is wrong, tell them exactly what is wrong, how to change approach, and when to stop the current line of work.',
        '6. If the fix is faster or clearer for you to do directly, take the fix yourself and then tell the worker what was wrong and what changed.',
        '',
        buildFenrusProtocolText(options.maxRounds, options.maxBulletsPerTurn),
        '',
        'Known subtasks:',
        subtasks,
        '',
        'Authority:',
        '1. You may redirect a worker, pause a bad approach, ask for stronger verification, or take over a fix when necessary.',
        '2. Be explicit when you are approving the common plan, redirecting a worker, or taking ownership of a fix.',
        '',
        'Output style: brief headings, direct bullets, no filler.',
    ].join('\n');
}
