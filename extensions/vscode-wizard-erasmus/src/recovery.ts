import { AgentInfo, getAgentId, TeamData, TeamSnapshot } from './team-model';
import { RecoveryObservation, RecoverySettings, RecoverySuggestion } from './wizard-service';

interface RecoveryTrackerEntry {
    fingerprint: string;
    lastChangedAt: number;
    staleRefreshes: number;
    noProgressRefreshes: number;
}

export interface RecoveryObservationTarget {
    key: string;
    team: TeamData;
    member: AgentInfo;
    observation: RecoveryObservation;
}

function flattenTeams(teams: TeamData[]): Array<{ team: TeamData; member: AgentInfo }> {
    const result: Array<{ team: TeamData; member: AgentInfo }> = [];
    const visit = (team: TeamData) => {
        for (const member of team.members || []) {
            result.push({ team, member });
        }
        for (const child of team.sub_teams || []) {
            visit(child);
        }
    };

    for (const team of teams) {
        visit(team);
    }

    return result;
}

function buildFingerprint(member: AgentInfo): string {
    return JSON.stringify([
        member.status || member.state || '',
        member.progress || '',
        member.last_output || '',
        member.current_task || '',
        member.subtask || '',
    ]);
}

function isRecoveryCandidate(member: AgentInfo): boolean {
    if (member.role === 'overseer') {
        return false;
    }

    const status = member.status || member.state || 'assigned';
    return !['done', 'replaced', 'paused', 'completed', 'stopped'].includes(status);
}

function isStaleForRecovery(member: AgentInfo, staleMinutes: number, now = Date.now()): boolean {
    const lastChecked = member.last_checked || 0;
    const status = member.status || member.state || 'assigned';
    if (['assigned', 'idle', 'done', 'replaced', 'paused', 'stopped'].includes(status)) {
        return false;
    }

    if (lastChecked > 0) {
        return (now - lastChecked) > (staleMinutes * 60 * 1000);
    }

    return ['working', 'reviewing', 'stuck', 'blocked', 'recovering'].includes(status);
}

export function describeRecoveryAction(action: RecoverySuggestion['action']): string {
    switch (action) {
        case 'read_output':
            return 'Inspect output';
        case 'remind':
            return 'Send reminder';
        case 'restart':
            return 'Restart worker';
        case 'replace':
            return 'Replace worker';
        case 'request_evidence':
            return 'Request evidence';
        case 'pause':
            return 'Pause recovery';
        case 'escalate':
            return 'Escalate';
    }
}

export function fallbackActionForSuggestion(suggestion: RecoverySuggestion): RecoverySuggestion['action'] {
    return suggestion.confidence_level === 'low' ? 'escalate' : suggestion.action;
}

export function timeoutForSuggestion(settings: RecoverySettings, suggestion: RecoverySuggestion): number {
    return suggestion.confidence_level === 'low'
        ? Math.max(settings.notificationTimeoutMs, 5 * 60 * 1000)
        : settings.notificationTimeoutMs;
}

export class RecoveryTracker {
    private readonly entries = new Map<string, RecoveryTrackerEntry>();

    observe(snapshot: TeamSnapshot, settings: RecoverySettings): RecoveryObservationTarget[] {
        const now = snapshot.generatedAt || Date.now();
        const visibleKeys = new Set<string>();
        const targets: RecoveryObservationTarget[] = [];

        for (const { team, member } of flattenTeams(snapshot.teams)) {
            const instanceId = getAgentId(member);
            const key = `${team.id}:${instanceId}`;
            visibleKeys.add(key);

            if (!isRecoveryCandidate(member)) {
                this.entries.delete(key);
                continue;
            }

            const fingerprint = buildFingerprint(member);
            const previous = this.entries.get(key);
            const stale = isStaleForRecovery(member, settings.staleMinutes, now);
            const staleRefreshes = stale ? (previous?.staleRefreshes || 0) + 1 : 0;
            const noProgressRefreshes = previous && previous.fingerprint === fingerprint
                ? previous.noProgressRefreshes + 1
                : 0;
            const lastChangedAt = previous && previous.fingerprint === fingerprint
                ? previous.lastChangedAt
                : now;

            this.entries.set(key, {
                fingerprint,
                lastChangedAt,
                staleRefreshes,
                noProgressRefreshes,
            });

            targets.push({
                key,
                team,
                member,
                observation: {
                    staleRefreshes,
                    noProgressRefreshes,
                    minutesSinceChange: Math.max(0, Math.round(((now - lastChangedAt) / 6000)) / 10),
                },
            });
        }

        for (const key of [...this.entries.keys()]) {
            if (!visibleKeys.has(key)) {
                this.entries.delete(key);
            }
        }

        return targets;
    }
}
