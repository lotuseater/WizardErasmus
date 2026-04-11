import * as vscode from 'vscode';

import { EmbeddedWizardClient } from './embedded-wizard-client';
import { TeamAppClient } from './team-app-client';
import { loadTeamAppSettings } from './team-app-resolver';
import { WizardShellClient } from './wizard-shell-client';

export function createWizardShellClient(
    context: vscode.ExtensionContext,
    output: vscode.OutputChannel,
): WizardShellClient {
    const settings = loadTeamAppSettings(context);
    if (settings.mode === 'extension' || settings.mode === 'auto') {
        return new EmbeddedWizardClient(context, output);
    }
    return new TeamAppClient(context, output);
}
