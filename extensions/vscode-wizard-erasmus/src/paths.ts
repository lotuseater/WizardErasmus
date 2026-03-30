import * as fs from 'fs';
import * as path from 'path';

const REQUIRED_MARKERS = [
    ['src', 'mcp', 'wizard_db.py'],
    ['src', 'mcp', 'wizard_mcp_server.py'],
];

function normalizeCandidate(candidate: string): string {
    return fs.existsSync(candidate) && fs.statSync(candidate).isFile()
        ? path.dirname(candidate)
        : candidate;
}

function hasWizardMarkers(root: string): boolean {
    return REQUIRED_MARKERS.every((parts) => fs.existsSync(path.join(root, ...parts)));
}

export function uniquePaths(paths: Array<string | undefined>): string[] {
    const seen = new Set<string>();
    const result: string[] = [];

    for (const entry of paths) {
        if (!entry) {
            continue;
        }

        const normalized = path.resolve(entry);
        if (seen.has(normalized)) {
            continue;
        }

        seen.add(normalized);
        result.push(normalized);
    }

    return result;
}

export function findWizardRoot(searchRoots: string[]): string | undefined {
    for (const root of uniquePaths(searchRoots)) {
        let current = normalizeCandidate(root);

        while (true) {
            if (hasWizardMarkers(current)) {
                return current;
            }

            const parent = path.dirname(current);
            if (parent === current) {
                break;
            }

            current = parent;
        }
    }

    return undefined;
}

export function defaultWizardSearchRoots(extensionPath: string, workspaceFolders: string[], explicitRoot?: string): string[] {
    // The global extension install sits at ~/.vscode/extensions/wizard-erasmus.wizard-erasmus-X.Y.Z/
    // which is NOT inside the Wizard_Erasmus repo.  We add the original repo location
    // baked into the extension path (two dirs up from extensions/vscode-wizard-erasmus/)
    // and also try the source location for development setups.
    const repoFromExtension = path.resolve(extensionPath, '..', '..');
    const userHome = process.env.USERPROFILE || process.env.HOME || '';

    return uniquePaths([
        explicitRoot,
        ...workspaceFolders,
        extensionPath,
        path.join(extensionPath, '..'),
        repoFromExtension,
        process.env.WIZARD_ERASMUS_ROOT,
        // Common install locations as last resort
        userHome ? path.join(userHome, 'Documents', 'GitHub', 'Wizard_Erasmus') : undefined,
    ]);
}
