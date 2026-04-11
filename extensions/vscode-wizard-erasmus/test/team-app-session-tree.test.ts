import assert from 'node:assert/strict';
import { describe, it } from 'node:test';

const moduleCtor = require('module') as { _load: (...args: unknown[]) => unknown };
const moduleLoad = moduleCtor._load.bind(moduleCtor);

const TreeItemCollapsibleState = { None: 0, Collapsed: 1, Expanded: 2 };

class FakeTreeItem {
    label: string;
    description?: string;
    tooltip?: string;
    collapsibleState?: number;
    iconPath?: unknown;
    contextValue?: string;
    command?: unknown;

    constructor(label: string, collapsibleState?: number) {
        this.label = label;
        this.collapsibleState = collapsibleState;
    }
}

class FakeThemeIcon {
    constructor(public id: string) {}
}

class FakeEventEmitter<T> {
    private listeners: Array<(event: T) => void> = [];
    readonly event = (listener: (event: T) => void) => {
        this.listeners.push(listener);
        return { dispose: () => {} };
    };
    fire(event: T): void {
        for (const listener of this.listeners) {
            listener(event);
        }
    }
    dispose(): void {
        this.listeners = [];
    }
}

function loadModule() {
    const mockVscode = {
        TreeItem: FakeTreeItem,
        TreeItemCollapsibleState,
        ThemeIcon: FakeThemeIcon,
        EventEmitter: FakeEventEmitter,
    };

    moduleCtor._load = function patchedLoad(request: unknown, parent: unknown, isMain: unknown) {
        if (request === 'vscode') {
            return mockVscode;
        }
        return moduleLoad(request, parent, isMain);
    };

    for (const key of Object.keys(require.cache)) {
        if (key.includes('team-app-session-tree')) {
            delete require.cache[key];
        }
    }

    return require('../src/team-app-session-tree') as typeof import('../src/team-app-session-tree');
}

function makeClient() {
    const listeners: Array<() => void> = [];
    return {
        onDidChangeState(listener: () => void) {
            listeners.push(listener);
            return { dispose() {} };
        },
        getState() {
            return {
                sessionTitle: 'Runtime Session',
                phase: 'running',
                runtimeStatus: 'Connected',
                runtimeMode: 'console',
                runtimePath: '/repo/build-host/wizard_team_app_console',
                selectedAgentId: 'fenrus',
                selectedTerminalAgentId: 'erasmus',
                pendingResumeCount: 2,
                openIncidentCount: 1,
                activeInstanceCount: 1,
                activeInstances: [
                    {
                        runtime_mode: 'console',
                        instance_id: 'instance-1',
                        session_id: 'session-1',
                        automation_prefix: 'wizard',
                        pid: 4242,
                        hwnd: 0,
                        phase: 'running',
                        cmd_path: '/tmp/wizard_cmd.json',
                        resp_path: '/tmp/wizard_resp.jsonl',
                        events_path: '/tmp/wizard_events.jsonl',
                        artifact_dir: '/tmp/wizard_artifacts',
                        run_artifact_dir: '/tmp/wizard_runs',
                        run_log_path: '/tmp/wizard_runs/run.log',
                        restore_state_path: '/tmp/wizard_runs/restore.json',
                        heartbeat_ts: 10,
                        last_activity_ts: 11,
                    },
                ],
                agents: [
                    {
                        id: 'erasmus',
                        title: 'Erasmus',
                        status: 'running',
                        statusReason: '',
                        needsAttention: false,
                        provider: 'codex',
                        backend: 'pty',
                        approvalState: '',
                        protocolState: '',
                        waitingForServer: false,
                        serverWaitMs: 0,
                        children: [
                            {
                                id: 'worker-1',
                                title: 'worker 1',
                                status: 'blocked',
                                statusReason: 'Needs review',
                                assignment: 'Verify the restore path for the blocked lane.',
                                latestReview: 'Pause here until the restore state is confirmed.',
                                latestReviewSource: 'erasmus',
                                needsAttention: true,
                                provider: 'codex',
                                backend: 'pty',
                                approvalState: '',
                                protocolState: '',
                                waitingForServer: false,
                                serverWaitMs: 0,
                                children: [],
                            },
                        ],
                    },
                ],
                recentRestoreSessions: [
                    {
                        statePath: '/tmp/restore-a.json',
                        runDir: '/tmp/run-a',
                        sessionId: 'restore-a',
                        sessionTitle: 'Restore A',
                        taskExcerpt: 'Resume the review lane.',
                        phase: 'saved',
                        savedAt: 1712800000000,
                        projectPath: '/repo',
                        sessionPid: 0,
                        shutdownState: 'clean',
                    },
                ],
            };
        },
        emit() {
            listeners.forEach((listener) => listener());
        },
    };
}

describe('team-app-session-tree', () => {
    it('summarizes live shell state in the root and section nodes', () => {
        const mod = loadModule();
        const client = makeClient();
        const provider = new mod.TeamAppSessionTreeProvider(client as never);

        const roots = provider.getChildren() as unknown as Array<Record<string, unknown>>;
        assert.equal(roots.length, 4);
        assert.equal(roots[0].label, 'Runtime Session');
        assert.equal(roots[0].description, 'running · console · 1 active · 1 blocked · 2 pending · 1 incidents');
        assert.match(String(roots[0].tooltip), /Selected agent: fenrus/);
        assert.match(String(roots[0].tooltip), /Terminal lane: erasmus/);
        assert.match(String(roots[0].tooltip), /Blocked agents: 1/);
        assert.match(String(roots[0].tooltip), /Active agents: 1/);

        const agentSection = roots[2];
        assert.equal(agentSection.label, 'Agents');
        assert.equal(agentSection.description, '2 · 1 attention · 1 blocked · 1 active');

        const restoreSection = roots[3];
        assert.equal(restoreSection.label, 'Recent Restores');
        assert.equal(restoreSection.description, '1');
    });

    it('shows richer instance and restore details in child nodes', () => {
        const mod = loadModule();
        const client = makeClient();
        const provider = new mod.TeamAppSessionTreeProvider(client as never);

        const roots = provider.getChildren() as unknown as Array<Record<string, unknown>>;
        const activeChildren = provider.getChildren(roots[1] as never) as unknown as Array<Record<string, unknown>>;
        assert.equal(activeChildren.length, 1);
        assert.equal(activeChildren[0].description, 'console · running');
        assert.match(String(activeChildren[0].tooltip), /restore \/tmp\/wizard_runs\/restore\.json/);
        assert.deepEqual(activeChildren[0].command, {
            command: 'wizard-erasmus.attachActiveInstance',
            title: 'Attach Active Instance',
            arguments: ['instance-1'],
        });

        const restoreChildren = provider.getChildren(roots[3] as never) as unknown as Array<Record<string, unknown>>;
        assert.equal(restoreChildren.length, 1);
        assert.equal(restoreChildren[0].label, 'Restore A');
        assert.match(String(restoreChildren[0].description), /saved/);
        assert.match(String(restoreChildren[0].tooltip), /Resume the review lane\./);
        assert.deepEqual(restoreChildren[0].command, {
            command: 'wizard-erasmus.restoreSessionFromEntry',
            title: 'Restore Session',
            arguments: ['/tmp/restore-a.json'],
        });
    });

    it('wires agent nodes for direct session-tree navigation', () => {
        const mod = loadModule();
        const client = makeClient();
        const provider = new mod.TeamAppSessionTreeProvider(client as never);

        const roots = provider.getChildren() as unknown as Array<Record<string, unknown>>;
        const agentChildren = provider.getChildren(roots[2] as never) as unknown as Array<Record<string, unknown>>;
        assert.equal(agentChildren.length, 1);
        assert.deepEqual(agentChildren[0].command, {
            command: 'wizard-erasmus.focusAgent',
            title: 'Focus Agent',
            arguments: ['erasmus'],
        });

        const workerChildren = provider.getChildren(agentChildren[0] as never) as unknown as Array<Record<string, unknown>>;
        assert.equal(workerChildren.length, 1);
        assert.equal(workerChildren[0].description, 'blocked · needs action');
        assert.match(String(workerChildren[0].tooltip), /Assignment: Verify the restore path/i);
        assert.match(String(workerChildren[0].tooltip), /erasmus: Pause here until the restore state is confirmed\./i);
    });

    it('filters the tree to attention-only lanes when requested', () => {
        const mod = loadModule();
        const client = makeClient();
        const provider = new mod.TeamAppSessionTreeProvider(client as never, 'attention');

        const roots = provider.getChildren() as unknown as Array<Record<string, unknown>>;
        assert.equal(roots[2].label, 'Needs Attention');
        assert.match(String(roots[2].description), /attention only/);

        const agentChildren = provider.getChildren(roots[2] as never) as unknown as Array<Record<string, unknown>>;
        assert.equal(agentChildren.length, 1);
        assert.equal(agentChildren[0].label, 'Erasmus');

        const workerChildren = provider.getChildren(agentChildren[0] as never) as unknown as Array<Record<string, unknown>>;
        assert.equal(workerChildren.length, 1);
        assert.equal(workerChildren[0].label, 'worker 1');
        assert.equal(workerChildren[0].description, 'blocked · needs action');
    });

    it('builds a structured inspection snapshot for harness callers', () => {
        const mod = loadModule();
        const client = makeClient();
        const provider = new mod.TeamAppSessionTreeProvider(client as never);

        const snapshot = provider.inspectSnapshot() as Record<string, unknown>;
        const rootItems = snapshot.rootItems as Array<Record<string, unknown>>;
        const agents = snapshot.agents as Array<Record<string, unknown>>;
        const activeInstances = snapshot.activeInstances as Array<Record<string, unknown>>;

        assert.equal(snapshot.agentFilter, 'all');
        assert.equal(rootItems.length, 4);
        assert.equal(rootItems[0]?.contextValue, 'wizard-session-root');
        assert.equal(rootItems[0]?.command, 'wizard-erasmus.openMainView');
        assert.equal((snapshot.session as Record<string, unknown>).description, 'running · console · 1 active · 1 blocked · 2 pending · 1 incidents');
        assert.equal(agents.length, 2);
        assert.equal(agents[0]?.contextValue, 'wizard-agent');
        assert.equal(agents[0]?.command, 'wizard-erasmus.focusAgent');
        assert.deepEqual(agents[0]?.commandArguments, ['erasmus']);
        assert.equal(agents[0]?.depth, 0);
        assert.equal(agents[1]?.depth, 1);
        assert.equal(activeInstances[0]?.contextValue, 'wizard-active-instance');
        assert.equal(activeInstances[0]?.command, 'wizard-erasmus.attachActiveInstance');
    });
});

moduleCtor._load = moduleLoad;
