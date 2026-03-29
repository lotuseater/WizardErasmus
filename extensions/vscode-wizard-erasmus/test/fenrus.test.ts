import assert from 'node:assert/strict';
import { describe, it } from 'node:test';

import { buildFenrusInitialInstruction, buildFenrusProtocolText } from '../src/fenrus';

describe('fenrus', () => {
    it('builds a brief structured protocol', () => {
        const protocol = buildFenrusProtocolText(2, 3);
        assert.match(protocol, /Wizard draft: Wizard leads with about 60% of the voice/i);
        assert.match(protocol, /Fenrus reply/);
        assert.match(protocol, /Mutual check/i);
        assert.match(protocol, /Wizard resolution/);
        assert.match(protocol, /Final approval/);
        assert.match(protocol, /approved jointly/i);
        assert.match(protocol, /2 rounds total/);
    });

    it('injects team metadata into the initial instruction', () => {
        const prompt = buildFenrusInitialInstruction({
            teamId: 'team-42',
            teamName: 'auth-refactor',
            task: 'Refactor authentication and tests',
            subtasks: ['Split auth service', 'Add regression tests'],
        });

        assert.match(prompt, /team-42/);
        assert.match(prompt, /auth-refactor/);
        assert.match(prompt, /Split auth service/);
        assert.match(prompt, /two directors of the team/i);
        assert.match(prompt, /Wizard has the lead voice, about 60%/i);
        assert.match(prompt, /check each other periodically/i);
        assert.match(prompt, /redirect a worker, pause a bad approach, ask for stronger verification, or take over a fix/i);
        assert.match(prompt, /Output style: brief headings/);
    });
});
