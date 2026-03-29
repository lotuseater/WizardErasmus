import assert from 'node:assert/strict';
import { describe, it } from 'node:test';
import * as fs from 'fs';
import * as os from 'os';
import * as path from 'path';

import { defaultWizardSearchRoots, findWizardRoot } from '../src/paths';

function makeTempTree(): string {
    const root = fs.mkdtempSync(path.join(os.tmpdir(), 'wizard-ext-'));
    fs.mkdirSync(path.join(root, 'src', 'mcp'), { recursive: true });
    fs.writeFileSync(path.join(root, 'src', 'mcp', 'wizard_db.py'), '# test');
    fs.writeFileSync(path.join(root, 'src', 'mcp', 'wizard_mcp_server.py'), '# test');
    fs.mkdirSync(path.join(root, 'extensions', 'vscode-wizard-erasmus'), { recursive: true });
    return root;
}

describe('paths', () => {
    it('finds the wizard root by walking upward', () => {
        const root = makeTempTree();
        const extensionPath = path.join(root, 'extensions', 'vscode-wizard-erasmus');
        const resolved = findWizardRoot([extensionPath]);
        assert.equal(resolved, root);
    });

    it('keeps explicit roots first in the search list', () => {
        const roots = defaultWizardSearchRoots('C:/ext', ['C:/workspace'], 'C:/explicit');
        assert.equal(roots[0], path.resolve('C:/explicit'));
        assert.equal(roots[1], path.resolve('C:/workspace'));
    });
});
