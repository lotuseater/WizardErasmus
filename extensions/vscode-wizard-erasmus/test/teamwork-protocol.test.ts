import assert from 'node:assert/strict';
import { describe, it } from 'node:test';

import { buildTeamworkProtocolEntries, summarizeTeamworkProtocol } from '../src/teamwork-protocol';

describe('teamwork-protocol', () => {
    it('builds the expected protocol entries', () => {
        const entries = buildTeamworkProtocolEntries();

        assert.equal(entries.length, 6);
        assert.deepEqual(entries.map((entry) => entry.key), [
            'protocol_fenrus_role',
            'protocol_fenrus_authority',
            'protocol_capability_check',
            'protocol_completion_evidence',
            'protocol_handoff_summary',
            'protocol_escalation',
        ]);
        assert.equal(entries[0].priority, 'critical');
        assert.match(entries[0].value, /jointly/i);
        assert.match(entries[1].value, /redirect a worker/i);
        assert.match(entries[3].value, /changed files/i);
        assert.match(entries[4].value, /6 bullets/i);
    });

    it('summarizes the protocol in one line', () => {
        assert.match(summarizeTeamworkProtocol(), /Fenrus/i);
        assert.match(summarizeTeamworkProtocol(), /capability check/i);
        assert.match(summarizeTeamworkProtocol(), /handoff/i);
    });
});
