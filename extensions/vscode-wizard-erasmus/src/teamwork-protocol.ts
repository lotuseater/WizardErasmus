export interface TeamworkProtocolEntry {
    key: string;
    priority: 'critical' | 'high' | 'medium';
    value: string;
}

export function buildTeamworkProtocolEntries(): TeamworkProtocolEntry[] {
    return [
        {
            key: 'protocol_dual_directors',
            priority: 'critical',
            value: 'Wizard Erasmus and Fenrus are the two directors of the team when Fenrus is available. Wizard has the lead voice, about 60%, and distributes subtasks. Fenrus has the remaining 40% to challenge assumptions, tighten sequencing, and patch weak plans before execution.',
        },
        {
            key: 'protocol_fenrus_role',
            priority: 'critical',
            value: 'Fenrus is the standing co-director reviewer/overseer when available: after Wizard\'s first draft, Fenrus challenges the plan briefly, adds missing constraints, and the final plan is approved jointly after a few limited exchanges.',
        },
        {
            key: 'protocol_fenrus_authority',
            priority: 'high',
            value: 'During execution, Fenrus watches for drift, weak verification, wrong sequencing, and bad approaches. Fenrus may redirect a worker, ask them to stop and improve, or take the fix directly and then tell the worker what was wrong and what changed.',
        },
        {
            key: 'protocol_director_cross_check',
            priority: 'high',
            value: 'Wizard and Fenrus periodically check each other\'s decisions. If one of them is missing a risk, making a weak sequencing call, or pushing the wrong approach, the other should say so directly and correct the plan or execution.',
        },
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
    return 'dual directors with Wizard lead voice, Fenrus joint plan approval, capability check, evidence card, bounded handoff, and escalation after repeated fallback turns';
}
