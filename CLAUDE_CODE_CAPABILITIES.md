# Claude Code — Skills & Capabilities

## Skills (Slash Commands)

Skills are specialized prompts invoked with `/skill-name` syntax.

| Skill | What it does |
|-------|-------------|
| `/simplify` | Reviews changed code for reuse, quality, and efficiency, then fixes issues found |
| `/update-config` | Configures Claude Code settings — permissions, env vars, hooks, automated behaviors |
| `/keybindings-help` | Helps customize keyboard shortcuts and keybindings |
| `/loop` | Runs a prompt or command on a recurring interval (e.g., `/loop 5m /simplify`) |
| `/schedule` | Creates cron-scheduled remote agents that run automatically |
| `/claude-api` | Helps build apps using the Claude API / Anthropic SDK / Agent SDK |

### Most Useful for Everyday Coding

- **`/simplify`** — Great after finishing a feature or refactor. It audits your diff for redundancy, quality issues, and efficiency problems, then applies fixes.
- **`/loop`** — Useful for polling: watching a deploy, repeatedly running tests, or babysitting CI.
- **`/update-config`** — Handy for setting up hooks (e.g., "run lint before every commit") or adding tool permissions so you stop getting prompted.

## Built-in Capabilities

These are always available without needing to invoke a skill.

### File Operations

| Capability | Description |
|------------|-------------|
| **Read** | Read any file (code, images, PDFs, Jupyter notebooks) with line-number support and range selection |
| **Write** | Create new files from scratch |
| **Edit** | Precise string-replacement edits in existing files (sends only the diff) |
| **Glob** | Fast file pattern matching (e.g., `**/*.cpp`, `src/**/*.ts`) |
| **Grep** | Content search powered by ripgrep — regex, glob filters, context lines, multiline matching |

### Shell & Execution

| Capability | Description |
|------------|-------------|
| **Bash** | Execute arbitrary shell commands with timeout control and background mode |
| **Notebook Edit** | Edit Jupyter notebook cells in place |

### Research & Web

| Capability | Description |
|------------|-------------|
| **Web Search** | Search the web for documentation, APIs, error messages, etc. |
| **Web Fetch** | Fetch and read content from URLs |

### Planning & Task Management

| Capability | Description |
|------------|-------------|
| **Plan Mode** | Design implementation strategies before writing code — step-by-step plans with architectural trade-offs |
| **Todo / Tasks** | Break work into discrete steps, track progress through a task list |

### Sub-Agents (Parallelism)

Claude Code can launch specialized sub-agents that run concurrently:

| Agent Type | Description |
|------------|-------------|
| **Explore** | Fast codebase exploration — find files, search for keywords, answer structural questions |
| **Plan** | Software architect agent for designing implementation plans |
| **General-purpose** | Autonomous multi-step research and task execution |

Multiple agents can run **in parallel**, making it efficient to research several questions or search across different parts of a codebase simultaneously.

### Git & GitHub

| Capability | Description |
|------------|-------------|
| **Git operations** | Commit, branch, diff, log, status — all via shell |
| **GitHub CLI (`gh`)** | Create PRs, manage issues, view checks, comment on PRs, work with releases |
| **PR creation** | Analyzes all commits, drafts title and description, pushes and creates the PR |
| **Commit authoring** | Reads diff + recent history, drafts a message matching repo style |

### Memory (Persistent Across Conversations)

Claude Code maintains a file-based memory system with four types:

| Type | Purpose |
|------|---------|
| **User** | Your role, preferences, expertise — tailors responses to you |
| **Feedback** | Corrections and confirmations — so guidance is never repeated |
| **Project** | Ongoing work context, goals, deadlines, decisions |
| **Reference** | Pointers to external systems (Linear, Slack, Grafana, etc.) |

### Scheduling & Automation

| Capability | Description |
|------------|-------------|
| **Cron triggers** | Schedule agents to run on a cron schedule (via `/schedule`) |
| **Hooks** | Configure shell commands that run in response to events (e.g., before commit, after tool call) |
| **Loop** | Run a command repeatedly on an interval (via `/loop`) |

## Model Information

- **Default model**: Claude Opus 4.6 (1M context window)
- **Available models**: Opus 4.6, Sonnet 4.6, Haiku 4.5
- **Fast mode**: Same Opus 4.6 model with faster output (toggle with `/fast`)
