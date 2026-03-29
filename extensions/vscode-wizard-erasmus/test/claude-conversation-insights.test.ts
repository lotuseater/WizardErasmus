import assert from 'node:assert/strict';
import * as fs from 'fs';
import * as os from 'os';
import * as path from 'path';
import { after, describe, it } from 'node:test';

import {
    analyzeClaudeConversationLogs,
    buildClaudeInsightsMarkdown,
    findClaudeProjectLogDir,
} from '../src/claude-conversation-insights';

function writeJsonl(filePath: string, lines: Array<Record<string, unknown>>): void {
    fs.writeFileSync(filePath, lines.map((line) => JSON.stringify(line)).join('\n'), 'utf8');
}

describe('claude-conversation-insights', () => {
    const tempRoot = fs.mkdtempSync(path.join(os.tmpdir(), 'wizard-claude-'));

    after(() => {
        fs.rmSync(tempRoot, { recursive: true, force: true });
    });

    it('finds the best matching Claude project folder', () => {
        const projectsRoot = path.join(tempRoot, '.claude', 'projects');
        fs.mkdirSync(path.join(projectsRoot, 'unrelated-project'), { recursive: true });
        const expected = path.join(projectsRoot, 'c--Users-Oleh-Documents-GitHub-Wizard-Erasmus');
        fs.mkdirSync(expected, { recursive: true });

        const resolved = findClaudeProjectLogDir(
            'C:\\Users\\Oleh\\Documents\\GitHub\\Wizard_Erasmus',
            { homeDir: tempRoot },
        );

        assert.equal(resolved, expected);
    });

    it('analyzes local Claude JSONL conversations and emits recommendations', async () => {
        const projectsRoot = path.join(tempRoot, '.claude', 'projects', 'c--Users-Oleh-Documents-GitHub-Wizard-Erasmus');
        fs.mkdirSync(projectsRoot, { recursive: true });
        writeJsonl(path.join(projectsRoot, 'session-1.jsonl'), [
            { message: { role: 'user', content: 'Please summarize memory and context for the team.' } },
            { message: { role: 'assistant', content: 'I do not have access to the core file tools, so I can guide you manually.' } },
            { message: { role: 'assistant', content: 'Done. I updated the plan. Please run pytest after this.' } },
        ]);
        writeJsonl(path.join(projectsRoot, 'session-2.jsonl'), [
            { message: { role: 'user', content: 'Add another worker and keep the agent handoff brief.' } },
            { message: { role: 'assistant', content: 'The manual approach is to open a terminal and continue. Memory and tool access are the main issues.' } },
        ]);

        const insights = await analyzeClaudeConversationLogs({
            projectRoot: 'C:\\Users\\Oleh\\Documents\\GitHub\\Wizard_Erasmus',
            homeDir: tempRoot,
        });

        assert.equal(insights.available, true);
        assert.equal(insights.conversationCount, 2);
        assert.equal(insights.counts.missingToolAccess, 1);
        assert.equal(insights.counts.manualFallbacks, 3);
        assert.equal(insights.counts.memoryRequests, 1);
        assert.equal(insights.counts.multiAgentRequests, 2);
        assert.equal(insights.recommendations.some((item) => /capability handshake/i.test(item)), true);
        assert.equal(insights.alerts.some((alert) => alert.code === 'claude-manual-fallback'), true);
        assert.match(buildClaudeInsightsMarkdown(insights), /Claude Conversation Insights/);
    });
});
