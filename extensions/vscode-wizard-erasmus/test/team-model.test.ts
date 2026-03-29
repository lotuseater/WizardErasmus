import assert from 'node:assert/strict';
import { describe, it } from 'node:test';

import { buildTeamSnapshot, formatAgentLabel, getTeamBelief, getTeamDependencies, summarizeCriticalPath, TeamData, withRuntimeStatus } from '../src/team-model';

describe('team-model', () => {
    it('formats agent labels with project names', () => {
        assert.equal(
            formatAgentLabel({ id: 'abc123', project_name: 'Fenrus' }),
            'Fenrus (abc123)'
        );
    });

    it('builds alerts for stale teams and missing Fenrus', () => {
        const now = 1_710_000_000_000;
        const teams: TeamData[] = [{
            id: 'team-1',
            name: 'auth-refactor',
            task: 'Refactor authentication',
            status: 'active',
            depth: 0,
            parent_team_id: null,
            members: [{
                instance_id: 'worker-1',
                role: 'worker',
                status: 'working',
                last_checked: now - (10 * 60 * 1000),
            }],
            context: [],
            sub_teams: [],
        }];

        const snapshot = buildTeamSnapshot(teams, [{
            id: 'worker-1',
            project_name: 'Worker',
            state: 'working',
        }], [], { now, expectFenrus: true });

        assert.equal(snapshot.stats.totalMembers, 1);
        assert.equal(snapshot.stats.staleWorkers, 1);
        assert.equal(snapshot.alerts.some((alert) => alert.code === 'worker-stale'), true);
        assert.equal(snapshot.alerts.some((alert) => alert.code === 'fenrus-missing'), true);
    });

    it('separates solo instances from team members', () => {
        const teams: TeamData[] = [{
            id: 'team-1',
            name: 'build',
            task: 'Fix build',
            status: 'forming',
            depth: 0,
            parent_team_id: null,
            members: [{
                instance_id: 'worker-1',
                role: 'worker',
                status: 'assigned',
            }],
            context: [],
            sub_teams: [],
        }];

        const snapshot = buildTeamSnapshot(teams, [
            { id: 'worker-1', project_name: 'Worker' },
            { id: 'solo-1', project_name: 'Solo' },
        ]);

        assert.equal(snapshot.soloInstances.length, 1);
        assert.equal(snapshot.soloInstances[0].id, 'solo-1');
    });

    it('suppresses per-team Fenrus alerts when Fenrus is unavailable', () => {
        const teams: TeamData[] = [{
            id: 'team-1',
            name: 'build',
            task: 'Fix build',
            status: 'active',
            depth: 0,
            parent_team_id: null,
            members: [{
                instance_id: 'worker-1',
                role: 'worker',
                status: 'working',
                last_checked: Date.now(),
            }],
            context: [],
            sub_teams: [],
        }];

        const snapshot = buildTeamSnapshot(teams, [], [], { expectFenrus: false });
        assert.equal(snapshot.alerts.some((alert) => alert.code === 'fenrus-missing'), false);
    });

    it('adds a single runtime warning when Fenrus launcher is unavailable', () => {
        const snapshot = withRuntimeStatus(buildTeamSnapshot([], []), {
            fenrusEnabled: true,
            fenrusAvailable: false,
            fenrusLaunchCommand: 'codex',
        });

        assert.equal(snapshot.alerts[0].code, 'fenrus-unavailable');
        assert.match(snapshot.alerts[0].message, /Team work continues without Fenrus/);
        assert.equal(snapshot.runtime?.fenrusAvailable, false);
    });

    it('preserves recovery events in the snapshot', () => {
        const snapshot = buildTeamSnapshot([], [], [{
            id: 1,
            team_id: 'team-1',
            instance_id: 'worker-1',
            event_type: 'restart',
            severity: 'warning',
            summary: 'Restarted worker-1 as worker-2.',
            auto_applied: 1,
            created_at: Date.now(),
        }]);

        assert.equal(snapshot.events.length, 1);
        assert.equal(snapshot.events[0].event_type, 'restart');
    });

    it('preserves belief cards and dependency edges and derives a critical path', () => {
        const teams: TeamData[] = [{
            id: 'team-1',
            name: 'build',
            task: 'Fix build',
            status: 'active',
            depth: 0,
            parent_team_id: null,
            members: [
                { instance_id: 'worker-1', role: 'worker', status: 'blocked', waiting_on_type: 'worker', waiting_on_target: 'worker-2' },
                { instance_id: 'worker-2', role: 'worker', status: 'working' },
                { instance_id: 'worker-3', role: 'worker', status: 'working' },
            ],
            beliefs: [{
                id: 1,
                team_id: 'team-1',
                instance_id: 'worker-1',
                belief_summary: 'worker-1 is blocked on worker-2.',
                blocker: 'Waiting on worker-2.',
                updated_at: Date.now(),
            }],
            dependencies: [
                {
                    id: 1,
                    team_id: 'team-1',
                    source_instance_id: 'worker-1',
                    target_instance_id: 'worker-2',
                    dependency_kind: 'worker',
                    dependency_label: 'Need review feedback',
                    status: 'active',
                    updated_at: Date.now(),
                },
                {
                    id: 2,
                    team_id: 'team-1',
                    source_instance_id: 'worker-2',
                    target_instance_id: 'worker-3',
                    dependency_kind: 'worker',
                    dependency_label: 'Needs test results',
                    status: 'active',
                    updated_at: Date.now(),
                },
            ],
            context: [],
            sub_teams: [],
        }];

        const snapshot = buildTeamSnapshot(teams, []);
        const team = snapshot.teams[0];
        const criticalPath = summarizeCriticalPath(team);

        assert.equal(getTeamBelief(team, 'worker-1')?.belief_summary, 'worker-1 is blocked on worker-2.');
        assert.equal(getTeamDependencies(team, 'worker-1').length, 1);
        assert.deepEqual(criticalPath, ['worker-1', 'worker-2', 'worker-3']);
    });
});
