import * as fs from 'fs';
import * as os from 'os';
import * as path from 'path';
import * as readline from 'readline';

export interface ClaudePatternCounts {
    missingToolAccess: number;
    manualFallbacks: number;
    capabilityChatter: number;
    completionClaims: number;
    verificationMentions: number;
    memoryRequests: number;
    multiAgentRequests: number;
}

export interface ClaudeConversationIssue {
    severity: 'info' | 'warning';
    code: string;
    message: string;
}

export interface ClaudeConversationSessionInsight {
    fileName: string;
    assistantMessages: number;
    userMessages: number;
    issueScore: number;
    lastUser?: string;
    lastAssistant?: string;
    counts: ClaudePatternCounts;
}

export interface ClaudeConversationInsights {
    enabled: boolean;
    available: boolean;
    projectLogsPath?: string;
    conversationCount: number;
    totalAssistantMessages: number;
    totalUserMessages: number;
    issueSessions: number;
    counts: ClaudePatternCounts;
    alerts: ClaudeConversationIssue[];
    recommendations: string[];
    topIssueSessions: ClaudeConversationSessionInsight[];
    noDataReason?: string;
}

export interface ClaudeConversationOptions {
    projectRoot: string;
    logsPath?: string;
    homeDir?: string;
    enabled?: boolean;
    maxTopSessions?: number;
}

interface MessageEnvelope {
    message?: {
        role?: string;
        content?: string | Array<{ text?: string; content?: string }>;
    };
}

const ASSISTANT_PATTERNS = {
    missingToolAccess: /(do not have access|don'?t have access|cannot access|can'?t access|no access|tool .* unavailable|core file tools.*not available|bash\/shell tool)/i,
    manualFallbacks: /(manual approach|manual reconnect|please run|you(?:'ll| will) need to|open a terminal|guide you)/i,
    capabilityChatter: /(indexing|memory|tool access|capabilities|context window|agent|subagent|tool search|deferred tool)/i,
    completionClaims: /\b(i implemented|i added|i updated|i fixed|i changed|completed|done)\b/i,
    verificationMentions: /\b(pytest|npm test|ctest|verified|verification|compile|build)\b/i,
};

const USER_PATTERNS = {
    memoryRequests: /\b(memory|context|remember|summary|conversation|history|index)\b/i,
    multiAgentRequests: /\b(team|worker|workers|agent|agents|claude|codex|fenrus|delegate|reviewer|overseer)\b/i,
};

function emptyCounts(): ClaudePatternCounts {
    return {
        missingToolAccess: 0,
        manualFallbacks: 0,
        capabilityChatter: 0,
        completionClaims: 0,
        verificationMentions: 0,
        memoryRequests: 0,
        multiAgentRequests: 0,
    };
}

function normalizeSnippet(text: string, limit = 160): string {
    const collapsed = text.replace(/\s+/g, ' ').trim();
    return collapsed.length <= limit ? collapsed : `${collapsed.slice(0, limit - 1)}…`;
}

function tokenize(value: string): string[] {
    return value
        .toLowerCase()
        .replace(/[^a-z0-9]+/g, ' ')
        .trim()
        .split(/\s+/)
        .filter(Boolean);
}

function pathTailMatchScore(projectRoot: string, candidateName: string): number {
    const rootTokens = tokenize(projectRoot);
    const candidateTokens = tokenize(candidateName);
    const basenameTokens = tokenize(path.basename(projectRoot));
    let score = 0;

    if (basenameTokens.length > 0) {
        const basenameJoined = basenameTokens.join('-');
        const candidateJoined = candidateTokens.join('-');
        if (candidateJoined.endsWith(basenameJoined)) {
            score += 40;
        }

        for (const token of basenameTokens) {
            if (candidateTokens.includes(token)) {
                score += 5;
            }
        }
    }

    const tailTokens = rootTokens.slice(-8);
    for (const token of tailTokens) {
        if (candidateTokens.includes(token)) {
            score += 2;
        }
    }

    const normalizedRoot = rootTokens.join('-');
    const normalizedCandidate = candidateTokens.join('-');
    if (normalizedRoot === normalizedCandidate) {
        score += 100;
    }

    return score;
}

function readMessageText(entry: MessageEnvelope): { role?: string; text: string } {
    const message = entry.message;
    if (!message) {
        return { text: '' };
    }

    const content = message.content;
    if (typeof content === 'string') {
        return { role: message.role, text: content };
    }

    if (Array.isArray(content)) {
        const parts = content
            .map((item) => item.text || item.content || '')
            .filter(Boolean);
        return { role: message.role, text: parts.join('\n') };
    }

    return { role: message.role, text: '' };
}

function incrementCounts(target: ClaudePatternCounts, source: Partial<ClaudePatternCounts>): void {
    for (const [key, value] of Object.entries(source) as Array<[keyof ClaudePatternCounts, number | undefined]>) {
        target[key] += value || 0;
    }
}

function buildInsightsUnavailable(options: ClaudeConversationOptions, reason: string): ClaudeConversationInsights {
    return {
        enabled: options.enabled !== false,
        available: false,
        conversationCount: 0,
        totalAssistantMessages: 0,
        totalUserMessages: 0,
        issueSessions: 0,
        counts: emptyCounts(),
        alerts: [{
            severity: 'info',
            code: 'claude-insights-unavailable',
            message: reason,
        }],
        recommendations: [
            'Set `wizard-erasmus.claude.logsPath` if auto-detection cannot find the Claude project conversations folder.',
        ],
        topIssueSessions: [],
        noDataReason: reason,
    };
}

function buildRecommendations(counts: ClaudePatternCounts): string[] {
    const recommendations: string[] = [];

    if (counts.missingToolAccess > 0 || counts.capabilityChatter >= 10) {
        recommendations.push('Require a startup capability handshake: repo root, available tools, missing tools, and first verification command.');
    }

    recommendations.push('Require a completion card before "done": changed files, commands/tests run, results, and remaining risks.');

    if (counts.memoryRequests > 0 || counts.multiAgentRequests > 0) {
        recommendations.push('Keep handoffs bounded: goal, current facts, failing output, next step, and open risks in 6 bullets or fewer.');
    }

    if (counts.manualFallbacks > 0 || counts.capabilityChatter >= 20) {
        recommendations.push('Escalate or restart a worker after repeated tool-access confusion or manual fallback turns instead of continuing the loop.');
    }

    return recommendations.slice(0, 4);
}

function buildAlerts(counts: ClaudePatternCounts, issueSessions: number, conversationCount: number): ClaudeConversationIssue[] {
    const alerts: ClaudeConversationIssue[] = [];

    if (counts.missingToolAccess > 0) {
        alerts.push({
            severity: 'warning',
            code: 'claude-tool-access',
            message: `Claude history recorded ${counts.missingToolAccess} tool-access failures across ${conversationCount} conversations.`,
        });
    }

    if (counts.manualFallbacks > 0) {
        alerts.push({
            severity: 'warning',
            code: 'claude-manual-fallback',
            message: `Claude history recorded ${counts.manualFallbacks} manual fallback turns. Add an escalation threshold instead of staying in manual loops.`,
        });
    }

    if (counts.capabilityChatter >= 20) {
        alerts.push({
            severity: 'info',
            code: 'claude-capability-chatter',
            message: `Claude history spent ${counts.capabilityChatter} assistant turns on capability or tool-state chatter.`,
        });
    }

    if (counts.memoryRequests >= 20) {
        alerts.push({
            severity: 'info',
            code: 'claude-handoff-pressure',
            message: `Users requested memory/context summaries ${counts.memoryRequests} times. Teams need a tighter handoff format.`,
        });
    }

    if (issueSessions >= 5) {
        alerts.push({
            severity: 'info',
            code: 'claude-repeat-issue-sessions',
            message: `${issueSessions} Claude conversations show repeated teamwork friction worth encoding into team protocol.`,
        });
    }

    return alerts;
}

function issueScoreForCounts(counts: ClaudePatternCounts): number {
    let score = 0;
    score += counts.missingToolAccess * 5;
    score += counts.manualFallbacks * 4;
    score += Math.min(counts.capabilityChatter, 8);

    if (counts.completionClaims > counts.verificationMentions) {
        score += 2;
    }

    return score;
}

async function analyzeClaudeLogFile(filePath: string): Promise<ClaudeConversationSessionInsight> {
    const counts = emptyCounts();
    let assistantMessages = 0;
    let userMessages = 0;
    let lastUser = '';
    let lastAssistant = '';

    const stream = fs.createReadStream(filePath, { encoding: 'utf8' });
    const reader = readline.createInterface({
        input: stream,
        crlfDelay: Infinity,
    });

    for await (const line of reader) {
        const trimmed = line.trim();
        if (!trimmed) {
            continue;
        }

        let entry: MessageEnvelope;
        try {
            entry = JSON.parse(trimmed) as MessageEnvelope;
        } catch {
            continue;
        }

        const { role, text } = readMessageText(entry);
        if (!text) {
            continue;
        }

        if (role === 'assistant') {
            assistantMessages += 1;
            lastAssistant = normalizeSnippet(text);

            incrementCounts(counts, {
                missingToolAccess: ASSISTANT_PATTERNS.missingToolAccess.test(text) ? 1 : 0,
                manualFallbacks: ASSISTANT_PATTERNS.manualFallbacks.test(text) ? 1 : 0,
                capabilityChatter: ASSISTANT_PATTERNS.capabilityChatter.test(text) ? 1 : 0,
                completionClaims: ASSISTANT_PATTERNS.completionClaims.test(text) ? 1 : 0,
                verificationMentions: ASSISTANT_PATTERNS.verificationMentions.test(text) ? 1 : 0,
            });
        } else if (role === 'user') {
            userMessages += 1;
            lastUser = normalizeSnippet(text);

            incrementCounts(counts, {
                memoryRequests: USER_PATTERNS.memoryRequests.test(text) ? 1 : 0,
                multiAgentRequests: USER_PATTERNS.multiAgentRequests.test(text) ? 1 : 0,
            });
        }
    }

    reader.close();
    stream.close();

    return {
        fileName: path.basename(filePath),
        assistantMessages,
        userMessages,
        issueScore: issueScoreForCounts(counts),
        lastUser,
        lastAssistant,
        counts,
    };
}

export function findClaudeProjectLogDir(projectRoot: string, options: Pick<ClaudeConversationOptions, 'logsPath' | 'homeDir'> = {}): string | undefined {
    const explicit = options.logsPath?.trim();
    if (explicit) {
        const resolved = path.resolve(explicit);
        return fs.existsSync(resolved) && fs.statSync(resolved).isDirectory()
            ? resolved
            : undefined;
    }

    const projectsRoot = path.join(options.homeDir || os.homedir(), '.claude', 'projects');
    if (!fs.existsSync(projectsRoot) || !fs.statSync(projectsRoot).isDirectory()) {
        return undefined;
    }

    const candidates = fs.readdirSync(projectsRoot, { withFileTypes: true })
        .filter((entry) => entry.isDirectory())
        .map((entry) => ({
            fullPath: path.join(projectsRoot, entry.name),
            score: pathTailMatchScore(projectRoot, entry.name),
        }))
        .filter((entry) => entry.score > 0)
        .sort((left, right) => right.score - left.score);

    return candidates[0]?.fullPath;
}

export async function analyzeClaudeConversationLogs(options: ClaudeConversationOptions): Promise<ClaudeConversationInsights> {
    if (options.enabled === false) {
        return buildInsightsUnavailable(options, 'Claude conversation insights are disabled in settings.');
    }

    const projectLogsPath = findClaudeProjectLogDir(options.projectRoot, options);
    if (!projectLogsPath) {
        return buildInsightsUnavailable(options, 'Claude project conversations were not found.');
    }

    const files = fs.readdirSync(projectLogsPath, { withFileTypes: true })
        .filter((entry) => entry.isFile() && entry.name.toLowerCase().endsWith('.jsonl'))
        .map((entry) => path.join(projectLogsPath, entry.name))
        .sort((left, right) => left.localeCompare(right));

    if (files.length === 0) {
        return buildInsightsUnavailable(options, 'Claude project folder exists but contains no JSONL conversations.');
    }

    const counts = emptyCounts();
    const sessions: ClaudeConversationSessionInsight[] = [];
    let totalAssistantMessages = 0;
    let totalUserMessages = 0;

    for (const filePath of files) {
        const session = await analyzeClaudeLogFile(filePath);
        sessions.push(session);
        totalAssistantMessages += session.assistantMessages;
        totalUserMessages += session.userMessages;
        incrementCounts(counts, session.counts);
    }

    const issueSessions = sessions.filter((session) => session.issueScore > 0).length;
    const maxTopSessions = Math.max(1, options.maxTopSessions || 5);

    return {
        enabled: true,
        available: true,
        projectLogsPath,
        conversationCount: sessions.length,
        totalAssistantMessages,
        totalUserMessages,
        issueSessions,
        counts,
        alerts: buildAlerts(counts, issueSessions, sessions.length),
        recommendations: buildRecommendations(counts),
        topIssueSessions: [...sessions]
            .sort((left, right) => right.issueScore - left.issueScore || right.assistantMessages - left.assistantMessages)
            .slice(0, maxTopSessions),
    };
}

export function buildClaudeInsightsMarkdown(insights: ClaudeConversationInsights): string {
    const lines = [
        '# Claude Conversation Insights',
        '',
        `Available: ${insights.available ? 'yes' : 'no'}`,
        `Log directory: ${insights.projectLogsPath || '(not found)'}`,
        `Conversations scanned: ${insights.conversationCount}`,
        `Assistant messages: ${insights.totalAssistantMessages}`,
        `User messages: ${insights.totalUserMessages}`,
        '',
        '## Observed Patterns',
        `- Missing tool access: ${insights.counts.missingToolAccess}`,
        `- Manual fallbacks: ${insights.counts.manualFallbacks}`,
        `- Capability chatter: ${insights.counts.capabilityChatter}`,
        `- Completion claims: ${insights.counts.completionClaims}`,
        `- Verification mentions: ${insights.counts.verificationMentions}`,
        `- Memory/context requests: ${insights.counts.memoryRequests}`,
        `- Multi-agent requests: ${insights.counts.multiAgentRequests}`,
        `- Issue sessions: ${insights.issueSessions}`,
        '',
        '## Alerts',
    ];

    if (insights.alerts.length === 0) {
        lines.push('- No conversation-derived alerts.');
    } else {
        for (const alert of insights.alerts) {
            lines.push(`- [${alert.severity}] ${alert.message}`);
        }
    }

    lines.push('', '## Recommended Protocol Updates');
    for (const recommendation of insights.recommendations) {
        lines.push(`- ${recommendation}`);
    }

    lines.push('', '## Notable Sessions');
    if (insights.topIssueSessions.length === 0) {
        lines.push('- No sessions were scored.');
    } else {
        for (const session of insights.topIssueSessions) {
            lines.push(`- ${session.fileName}: score ${session.issueScore}, ${session.userMessages} user turns, ${session.assistantMessages} assistant turns`);
            if (session.lastUser) {
                lines.push(`  last user: ${session.lastUser}`);
            }
            if (session.lastAssistant) {
                lines.push(`  last assistant: ${session.lastAssistant}`);
            }
        }
    }

    if (insights.noDataReason) {
        lines.push('', `Reason: ${insights.noDataReason}`);
    }

    return lines.join('\n');
}
