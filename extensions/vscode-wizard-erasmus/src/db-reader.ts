/**
 * Direct SQLite reader — shells out to Python wizard_db.
 * No bridge, no WebSocket. Just reads the shared DB.
 */

import { exec } from 'child_process';

const WIZARD_DIR = 'C:/Users/Oleh/Documents/GitHub/Wizard_Erasmus/src/mcp';

export interface AgentInfo {
    id: string;
    instance_id?: string;
    project_name?: string;
    project_path?: string;
    vscode_hwnd?: number;
    state?: string;
    role?: string;
    subtask?: string;
    status?: string;
    progress?: string;
    last_checked?: number;
}

export interface TeamData {
    id: string;
    name: string;
    task: string;
    status: string;
    depth: number;
    parent_team_id: string | null;
    members: AgentInfo[];
    context: { key: string; value: string; priority: string }[];
    sub_teams: TeamData[];
}

export function queryDb(script: string): Promise<string> {
    const cmd = `python -c "\nimport sys, json\nsys.path.insert(0, '${WIZARD_DIR}')\nimport wizard_db\n${script}\n"`;
    return new Promise((resolve, reject) => {
        exec(cmd, { timeout: 15000 }, (err, stdout, stderr) => {
            if (err) { reject(new Error(stderr || err.message)); }
            else { resolve(stdout.trim()); }
        });
    });
}

export async function loadTeamTrees(): Promise<TeamData[]> {
    const out = await queryDb(`
teams = wizard_db.list_active_teams()
result = []
for t in teams:
    if not t.get('parent_team_id'):
        tree = wizard_db.get_team_tree(t['id'])
        if tree:
            result.append(tree)
print(json.dumps(result, default=str))
`);
    if (!out) { return []; }
    return JSON.parse(out);
}

export async function loadAllTeams(): Promise<TeamData[]> {
    const out = await queryDb(`
teams = wizard_db.list_active_teams()
result = []
for t in teams:
    full = wizard_db.get_team(t['id'])
    if full:
        result.append(dict(full))
print(json.dumps(result, default=str))
`);
    if (!out) { return []; }
    return JSON.parse(out);
}

export async function loadInstances(): Promise<AgentInfo[]> {
    const out = await queryDb(`
instances = wizard_db.list_instances()
print(json.dumps(instances, default=str))
`);
    if (!out) { return []; }
    return JSON.parse(out);
}

export async function createTeam(name: string, task: string): Promise<string> {
    const n = name.replace(/'/g, "\\'");
    const t = task.replace(/'/g, "\\'");
    const out = await queryDb(`
tid = wizard_db.create_team('${n}', '${t}')
wizard_db.add_team_member(tid, 'wizard-main', role='overseer', subtask='Direct and coordinate')
d = wizard_db.decompose_task('${t}')
for i, st in enumerate(d['subtasks']):
    wizard_db.set_team_context(tid, f'subtask_{i}', st, priority='high')
wizard_db.set_team_context(tid, 'original_task', '${t}', priority='critical')
info = {'team_id': tid, 'subtasks': d['subtasks'], 'complexity': d['complexity'],
        'domains': d['domains'], 'needs_sub_teams': d['needs_sub_teams']}
print(json.dumps(info))
`);
    return out;
}

export async function getHierarchyStats(teamId: string): Promise<any> {
    const out = await queryDb(`
stats = wizard_db.get_team_hierarchy_stats('${teamId}')
print(json.dumps(stats, default=str))
`);
    if (!out) { return {}; }
    return JSON.parse(out);
}
