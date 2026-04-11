import assert from 'node:assert/strict';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { describe, it } from 'node:test';

import { FileTeamAppTransport } from '../src/team-app-transport';

function makeConnection(root: string, name: string) {
    const dir = path.join(root, name);
    fs.mkdirSync(dir, { recursive: true });
    const cmdPath = path.join(dir, `${name}_cmd.json`);
    const respPath = path.join(dir, `${name}_resp.jsonl`);
    fs.writeFileSync(cmdPath, '', 'utf-8');
    fs.writeFileSync(respPath, '', 'utf-8');
    return {
        cmdPath,
        respPath,
    };
}

describe('team-app transport', () => {
    it('tracks the highest known sequence while ignoring malformed lines', async () => {
        const tempRoot = fs.mkdtempSync(path.join(os.tmpdir(), 'wizard-team-app-transport-'));
        const connection = makeConnection(tempRoot, 'seq');
        fs.writeFileSync(connection.respPath, [
            '{"seq":2,"status":"ok"}',
            'not-json',
            '{"seq":7,"status":"ok"}',
            '{"status":"ok"}',
            '',
        ].join('\n'), 'utf-8');

        const transport = new FileTeamAppTransport(5);
        const maxSeq = await transport.maxKnownSeq(connection);

        assert.equal(maxSeq, 7);

        fs.rmSync(tempRoot, { recursive: true, force: true });
    });

    it('writes a request atomically and waits for the matching response', async () => {
        const tempRoot = fs.mkdtempSync(path.join(os.tmpdir(), 'wizard-team-app-transport-'));
        const connection = makeConnection(tempRoot, 'request');
        const transport = new FileTeamAppTransport(5);

        const responder = (async () => {
            const deadline = Date.now() + 5000;
            while (Date.now() < deadline) {
                const content = fs.readFileSync(connection.cmdPath, 'utf-8').trim();
                if (content) {
                    const request = JSON.parse(content);
                    assert.equal(request.cmd, 'inspect');
                    assert.equal(request.seq, 3);
                    assert.equal(request.include_summary, true);
                    fs.appendFileSync(connection.respPath, `${JSON.stringify({
                        seq: 3,
                        status: 'ok',
                        snapshot: {
                            session_title: 'Transport Session',
                        },
                    })}\n`, 'utf-8');
                    return;
                }
                await new Promise((resolve) => setTimeout(resolve, 10));
            }
            throw new Error('timed out waiting for transport request');
        })();

        const response = await transport.sendRequest(connection, {
            seq: 3,
            cmd: 'inspect',
            include_summary: true,
        }, 1000);
        await responder;

        assert.equal(response.status, 'ok');
        assert.equal((response.snapshot as { session_title?: string }).session_title, 'Transport Session');
        assert.equal(fs.existsSync(`${connection.cmdPath}.tmp`), false);

        fs.rmSync(tempRoot, { recursive: true, force: true });
    });
});
