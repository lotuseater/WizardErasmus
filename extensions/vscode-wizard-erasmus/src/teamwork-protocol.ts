export interface TeamworkProtocolEntry {
    key: string;
    priority: 'critical' | 'high' | 'medium';
    value: string;
}

export function buildTeamworkProtocolEntries(): TeamworkProtocolEntry[] {
    return [
        {
            key: 'protocol_capability_check',
            priority: 'critical',
            value: 'Startup check: confirm repo root, list available/missing tools, and state the first verification command before editing.',
        },
        {
            key: 'protocol_completion_evidence',
            priority: 'high',
            value: 'Before claiming done: list changed files, commands/tests run, results, and any remaining risks or blockers.',
        },
        {
            key: 'protocol_handoff_summary',
            priority: 'high',
            value: 'Handoff in at most 6 bullets: goal, current facts, failing command/output, next step, and open risks.',
        },
        {
            key: 'protocol_escalation',
            priority: 'medium',
            value: 'Escalate or restart after 2 turns of tool-access confusion, manual fallback loops, or capability chatter without repo progress.',
        },
    ];
}

export function summarizeTeamworkProtocol(): string {
    return 'capability check, evidence card, bounded handoff, and escalation after repeated fallback turns';
}
