import assert from 'node:assert/strict';
import { describe, it } from 'node:test';

import {
    buildTeamAlerts,
    buildTeamSnapshot,
    formatAgentLabel,
    getAgentId,
    getTeamBelief,
    getTeamDependencies,
    isFenrusAgent,
    isStaleAgent,
    summarizeCriticalPath,
    summarizeTeam,
    TeamData,
    withRuntimeStatus,
} from '../src/team-model';

describe('team-model', () => {
    describe('getAgentId', () => {
        it('prefers instance_id over id', () => {
            assert.equal(getAgentId({ instance_id: 'inst-1', id: 'raw-1' }), 'inst-1');
        });

        it('falls back to id when instance_id is missing', () => {
            assert.equal(getAgentId({ id: 'raw-1' }), 'raw-1');
        });

        it('returns ? when neither id is present', () => {
            assert.equal(getAgentId({}), '?');
        });
    });

    describe('formatAgentLabel', () => {
        it('formats agent labels with project names', () => {
            assert.equal(
                formatAgentLabel({ id: 'abc123', project_name: 'Fenrus' }),
                'Fenrus (abc123)'
            );
        });

        it('returns just id when project_name matches id', () => {
            assert.equal(formatAgentLabel({ instance_id: 'worker-1', project_name: 'worker-1' }), 'worker-1');
        });

        it('returns just id when project_name is empty', () => {
            assert.equal(formatAgentLabel({ id: 'worker-1', project_name: '  ' }), 'worker-1');
        });

        it('returns just id when project_name is undefined', () => {
            assert.equal(formatAgentLabel({ instance_id: 'worker-1' }), 'worker-1');
        });
    });

    describe('isFenrusAgent', () => {
        it('matches case-insensitively', () => {
            assert.equal(isFenrusAgent({ project_name: 'fenrus' }), true);
            assert.equal(isFenrusAgent({ project_name: 'FENRUS' }), true);
        });

        it('returns false for non-Fenrus agents', () => {
            assert.equal(isFenrusAgent({ project_name: 'Worker' }), false);
        });

        it('returns false when project_name is missing', () => {
            assert.equal(isFenrusAgent({}), false);
        });

        it('supports custom fenrus name', () => {
            assert.equal(isFenrusAgent({ project_name: 'MyRat' }, 'MyRat'), true);
            assert.equal(isFenrusAgent({ project_name: 'Fenrus' }, 'MyRat'), false);
        });
    });

    describe('isStaleAgent', () => {
        const now = 1_710_000_000_000;
        const staleMs = 5 * 60 * 1000;

        it('returns false for done agents regardless of last_checked', () => {
            assert.equal(isStaleAgent({ status: 'done', last_checked: 0 }, now, staleMs), false);
        });

        it('returns false for assigned agents', () => {
            assert.equal(isStaleAgent({ status: 'assigned', last_checked: 0 }, now, staleMs), false);
        });

        it('returns true for working agents with stale last_checked', () => {
            assert.equal(isStaleAgent({ status: 'working', last_checked: now - 6 * 60 * 1000 }, now, staleMs), true);
        });

        it('returns false for working agents with fresh last_checked', () => {
            assert.equal(isStaleAgent({ status: 'working', last_checked: now - 1000 }, now, staleMs), false);
        });

        it('returns true for working agents with no last_checked', () => {
            assert.equal(isStaleAgent({ status: 'working', last_checked: 0 }, now, staleMs), true);
        });

        it('uses state field as fallback for status', () => {
            assert.equal(isStaleAgent({ state: 'stuck' }, now, staleMs), true);
        });
    });

    describe('summarizeTeam', () => {
        it('counts workers excluding overseers', () => {
            const team: TeamData = {
                id: 'team-1', name: 'test', task: 'task', status: 'active',
                depth: 0, parent_team_id: null, context: [], sub_teams: [],
                members: [
                    { instance_id: 'overseer-1', role: 'overseer', status: 'working', last_checked: Date.now() },
                    { instance_id: 'worker-1', role: 'worker', status: 'working', last_checked: Date.now() },
                    { instance_id: 'worker-2', role: 'worker', status: 'working', last_checked: Date.now() },
                ],
            };
            const metrics = summarizeTeam(team);
            assert.equal(metrics.workerCount, 2);
        });

        it('recursively counts sub-team workers', () => {
            const team: TeamData = {
                id: 'team-1', name: 'parent', task: 'task', status: 'active',
                depth: 0, parent_team_id: null, context: [],
                members: [{ instance_id: 'w-1', role: 'worker', status: 'assigned' }],
                sub_teams: [{
                    id: 'sub-1', name: 'child', task: 'sub', status: 'active',
                    depth: 1, parent_team_id: 'team-1', context: [],
                    members: [{ instance_id: 'w-2', role: 'worker', status: 'assigned' }],
                    sub_teams: [],
                }],
            };
            const metrics = summarizeTeam(team);
            assert.equal(metrics.totalTeams, 2);
            assert.equal(metrics.workerCount, 2);
        });

        it('counts fenrus via context item fallback', () => {
            const team: TeamData = {
                id: 'team-1', name: 'test', task: 'task', status: 'active',
                depth: 0, parent_team_id: null, sub_teams: [],
                members: [],
                context: [{ key: 'fenrus_instance_id', value: 'fenrus-1', priority: 'high' }],
            };
            const metrics = summarizeTeam(team);
            assert.equal(metrics.helperCount, 1);
        });

        it('increments alert count when expectFenrus but no fenrus present', () => {
            const team: TeamData = {
                id: 'team-1', name: 'test', task: 'task', status: 'active',
                depth: 0, parent_team_id: null, context: [], sub_teams: [],
                members: [{ instance_id: 'w-1', role: 'worker', status: 'assigned' }],
            };
            const metrics = summarizeTeam(team, { expectFenrus: true });
            assert.ok(metrics.alertCount > 0);
        });
    });

    describe('buildTeamAlerts', () => {
        it('flags stuck workers as errors', () => {
            const team: TeamData = {
                id: 'team-1', name: 'test', task: 'task', status: 'active',
                depth: 0, parent_team_id: null, context: [], sub_teams: [],
                members: [{ instance_id: 'w-1', role: 'worker', status: 'stuck' }],
            };
            const alerts = buildTeamAlerts(team);
            assert.equal(alerts.some((a) => a.code === 'worker-stuck'), true);
            assert.equal(alerts.some((a) => a.severity === 'error'), true);
        });

        it('skips alerts for completed teams', () => {
            const team: TeamData = {
                id: 'team-1', name: 'test', task: 'task', status: 'completed',
                depth: 0, parent_team_id: null, context: [], sub_teams: [],
                members: [],
            };
            const alerts = buildTeamAlerts(team, { expectFenrus: true });
            assert.equal(alerts.some((a) => a.code === 'team-empty'), false);
            assert.equal(alerts.some((a) => a.code === 'fenrus-missing'), false);
        });

        it('recurses into sub-teams', () => {
            const team: TeamData = {
                id: 'team-1', name: 'parent', task: 'task', status: 'active',
                depth: 0, parent_team_id: null, context: [], members: [],
                sub_teams: [{
                    id: 'sub-1', name: 'child', task: 'sub', status: 'active',
                    depth: 1, parent_team_id: 'team-1', context: [], sub_teams: [],
                    members: [{ instance_id: 'w-1', role: 'worker', status: 'stuck' }],
                }],
            };
            const alerts = buildTeamAlerts(team);
            assert.ok(alerts.some((a) => a.code === 'worker-stuck'));
        });
    });

    describe('summarizeCriticalPath', () => {
        it('returns empty for teams with no dependencies', () => {
            const team: TeamData = {
                id: 'team-1', name: 'test', task: 'task', status: 'active',
                depth: 0, parent_team_id: null, context: [], sub_teams: [],
                members: [
                    { instance_id: 'w-1', role: 'worker' },
                    { instance_id: 'w-2', role: 'worker' },
                ],
            };
            assert.deepEqual(summarizeCriticalPath(team), []);
        });

        it('returns empty for teams with no members', () => {
            const team: TeamData = {
                id: 'team-1', name: 'test', task: 'task', status: 'active',
                depth: 0, parent_team_id: null, context: [], sub_teams: [],
                members: [],
            };
            assert.deepEqual(summarizeCriticalPath(team), []);
        });

        it('handles resolved dependencies (skips them)', () => {
            const team: TeamData = {
                id: 'team-1', name: 'test', task: 'task', status: 'active',
                depth: 0, parent_team_id: null, context: [], sub_teams: [],
                members: [
                    { instance_id: 'w-1', role: 'worker' },
                    { instance_id: 'w-2', role: 'worker' },
                ],
                dependencies: [{
                    id: 1, team_id: 'team-1',
                    source_instance_id: 'w-1', target_instance_id: 'w-2',
                    dependency_kind: 'worker', dependency_label: 'done',
                    status: 'resolved', updated_at: Date.now(),
                }],
            };
            assert.deepEqual(summarizeCriticalPath(team), []);
        });
    });

    describe('getTeamDependencies', () => {
        it('filters out resolved dependencies', () => {
            const team: TeamData = {
                id: 'team-1', name: 'test', task: 'task', status: 'active',
                depth: 0, parent_team_id: null, context: [], sub_teams: [],
                members: [],
                dependencies: [
                    { id: 1, team_id: 'team-1', source_instance_id: 'w-1', dependency_kind: 'worker', dependency_label: 'a', status: 'active', updated_at: 0 },
                    { id: 2, team_id: 'team-1', source_instance_id: 'w-1', dependency_kind: 'worker', dependency_label: 'b', status: 'resolved', updated_at: 0 },
                ],
            };
            assert.equal(getTeamDependencies(team, 'w-1').length, 1);
        });

        it('returns empty for unknown source', () => {
            const team: TeamData = {
                id: 'team-1', name: 'test', task: 'task', status: 'active',
                depth: 0, parent_team_id: null, context: [], sub_teams: [],
                members: [],
                dependencies: [
                    { id: 1, team_id: 'team-1', source_instance_id: 'w-1', dependency_kind: 'worker', dependency_label: 'a', status: 'active', updated_at: 0 },
                ],
            };
            assert.equal(getTeamDependencies(team, 'w-999').length, 0);
        });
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
