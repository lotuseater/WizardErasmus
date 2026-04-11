import * as vscode from 'vscode';

const DUPLICATE_ERROR_WINDOW_MS = 8_000;
const NOISY_RECOVERY_WINDOW_MS = 30_000;

export interface ErrorNotifier {
    show(message: string): Promise<void>;
}

function normalizeMessageKey(message: string): string {
    const normalized = message.trim().replace(/\s+/g, ' ');
    const lower = normalized.toLowerCase();

    if (lower.startsWith('recovery action failed:')) {
        if (lower.includes('instance not found') || lower.includes('target instance')) {
            return 'recovery-action-failed:missing-instance';
        }
        if (lower.includes('traceback')) {
            return 'recovery-action-failed:traceback';
        }
        return `recovery-action-failed:${lower.split(':').slice(1).join(':').trim()}`;
    }

    if (lower.includes('selected wizard session is no longer available')) {
        return 'wizard-session:no-longer-available';
    }

    if (/^worker-[^:]+:\s+restart did not recover the worker\.?$/i.test(normalized)) {
        return 'worker-restart-did-not-recover';
    }

    return normalized;
}

function duplicateWindowMs(messageKey: string): number {
    if (
        messageKey.startsWith('recovery-action-failed:')
        || messageKey === 'wizard-session:no-longer-available'
        || messageKey === 'worker-restart-did-not-recover'
    ) {
        return NOISY_RECOVERY_WINDOW_MS;
    }
    return DUPLICATE_ERROR_WINDOW_MS;
}

export function createUiErrorNotifier(log?: { appendLine(message: string): void }): ErrorNotifier {
    const lastShownAt = new Map<string, number>();

    return {
        async show(message: string): Promise<void> {
            const trimmed = message.trim();
            if (!trimmed) {
                return;
            }
            const messageKey = normalizeMessageKey(trimmed);
            const now = Date.now();
            const last = lastShownAt.get(messageKey) || 0;
            const windowMs = duplicateWindowMs(messageKey);
            if (now - last < windowMs) {
                log?.appendLine(`[wizard-erasmus] suppressed duplicate error popup: ${trimmed}`);
                return;
            }
            lastShownAt.set(messageKey, now);
            await vscode.window.showErrorMessage(trimmed);
        },
    };
}
