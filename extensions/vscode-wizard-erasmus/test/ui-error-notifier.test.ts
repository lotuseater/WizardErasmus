import assert from 'node:assert/strict';
import { describe, it } from 'node:test';

const moduleCtor = require('module') as { _load: (...args: unknown[]) => unknown };
const moduleLoad = moduleCtor._load.bind(moduleCtor);

function loadNotifierHarness() {
    const shown: string[] = [];
    const mockVscode = {
        window: {
            showErrorMessage: async (message: string) => {
                shown.push(message);
            },
        },
    };

    moduleCtor._load = function patchedLoad(request: unknown, parent: unknown, isMain: unknown) {
        if (request === 'vscode') {
            return mockVscode;
        }
        return moduleLoad(request, parent, isMain);
    };

    for (const key of Object.keys(require.cache)) {
        if (key.includes('extensions/vscode-wizard-erasmus') && key.endsWith('.js')) {
            delete require.cache[key];
        }
    }

    const notifier = require('../src/ui-error-notifier') as typeof import('../src/ui-error-notifier');
    return {
        shown,
        notifier,
        restore() {
            moduleCtor._load = moduleLoad;
        },
    };
}

describe('ui error notifier', () => {
    it('suppresses repeated noisy recovery tracebacks under one key', async () => {
        const harness = loadNotifierHarness();
        try {
            const notifier = harness.notifier.createUiErrorNotifier();
            await notifier.show('Recovery action failed: Traceback (most recent call last): File "<stdin>", line 1');
            await notifier.show('Recovery action failed: Traceback (most recent call last): File "<string>", line 99');
            assert.deepEqual(harness.shown, [
                'Recovery action failed: Traceback (most recent call last): File "<stdin>", line 1',
            ]);
        } finally {
            harness.restore();
        }
    });

    it('suppresses repeated stale-session messages', async () => {
        const harness = loadNotifierHarness();
        try {
            const notifier = harness.notifier.createUiErrorNotifier();
            await notifier.show('The selected Wizard session is no longer available. The extension refreshed the live session list. Attach a live session and retry the action if needed.');
            await notifier.show('The selected Wizard session is no longer available. The extension disconnected from the stale run. Start a new session and retry the action if needed.');
            assert.equal(harness.shown.length, 1);
        } finally {
            harness.restore();
        }
    });

    it('throttles different noisy recovery messages as one group', async () => {
        const harness = loadNotifierHarness();
        try {
            const notifier = harness.notifier.createUiErrorNotifier();
            await notifier.show('Recovery action failed: Instance not found');
            await notifier.show('worker-123: Restart did not recover the worker.');
            assert.deepEqual(harness.shown, ['Recovery action failed: Instance not found']);
        } finally {
            harness.restore();
        }
    });
});
