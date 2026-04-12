import { TeamAppAgentNode } from './team-app-types';

export interface TeamAppAgentProgressCounts {
    total: number;
    attention: number;
    active: number;
    blocked: number;
    completed: number;
    waiting: number;
}

export function flattenAgentTree(agents: TeamAppAgentNode[]): TeamAppAgentNode[] {
    const flattened: TeamAppAgentNode[] = [];
    const visit = (items: TeamAppAgentNode[]) => {
        for (const item of items) {
            flattened.push(item);
            visit(item.children);
        }
    };
    visit(agents);
    return flattened;
}

export function normalizeAgentStatus(status: string): string {
    return status.trim().toLowerCase();
}

export function isCompletedAgentStatus(status: string): boolean {
    return new Set(['done', 'completed', 'complete', 'finished']).has(normalizeAgentStatus(status));
}

export function isBlockedAgentStatus(status: string): boolean {
    return new Set(['paused', 'error', 'blocked', 'stuck', 'failed']).has(normalizeAgentStatus(status));
}

export function isActiveAgentStatus(status: string): boolean {
    return new Set([
        'working',
        'running',
        'reviewing',
        'supervising',
        'synthesizing',
        'assigned',
        'planning',
    ]).has(normalizeAgentStatus(status));
}

export function countAgentProgress(agents: TeamAppAgentNode[]): TeamAppAgentProgressCounts {
    const flattened = flattenAgentTree(agents);
    return {
        total: flattened.length,
        attention: flattened.filter((agent) => agent.needsAttention).length,
        active: flattened.filter((agent) => isActiveAgentStatus(agent.status)).length,
        blocked: flattened.filter((agent) => agent.needsAttention || isBlockedAgentStatus(agent.status)).length,
        completed: flattened.filter((agent) => isCompletedAgentStatus(agent.status)).length,
        waiting: flattened.filter((agent) => agent.waitingForServer).length,
    };
}
