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

    constructor(label: string) {
        this.label = label;
    }
}

class FakeThemeIcon {
    constructor(public id: string) {}
}

class FakeThemeColor {
    constructor(public id: string) {}
}

class FakeEventEmitter<T> {
    private listeners: Array<(e: T) => void> = [];
    readonly event = (listener: (e: T) => void) => {
        this.listeners.push(listener);
        return { dispose: () => {} };
    };
    fire(data: T): void {
        for (const l of this.listeners) { l(data); }
    }
    dispose(): void { this.listeners = []; }
}

function loadWithMockVscode() {
    const mockVscode = {
        TreeItem: FakeTreeItem,
        TreeItemCollapsibleState,
        ThemeIcon: FakeThemeIcon,
        ThemeColor: FakeThemeColor,
        EventEmitter: FakeEventEmitter,
        window: {
            showInputBox: async () => undefined,
            showInformationMessage: async () => undefined,
            showErrorMessage: async () => undefined,
            showWarningMessage: async () => undefined,
        },
        workspace: { openTextDocument: async () => ({}) },
    };

    moduleCtor._load = function patchedLoad(request: unknown, parent: unknown, isMain: unknown) {
        if (request === 'vscode') {
            return mockVscode;
        }
        return moduleLoad(request, parent, isMain);
    };

    for (const key of Object.keys(require.cache)) {
        if (key.includes('team-tree-view') || key.includes('wizard-service') || key.includes('recovery')) {
            delete require.cache[key];
        }
    }

    return require('../src/team-tree-view') as typeof import('../src/team-tree-view');
}

describe('team-tree-view', () => {
    describe('TreeNode structure', () => {
        it('exports TreeNode interface shape', () => {
            const mod = loadWithMockVscode();
            // Verify module loads without error and exports expected members
            assert.ok(mod.TeamTreeProvider, 'Should export TeamTreeProvider');
            assert.ok(mod.promptCreateTeam, 'Should export promptCreateTeam');
        });
    });

    describe('promptCreateTeam name generation', () => {
        it('generates a slug from task description', async () => {
            const mockVscode = {
                TreeItem: FakeTreeItem,
                TreeItemCollapsibleState,
                ThemeIcon: FakeThemeIcon,
                ThemeColor: FakeThemeColor,
                EventEmitter: FakeEventEmitter,
                window: {
                    showInputBox: async () => 'Refactor Auth Module!',
                    showInformationMessage: async () => undefined,
                    showErrorMessage: async () => undefined,
                    showWarningMessage: async () => undefined,
                },
                workspace: { openTextDocument: async () => ({}) },
            };

            moduleCtor._load = function patchedLoad(request: unknown, parent: unknown, isMain: unknown) {
                if (request === 'vscode') {
                    return mockVscode;
                }
                return moduleLoad(request, parent, isMain);
            };

            for (const key of Object.keys(require.cache)) {
                if (key.includes('team-tree-view') || key.includes('wizard-service') || key.includes('recovery')) {
                    delete require.cache[key];
                }
            }
            const mod = require('../src/team-tree-view') as typeof import('../src/team-tree-view');

            let createdName = '';
            const mockService = {
                createTeam: async (name: string, _task: string) => {
                    createdName = name;
                    return { team_id: 'test-1', bootstrap: { workers: [] }, subtasks: [], fenrus: { attached: false } };
                },
            };

            await mod.promptCreateTeam(mockService as never);
            assert.equal(createdName, 'refactor-auth-module');
        });

        it('returns null when user cancels input', async () => {
            const mockVscode = {
                TreeItem: FakeTreeItem,
                TreeItemCollapsibleState,
                ThemeIcon: FakeThemeIcon,
                ThemeColor: FakeThemeColor,
                EventEmitter: FakeEventEmitter,
                window: {
                    showInputBox: async () => undefined,
                    showInformationMessage: async () => undefined,
                    showErrorMessage: async () => undefined,
                    showWarningMessage: async () => undefined,
                },
                workspace: { openTextDocument: async () => ({}) },
            };

            moduleCtor._load = function patchedLoad(request: unknown, parent: unknown, isMain: unknown) {
                if (request === 'vscode') {
                    return mockVscode;
                }
                return moduleLoad(request, parent, isMain);
            };

            for (const key of Object.keys(require.cache)) {
                if (key.includes('team-tree-view')) {
                    delete require.cache[key];
                }
            }
            const mod = require('../src/team-tree-view') as typeof import('../src/team-tree-view');

            const result = await mod.promptCreateTeam({} as never);
            assert.equal(result, null);
        });

        it('shows error message when createTeam fails', async () => {
            const errors: string[] = [];
            const mockVscode = {
                TreeItem: FakeTreeItem,
                TreeItemCollapsibleState,
                ThemeIcon: FakeThemeIcon,
                ThemeColor: FakeThemeColor,
                EventEmitter: FakeEventEmitter,
                window: {
                    showInputBox: async () => 'Some task',
                    showInformationMessage: async () => undefined,
                    showErrorMessage: async (msg: string) => { errors.push(msg); },
                    showWarningMessage: async () => undefined,
                },
                workspace: { openTextDocument: async () => ({}) },
            };

            moduleCtor._load = function patchedLoad(request: unknown, parent: unknown, isMain: unknown) {
                if (request === 'vscode') {
                    return mockVscode;
                }
                return moduleLoad(request, parent, isMain);
            };

            for (const key of Object.keys(require.cache)) {
                if (key.includes('team-tree-view')) {
                    delete require.cache[key];
                }
            }
            const mod = require('../src/team-tree-view') as typeof import('../src/team-tree-view');

            const mockService = {
                createTeam: async () => { throw new Error('Network error'); },
            };

            const result = await mod.promptCreateTeam(mockService as never);
            assert.equal(result, null);
            assert.equal(errors.length, 1);
            assert.match(errors[0], /Network error/);
        });
    });
});

// Restore
moduleCtor._load = moduleLoad;
