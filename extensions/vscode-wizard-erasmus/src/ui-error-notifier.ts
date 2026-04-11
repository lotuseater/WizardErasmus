import * as vscode from 'vscode';

const DUPLICATE_ERROR_WINDOW_MS = 8_000;

export interface ErrorNotifier {
    show(message: string): Promise<void>;
}

export function createUiErrorNotifier(log?: { appendLine(message: string): void }): ErrorNotifier {
    const lastShownAt = new Map<string, number>();

    return {
        async show(message: string): Promise<void> {
            const trimmed = message.trim();
            if (!trimmed) {
                return;
            }
            const now = Date.now();
            const last = lastShownAt.get(trimmed) || 0;
            if (now - last < DUPLICATE_ERROR_WINDOW_MS) {
                log?.appendLine(`[wizard-erasmus] suppressed duplicate error popup: ${trimmed}`);
                return;
            }
            lastShownAt.set(trimmed, now);
            await vscode.window.showErrorMessage(trimmed);
        },
    };
}
