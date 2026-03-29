export interface AgentInfo {
    id?: string;
    instance_id?: string;
    project_name?: string;
    project_path?: string;
    launch_command?: string;
    vscode_hwnd?: number;
    state?: string;
    role?: string;
    subtask?: string;
    status?: string;
    progress?: string;
    waiting_on_type?: string;
    waiting_on_target?: string;
    dependency_note?: string;
    current_task?: string;
    last_output?: string;
    created_at?: number;
    last_checked?: number;
}

export interface TeamContextItem {
    key: string;
    value: string;
    priority: string;
    source_instance_id?: string;
    updated_at?: number;
}

export interface TeamData {
    id: string;
    name: string;
    task: string;
    status: string;
    depth: number;
    parent_team_id: string | null;
    members: AgentInfo[];
    beliefs?: TeamBelief[];
    dependencies?: TeamDependency[];
    context: TeamContextItem[];
    sub_teams: TeamData[];
}

export interface TeamBelief {
    id: number;
    team_id: string;
    instance_id: string;
    belief_summary: string;
    current_focus?: string;
    believed_state?: string;
    blocker?: string;
    next_step?: string;
    confidence?: number;
    source?: string;
    updated_at: number;
}

export interface TeamDependency {
    id: number;
    team_id: string;
    source_instance_id: string;
    target_instance_id?: string | null;
    dependency_kind: string;
    dependency_label: string;
    blocking?: number | boolean;
    status?: string;
    source?: string;
    updated_at: number;
}

export interface TeamAlert {
    severity: 'info' | 'warning' | 'error';
    code: string;
    message: string;
    teamId?: string;
    instanceId?: string;
}

export interface TeamEvent {
    id: number;
    team_id: string;
    instance_id?: string;
    event_type: string;
    severity: 'info' | 'warning' | 'error';
    source?: string;
    summary: string;
    details_json?: string | null;
    details?: unknown;
    confidence?: number;
    auto_applied?: number;
    created_at: number;
}

export interface TeamMetrics {
    totalTeams: number;
    workerCount: number;
    stuckWorkers: number;
    staleWorkers: number;
    helperCount: number;
    alertCount: number;
}

export interface TeamSnapshot {
    generatedAt: number;
    teams: TeamData[];
    instances: AgentInfo[];
    soloInstances: AgentInfo[];
    events: TeamEvent[];
    alerts: TeamAlert[];
    runtime?: SnapshotRuntime;
    stats: {
        rootTeams: number;
        totalTeams: number;
        totalMembers: number;
        staleWorkers: number;
        stuckWorkers: number;
        soloInstances: number;
        fenrusPresent: boolean;
    };
}

export interface SnapshotRuntime {
    fenrusEnabled: boolean;
    fenrusAvailable: boolean;
    fenrusLaunchCommand: string;
    recoveryEnabled?: boolean;
    recoveryMode?: string;
}

export interface TeamSnapshotOptions {
    now?: number;
    fenrusName?: string;
    expectFenrus?: boolean;
    staleAfterMs?: number;
}

export const TEAM_STALE_AFTER_MS = 5 * 60 * 1000;

function resolveStaleAfterMs(options: TeamSnapshotOptions = {}): number {
    return Math.max(1, options.staleAfterMs ?? TEAM_STALE_AFTER_MS);
}

export function getAgentId(agent: AgentInfo): string {
    return agent.instance_id || agent.id || '?';
}

export function formatAgentLabel(agent: AgentInfo): string {
    const id = getAgentId(agent);
    const projectName = agent.project_name?.trim();

    if (projectName && projectName !== id) {
        return `${projectName} (${id})`;
    }

    return id;
}

export function isFenrusAgent(agent: AgentInfo, fenrusName = 'Fenrus'): boolean {
    const name = agent.project_name?.trim().toLowerCase();
    const marker = fenrusName.trim().toLowerCase();
    return Boolean(name && name === marker);
}

export function isStaleAgent(agent: AgentInfo, now = Date.now(), staleAfterMs = TEAM_STALE_AFTER_MS): boolean {
    const status = agent.status || agent.state || 'unknown';
    if (status === 'done' || status === 'assigned' || status === 'completed' || status === 'idle') {
        return false;
    }

    const lastChecked = agent.last_checked || 0;
    return lastChecked > 0 ? (now - lastChecked) > staleAfterMs : status === 'working' || status === 'reviewing' || status === 'stuck';
}

function mergeAgentData(member: AgentInfo, instanceMap: Map<string, AgentInfo>): AgentInfo {
    const instance = instanceMap.get(getAgentId(member));
    if (!instance) {
        return { ...member };
    }

    return {
        ...instance,
        ...member,
        id: instance.id,
        instance_id: member.instance_id || instance.id,
        project_name: instance.project_name || member.project_name,
        project_path: instance.project_path || member.project_path,
        vscode_hwnd: instance.vscode_hwnd ?? member.vscode_hwnd,
        state: instance.state || member.state,
    };
}

function enrichTeam(team: TeamData, instanceMap: Map<string, AgentInfo>): TeamData {
    return {
        ...team,
        members: (team.members || []).map((member) => mergeAgentData(member, instanceMap)),
        beliefs: [...(team.beliefs || [])],
        dependencies: [...(team.dependencies || [])],
        context: [...(team.context || [])],
        sub_teams: (team.sub_teams || []).map((child) => enrichTeam(child, instanceMap)),
    };
}

function collectTeamInstanceIds(team: TeamData, teamInstanceIds: Set<string>): void {
    for (const member of team.members || []) {
        const id = getAgentId(member);
        if (id !== '?') {
            teamInstanceIds.add(id);
        }
    }

    for (const child of team.sub_teams || []) {
        collectTeamInstanceIds(child, teamInstanceIds);
    }
}

export function summarizeTeam(team: TeamData, options: TeamSnapshotOptions = {}): TeamMetrics {
    const now = options.now ?? Date.now();
    const fenrusName = options.fenrusName || 'Fenrus';
    const staleAfterMs = resolveStaleAfterMs(options);

    const metrics: TeamMetrics = {
        totalTeams: 1,
        workerCount: 0,
        stuckWorkers: 0,
        staleWorkers: 0,
        helperCount: 0,
        alertCount: 0,
    };

    for (const member of team.members || []) {
        if (member.role !== 'overseer') {
            metrics.workerCount += 1;
        }

        if (member.status === 'stuck') {
            metrics.stuckWorkers += 1;
        }

        if (isStaleAgent(member, now, staleAfterMs)) {
            metrics.staleWorkers += 1;
        }

        if (isFenrusAgent(member, fenrusName)) {
            metrics.helperCount += 1;
        }
    }

    if ((team.context || []).some((item) => item.key === 'fenrus_instance_id')) {
        metrics.helperCount = Math.max(metrics.helperCount, 1);
    }

    for (const child of team.sub_teams || []) {
        const childMetrics = summarizeTeam(child, options);
        metrics.totalTeams += childMetrics.totalTeams;
        metrics.workerCount += childMetrics.workerCount;
        metrics.stuckWorkers += childMetrics.stuckWorkers;
        metrics.staleWorkers += childMetrics.staleWorkers;
        metrics.helperCount += childMetrics.helperCount;
    }

    metrics.alertCount = metrics.stuckWorkers + metrics.staleWorkers + (metrics.workerCount === 0 ? 1 : 0);
    if (options.expectFenrus && metrics.helperCount === 0 && team.status !== 'completed' && team.status !== 'cancelled') {
        metrics.alertCount += 1;
    }

    return metrics;
}

export function getTeamBelief(team: TeamData, instanceId: string): TeamBelief | undefined {
    return (team.beliefs || []).find((belief) => belief.instance_id === instanceId);
}

export function getTeamDependencies(team: TeamData, sourceInstanceId: string): TeamDependency[] {
    return (team.dependencies || []).filter((dependency) => dependency.source_instance_id === sourceInstanceId && dependency.status !== 'resolved');
}

function dependencyGraphMembers(team: TeamData): string[] {
    return (team.members || [])
        .filter((member) => member.role !== 'overseer')
        .map((member) => getAgentId(member));
}

export function summarizeCriticalPath(team: TeamData): string[] {
    const members = dependencyGraphMembers(team);
    if (members.length === 0) {
        return [];
    }

    const adjacency = new Map<string, string[]>();
    for (const memberId of members) {
        adjacency.set(memberId, []);
    }

    for (const dependency of team.dependencies || []) {
        if (dependency.status === 'resolved' || !dependency.target_instance_id) {
            continue;
        }
        if (!adjacency.has(dependency.source_instance_id) || !adjacency.has(dependency.target_instance_id)) {
            continue;
        }
        adjacency.get(dependency.source_instance_id)?.push(dependency.target_instance_id);
    }

    const memo = new Map<string, string[]>();
    const visiting = new Set<string>();
    const dfs = (node: string): string[] => {
        if (memo.has(node)) {
            return memo.get(node)!;
        }
        if (visiting.has(node)) {
            return [node];
        }
        visiting.add(node);
        let best = [node];
        for (const next of adjacency.get(node) || []) {
            const path = [node, ...dfs(next)];
            if (path.length > best.length) {
                best = path;
            }
        }
        visiting.delete(node);
        memo.set(node, best);
        return best;
    };

    let longest: string[] = [];
    for (const memberId of members) {
        const path = dfs(memberId);
        if (path.length > longest.length) {
            longest = path;
        }
    }
    return longest.length > 1 ? longest : [];
}

export function buildTeamAlerts(team: TeamData, options: TeamSnapshotOptions = {}): TeamAlert[] {
    const alerts: TeamAlert[] = [];
    const now = options.now ?? Date.now();
    const fenrusName = options.fenrusName || 'Fenrus';
    const metrics = summarizeTeam(team, options);
    const staleAfterMs = resolveStaleAfterMs(options);

    if (metrics.workerCount === 0 && team.status !== 'completed' && team.status !== 'cancelled') {
        alerts.push({
            severity: 'warning',
            code: 'team-empty',
            message: `Team "${team.name}" has no non-overseer members yet.`,
            teamId: team.id,
        });
    }

    if (options.expectFenrus && metrics.helperCount === 0 && team.status !== 'completed' && team.status !== 'cancelled') {
        alerts.push({
            severity: 'info',
            code: 'fenrus-missing',
            message: `${fenrusName} is not attached to team "${team.name}".`,
            teamId: team.id,
        });
    }

    for (const member of team.members || []) {
        const label = formatAgentLabel(member);
        if (member.status === 'stuck') {
            alerts.push({
                severity: 'error',
                code: 'worker-stuck',
                message: `${label} is marked stuck in "${team.name}".`,
                teamId: team.id,
                instanceId: getAgentId(member),
            });
        } else if (isStaleAgent(member, now, staleAfterMs)) {
            alerts.push({
                severity: 'warning',
                code: 'worker-stale',
                message: `${label} has gone stale in "${team.name}".`,
                teamId: team.id,
                instanceId: getAgentId(member),
            });
        }
    }

    for (const child of team.sub_teams || []) {
        alerts.push(...buildTeamAlerts(child, options));
    }

    return alerts;
}

export function buildTeamSnapshot(trees: TeamData[], instances: AgentInfo[], events: TeamEvent[] = [], options: TeamSnapshotOptions = {}): TeamSnapshot {
    const now = options.now ?? Date.now();
    const instanceMap = new Map(instances.map((instance) => [getAgentId(instance), instance]));
    const teams = trees.map((team) => enrichTeam(team, instanceMap));
    const teamInstanceIds = new Set<string>();

    for (const team of teams) {
        collectTeamInstanceIds(team, teamInstanceIds);
    }

    const soloInstances = instances.filter((instance) => !teamInstanceIds.has(getAgentId(instance)));
    const alerts = teams.flatMap((team) => buildTeamAlerts(team, options));
    const stats = {
        rootTeams: teams.length,
        totalTeams: 0,
        totalMembers: 0,
        staleWorkers: 0,
        stuckWorkers: 0,
        soloInstances: soloInstances.length,
        fenrusPresent: false,
    };

    for (const team of teams) {
        const metrics = summarizeTeam(team, options);
        stats.totalTeams += metrics.totalTeams;
        stats.totalMembers += metrics.workerCount;
        stats.staleWorkers += metrics.staleWorkers;
        stats.stuckWorkers += metrics.stuckWorkers;
        stats.fenrusPresent = stats.fenrusPresent || metrics.helperCount > 0;
    }

    stats.fenrusPresent = stats.fenrusPresent || soloInstances.some((instance) => isFenrusAgent(instance, options.fenrusName));

    return {
        generatedAt: now,
        teams,
        instances: [...instances],
        soloInstances,
        events: [...events],
        alerts,
        stats,
    };
}

export function withRuntimeStatus(snapshot: TeamSnapshot, runtime: SnapshotRuntime): TeamSnapshot {
    const alerts = [...snapshot.alerts];

    if (runtime.fenrusEnabled && !runtime.fenrusAvailable) {
        alerts.unshift({
            severity: 'warning',
            code: 'fenrus-unavailable',
            message: `Fenrus launcher "${runtime.fenrusLaunchCommand}" is unavailable. Team work continues without Fenrus.`,
        });
    }

    return {
        ...snapshot,
        alerts,
        runtime,
    };
}
