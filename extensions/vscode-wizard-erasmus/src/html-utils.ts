/**
 * Escape HTML special characters to prevent XSS in webview content.
 */
export function escapeHtml(text: string): string {
    return text
        .replace(/&/g, '&amp;')
        .replace(/</g, '&lt;')
        .replace(/>/g, '&gt;')
        .replace(/"/g, '&quot;')
        .replace(/'/g, '&#39;');
}

export interface StyleUris {
    sharedCss: string;
    panelCss: string;
}

/**
 * Resolve webview-safe URIs for the shared and panel-specific stylesheets.
 *
 * The vscode types are accepted as `any` to avoid a top-level `import * as vscode`
 * which breaks unit tests that run outside the VS Code extension host.
 */
export function resolveStyleUris(
    webview: { asWebviewUri(uri: unknown): { toString(): string } },
    extensionUri: unknown,
    panelCssName: string,
): StyleUris {
    // eslint-disable-next-line @typescript-eslint/no-require-imports
    const vscode = require('vscode') as typeof import('vscode');
    const stylesDir = vscode.Uri.joinPath(extensionUri as import('vscode').Uri, 'media', 'styles');
    return {
        sharedCss: webview.asWebviewUri(vscode.Uri.joinPath(stylesDir, 'shared.css')).toString(),
        panelCss: webview.asWebviewUri(vscode.Uri.joinPath(stylesDir, panelCssName)).toString(),
    };
}
