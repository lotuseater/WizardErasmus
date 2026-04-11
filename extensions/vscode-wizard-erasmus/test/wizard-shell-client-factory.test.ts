import assert from 'node:assert/strict';
import { describe, it } from 'node:test';

const moduleCtor = require('module') as { _load: (...args: unknown[]) => unknown };
const moduleLoad = moduleCtor._load.bind(moduleCtor);

describe('wizard shell client factory', () => {
    it('prefers the embedded client for extension and auto modes', () => {
        const created: string[] = [];

        moduleCtor._load = function patchedLoad(request: unknown, parent: unknown, isMain: unknown) {
            if (request === 'vscode') {
                return {};
            }
            if (request === './team-app-resolver') {
                return {
                    loadTeamAppSettings: () => ({ mode: 'extension' }),
                };
            }
            if (request === './embedded-wizard-client') {
                return {
                    EmbeddedWizardClient: class {
                        constructor() {
                            created.push('embedded');
                        }
                    },
                };
            }
            if (request === './team-app-client') {
                return {
                    TeamAppClient: class {
                        constructor() {
                            created.push('external');
                        }
                    },
                };
            }
            return moduleLoad(request, parent, isMain);
        };

        for (const key of Object.keys(require.cache)) {
            if (key.includes('wizard-shell-client-factory')) {
                delete require.cache[key];
            }
        }

        const mod = require('../src/wizard-shell-client-factory') as typeof import('../src/wizard-shell-client-factory');
        mod.createWizardShellClient({} as never, {} as never);
        assert.deepEqual(created, ['embedded']);

        moduleCtor._load = moduleLoad;
    });

    it('keeps the external Team App client for console mode', () => {
        const created: string[] = [];

        moduleCtor._load = function patchedLoad(request: unknown, parent: unknown, isMain: unknown) {
            if (request === 'vscode') {
                return {};
            }
            if (request === './team-app-resolver') {
                return {
                    loadTeamAppSettings: () => ({ mode: 'console' }),
                };
            }
            if (request === './embedded-wizard-client') {
                return {
                    EmbeddedWizardClient: class {
                        constructor() {
                            created.push('embedded');
                        }
                    },
                };
            }
            if (request === './team-app-client') {
                return {
                    TeamAppClient: class {
                        constructor() {
                            created.push('external');
                        }
                    },
                };
            }
            return moduleLoad(request, parent, isMain);
        };

        for (const key of Object.keys(require.cache)) {
            if (key.includes('wizard-shell-client-factory')) {
                delete require.cache[key];
            }
        }

        const mod = require('../src/wizard-shell-client-factory') as typeof import('../src/wizard-shell-client-factory');
        mod.createWizardShellClient({} as never, {} as never);
        assert.deepEqual(created, ['external']);

        moduleCtor._load = moduleLoad;
    });
});
