import * as fs from 'fs';
import * as fsp from 'fs/promises';
import * as path from 'path';

import { TeamAppStoredConnection } from './team-app-types';

export interface TeamAppAutomationResponseEnvelope {
    seq?: number;
    status?: string;
    error?: {
        code?: string;
        message?: string;
    };
    msg?: string;
    [key: string]: unknown;
}

export interface TeamAppAutomationRequestEnvelope extends Record<string, unknown> {
    seq: number;
    cmd: string;
}

export interface TeamAppTransport {
    maxKnownSeq(connection: Pick<TeamAppStoredConnection, 'respPath'>): Promise<number>;
    sendRequest(
        connection: Pick<TeamAppStoredConnection, 'cmdPath' | 'respPath'>,
        request: TeamAppAutomationRequestEnvelope,
        timeoutMs: number,
    ): Promise<TeamAppAutomationResponseEnvelope>;
}

function delay(ms: number): Promise<void> {
    return new Promise((resolve) => setTimeout(resolve, ms));
}

export class FileTeamAppTransport implements TeamAppTransport {
    constructor(private readonly pollIntervalMs = 200) {}

    async maxKnownSeq(connection: Pick<TeamAppStoredConnection, 'respPath'>): Promise<number> {
        if (!fs.existsSync(connection.respPath)) {
            return 0;
        }
        try {
            const content = await fsp.readFile(connection.respPath, 'utf-8');
            let maxSeq = 0;
            for (const line of content.split(/\r?\n/)) {
                if (!line.trim()) {
                    continue;
                }
                try {
                    const payload = JSON.parse(line) as TeamAppAutomationResponseEnvelope;
                    if (typeof payload.seq === 'number') {
                        maxSeq = Math.max(maxSeq, payload.seq);
                    }
                } catch {
                    continue;
                }
            }
            return maxSeq;
        } catch {
            return 0;
        }
    }

    async sendRequest(
        connection: Pick<TeamAppStoredConnection, 'cmdPath' | 'respPath'>,
        request: TeamAppAutomationRequestEnvelope,
        timeoutMs: number,
    ): Promise<TeamAppAutomationResponseEnvelope> {
        const tempPath = `${connection.cmdPath}.tmp`;
        await fsp.mkdir(path.dirname(connection.cmdPath), { recursive: true });
        await fsp.writeFile(tempPath, JSON.stringify(request), 'utf-8');
        await fsp.rename(tempPath, connection.cmdPath);
        return this.waitForResponse(connection.respPath, request.seq, timeoutMs);
    }

    private async waitForResponse(
        respPath: string,
        seq: number,
        timeoutMs: number,
    ): Promise<TeamAppAutomationResponseEnvelope> {
        const deadline = Date.now() + timeoutMs;
        while (Date.now() < deadline) {
            if (fs.existsSync(respPath)) {
                const content = await fsp.readFile(respPath, 'utf-8');
                for (const line of content.split(/\r?\n/)) {
                    if (!line.trim()) {
                        continue;
                    }
                    try {
                        const payload = JSON.parse(line) as TeamAppAutomationResponseEnvelope;
                        if (payload.seq === seq) {
                            return payload;
                        }
                    } catch {
                        continue;
                    }
                }
            }
            await delay(this.pollIntervalMs);
        }
        throw new Error(`Timed out waiting for Wizard runtime response to seq=${seq}`);
    }
}
