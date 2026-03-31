import assert from 'node:assert/strict';
import { describe, it } from 'node:test';

import { RecoveryTracker, describeRecoveryAction, fallbackActionForSuggestion, timeoutForSuggestion } from '../src/recovery';
import { TeamSnapshot } from '../src/team-model';
import { RecoverySettings, RecoverySuggestion } from '../src/wizard-service';

const settings: RecoverySettings = {
    enabled: true,
    mode: 'autonomous',
    notificationTimeoutMs: 90_000,
    staleMinutes: 8,
    noProgressRefreshes: 4,
    autoReplaceAfterFailedRestart: true,
};

function makeSnapshot(lastCheckedOffsetMs: number, overrides: Record<string, unknown> = {}, generatedAt = 1_710_000_000_000): TeamSnapshot {
    return {
        generatedAt,
        teams: [{
            id: 'team-1',
            name: 'build',
            task: 'Fix build',
            status: 'active',
            depth: 0,
            parent_team_id: null,
            members: [{
                instance_id: 'worker-1',
                project_name: 'Worker',
                role: 'worker',
                status: 'working',
                last_checked: generatedAt - lastCheckedOffsetMs,
                progress: 'Investigating',
                ...overrides,
            }],
            context: [],
            sub_teams: [],
        }],
        instances: [{
            id: 'worker-1',
            project_name: 'Worker',
            state: 'working',
        }],
        soloInstances: [],
        events: [],
        alerts: [],
        stats: {
            rootTeams: 1,
            totalTeams: 1,
            totalMembers: 1,
            staleWorkers: 0,
            stuckWorkers: 0,
            soloInstances: 0,
            fenrusPresent: false,
        },
    };
}

describe('describeRecoveryAction', () => {
    it('maps all action types to human-readable strings', () => {
        assert.equal(describeRecoveryAction('read_output'), 'Inspect output');
        assert.equal(describeRecoveryAction('remind'), 'Send reminder');
        assert.equal(describeRecoveryAction('restart'), 'Restart worker');
        assert.equal(describeRecoveryAction('replace'), 'Replace worker');
        assert.equal(describeRecoveryAction('request_evidence'), 'Request evidence');
        assert.equal(describeRecoveryAction('pause'), 'Pause recovery');
        assert.equal(describeRecoveryAction('escalate'), 'Escalate');
    });
});

describe('fallbackActionForSuggestion', () => {
    it('returns escalate for low-confidence suggestions', () => {
        const suggestion: RecoverySuggestion = {
            action: 'replace', confidence: 0.3, confidence_level: 'low',
            severity: 'error', summary: 'Risky', reason: 'test', auto_apply: false,
        };
        assert.equal(fallbackActionForSuggestion(suggestion), 'escalate');
    });

    it('returns original action for high-confidence suggestions', () => {
        const suggestion: RecoverySuggestion = {
            action: 'restart', confidence: 0.9, confidence_level: 'high',
            severity: 'warning', summary: 'OK', reason: 'test', auto_apply: true,
        };
        assert.equal(fallbackActionForSuggestion(suggestion), 'restart');
    });

    it('returns original action for medium-confidence suggestions', () => {
        const suggestion: RecoverySuggestion = {
            action: 'remind', confidence: 0.6, confidence_level: 'medium',
            severity: 'warning', summary: 'Maybe', reason: 'test', auto_apply: false,
        };
        assert.equal(fallbackActionForSuggestion(suggestion), 'remind');
    });
});

describe('timeoutForSuggestion', () => {
    it('uses longer timeout for low-confidence suggestions', () => {
        const suggestion: RecoverySuggestion = {
            action: 'replace', confidence: 0.3, confidence_level: 'low',
            severity: 'error', summary: 'Risky', reason: 'test', auto_apply: false,
        };
        assert.equal(timeoutForSuggestion(settings, suggestion), 5 * 60 * 1000);
    });

    it('uses configured timeout for high-confidence suggestions', () => {
        const suggestion: RecoverySuggestion = {
            action: 'restart', confidence: 0.9, confidence_level: 'high',
            severity: 'warning', summary: 'OK', reason: 'test', auto_apply: true,
        };
        assert.equal(timeoutForSuggestion(settings, suggestion), settings.notificationTimeoutMs);
    });

    it('uses at least 5 minutes for low-confidence even if notification timeout is higher', () => {
        const longSettings: RecoverySettings = { ...settings, notificationTimeoutMs: 600_000 };
        const suggestion: RecoverySuggestion = {
            action: 'replace', confidence: 0.3, confidence_level: 'low',
            severity: 'error', summary: 'Risky', reason: 'test', auto_apply: false,
        };
        assert.equal(timeoutForSuggestion(longSettings, suggestion), 600_000);
    });
});

describe('recovery', () => {
    it('tracks stale and no-progress refresh counts across snapshots', () => {
        const tracker = new RecoveryTracker();

        const first = tracker.observe(makeSnapshot(9 * 60 * 1000), settings);
        const second = tracker.observe(makeSnapshot(10 * 60 * 1000), settings);

        assert.equal(first.length, 1);
        assert.equal(first[0].observation.staleRefreshes, 1);
        assert.equal(first[0].observation.noProgressRefreshes, 0);
        assert.equal(second[0].observation.staleRefreshes, 2);
        assert.equal(second[0].observation.noProgressRefreshes, 1);
    });

    it('resets no-progress count when the worker fingerprint changes', () => {
        const tracker = new RecoveryTracker();
        tracker.observe(makeSnapshot(9 * 60 * 1000, { progress: 'Investigating' }), settings);
        const changed = tracker.observe(makeSnapshot(9 * 60 * 1000, { progress: 'Running tests' }), settings);

        assert.equal(changed[0].observation.noProgressRefreshes, 0);
    });

    it('ignores paused and replaced workers for recovery suggestions', () => {
        const tracker = new RecoveryTracker();

        const paused = tracker.observe(makeSnapshot(20 * 60 * 1000, { status: 'paused' }), settings);
        const replaced = tracker.observe(makeSnapshot(20 * 60 * 1000, { status: 'replaced' }), settings);

        assert.equal(paused.length, 0);
        assert.equal(replaced.length, 0);
    });

    it('downgrades low-confidence timeout actions to escalation', () => {
        const suggestion: RecoverySuggestion = {
            action: 'replace',
            confidence: 0.45,
            confidence_level: 'low',
            severity: 'error',
            summary: 'Replacement is risky without operator review.',
            reason: 'restart_failed_or_no_progress',
            auto_apply: false,
        };

        assert.equal(fallbackActionForSuggestion(suggestion), 'escalate');
        assert.equal(timeoutForSuggestion(settings, suggestion), 5 * 60 * 1000);
    });

    it('ignores overseer members', () => {
        const tracker = new RecoveryTracker();
        const snapshot: TeamSnapshot = {
            ...makeSnapshot(20 * 60 * 1000),
        };
        snapshot.teams[0].members = [{
            instance_id: 'overseer-1',
            role: 'overseer',
            status: 'working',
            last_checked: snapshot.generatedAt - 20 * 60 * 1000,
        }];

        const targets = tracker.observe(snapshot, settings);
        assert.equal(targets.length, 0);
    });

    it('cleans up entries for members no longer in snapshot', () => {
        const tracker = new RecoveryTracker();

        // First observe with a worker
        tracker.observe(makeSnapshot(9 * 60 * 1000), settings);

        // Second observe with no members (worker removed)
        const emptySnapshot: TeamSnapshot = {
            ...makeSnapshot(0),
        };
        emptySnapshot.teams[0].members = [];
        const targets = tracker.observe(emptySnapshot, settings);
        assert.equal(targets.length, 0);

        // Re-add a worker — should start fresh (noProgressRefreshes = 0)
        const fresh = tracker.observe(makeSnapshot(9 * 60 * 1000), settings);
        assert.equal(fresh[0].observation.noProgressRefreshes, 0);
    });

    it('ignores done workers', () => {
        const tracker = new RecoveryTracker();
        const targets = tracker.observe(makeSnapshot(20 * 60 * 1000, { status: 'done' }), settings);
        assert.equal(targets.length, 0);
    });
});
