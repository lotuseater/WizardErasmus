# Pre-Run Setup And Onboarding UX Research

Date: 2026-04-02
Scope: pre-execution user journey in `src/team_app/app_window.cpp`, `src/team_app/app_window.h`, and `src/team_app/README.md`

## Executive answer

Short answer: not yet.

- A first-time user can tell where to type a task and how to start a run.
- A first-time user cannot reliably tell what the setup controls mean, which settings are safe, or which hidden prerequisites must already be satisfied.
- Safe startup currently depends on hidden knowledge because the default launcher is Codex, `Dangerous mode` is enabled by default, and Codex trust/setup checks happen only after the user starts the run.

## What the current product exposes before execution

Observed in `AppWindow::onCreate`, `AppWindow::createToolbar`, `AppWindow::refreshDefaultLauncherUi`, `AppWindow::buildProfileFromToolbar`, `AppWindow::onGoClicked`, and `AppWindow::ensureProjectTrust`:

1. The default startup profile is Codex with `dangerous_mode = true`.
2. The visible pre-run controls are:
   - `Task Prompt`
   - `Go`
   - `Launcher`
   - `Model`
   - `Dangerous mode`
   - `Command Override`
3. The task box supports multiline input, but Enter submits immediately and Shift+Enter inserts a newline.
4. The task box has no placeholder or example prompt.
5. `Model` and `Command Override` have cue banners, but those banners only say that the fields are optional, not when or why they should be used.
6. The launcher choices are `Codex`, `Claude (legacy)`, and `Custom (legacy)`.
7. The initial chat area provides only two high-level boot messages from Erasmus and Fenrus.
8. The status bar starts at `Ready | 0 agents | MCP: not_checked Trust: not_checked`.
9. Starting a Codex-backed run can fail for reasons the UI does not explain up front:
   - Codex CLI missing
   - MCP bridge missing or misconfigured
   - project trust not yet granted in `~/.codex/config.toml`
10. The README tells the user to run the binary, type a task, and press `Go`, but it does not explain launcher selection, model override, dangerous mode, command override, Codex trust, or a recommended safe first-run path.

## Findings

### 1. The app teaches "how to start", but not "how to start safely"

The UI makes the start action obvious: there is a large prompt box, a `Go` button, and Enter submits. That part is understandable.

What is missing is safe intent-setting:

- `Dangerous mode` is visible, but there is no inline explanation of what it actually does.
- In code, that checkbox maps to `--dangerously-bypass-approvals-and-sandbox` for Codex execution.
- The default is enabled, which means the risky path is the silent default.

Impact:

- A new user may start with the most permissive execution mode without realizing it.
- A cautious user has no obvious way to tell whether unchecking it still allows useful work or changes the run model entirely.

### 2. The setup surface is too advanced for first-run onboarding

All launch controls are shown immediately:

- launcher preset
- model override
- dangerous mode
- command override

That is useful for power users, but the interface does not distinguish between:

- required choices
- recommended defaults
- expert overrides

The visible labels also assume prior knowledge:

- `Claude (legacy)` implies historical context the UI never explains
- `Custom (legacy)` is even less self-explanatory
- `Command Override` exposes a low-level escape hatch without guardrails

Impact:

- The toolbar invites configuration before the app has established a mental model.
- Users who do not already know these launchers will not know when to leave defaults alone versus when to change them.

### 3. Hidden prerequisites are surfaced only after the user commits to a run

For Codex, the app performs meaningful preflight checks:

- CLI availability
- MCP server setup
- project trust in Codex config

Those checks are good, but they happen reactively. The user learns about them only after pressing `Go`.

The trust flow is especially important:

- the app may prompt to write a trust entry into `~/.codex/config.toml`
- the README does not warn the user that this will happen
- the main window does not preview why the prompt will appear

Impact:

- first-run startup feels surprising instead of guided
- users can interpret the trust dialog as an error or unexpected side effect
- missing launcher dependencies look like runtime failures instead of setup tasks

### 4. The toolbar explains mechanics better than meaning

The task hint says `Enter sends. Shift+Enter adds a newline.` That is accurate and useful.

The rest of the toolbar mostly explains mechanics, not intent:

- `Model override (optional)` does not explain when to override the model
- `Optional launch command override` does not explain the risk of deviating from the default
- `Dangerous mode` does not explain the permissions consequence

Impact:

- the user can operate the controls, but not make informed choices
- the highest-risk control has the least explanatory copy

### 5. The current status affordances are technically correct but weak for onboarding

The initial status bar says:

- `Ready`
- `0 agents`
- `MCP: not_checked  Trust: not_checked`

This is useful implementation state, but weak onboarding copy. A first-time user is unlikely to know:

- what `MCP` means here
- whether `not_checked` is normal
- whether anything must be fixed before starting

Impact:

- the UI exposes internal readiness state without translating it into a user decision
- the user must infer whether the system is actually ready

### 6. README onboarding is too thin for the actual setup model

The README is currently good as a developer note for someone already familiar with the app. It is not yet a first-run guide.

Missing from the README run/onboarding path:

- which launcher is recommended
- what `Dangerous mode` means
- what `Model` and `Command Override` are for
- what happens on the first Codex run
- what to do if Codex is not installed or trusted
- a shortest-path "safe first run" recipe

Impact:

- the README under-describes the real behavior of the application
- users need to learn by trial and error inside the UI

## Research comparison: current patterns in agent tools

### OpenAI Codex

OpenAI's current Codex CLI guidance explicitly distinguishes approval modes and makes the safe mode the default. The Help Center describes:

- `Suggest` as the default mode for safe exploration
- `Auto Edit` for automatic file edits with command confirmation
- `Full Auto` for read/write/execute autonomy inside a sandboxed environment

This is materially clearer than a single `Dangerous mode` checkbox because it frames the choice as a policy level, not a hidden implementation flag.

Source:

- OpenAI Help Center, "OpenAI Codex CLI - Getting Started"  
  https://help.openai.com/en/articles/11096431-openai-codex-ci-getting-started

### Claude Code

Anthropic's documentation emphasizes permission-based operation and explicit modes. Current docs describe:

- permission rules with `allow`, `ask`, and `deny`
- default permission prompting
- a `plan` mode
- an `acceptEdits` mode
- a `bypassPermissions` mode

That framing gives users a clear safety ladder. Team App currently exposes only a launcher selector plus an unexplained dangerous-mode toggle, which is weaker onboarding for the same class of decision.

Sources:

- Anthropic Docs, "Claude Code settings"  
  https://docs.anthropic.com/en/docs/claude-code/settings
- Anthropic Docs, "Security"  
  https://docs.anthropic.com/en/docs/claude-code/security

### LangGraph / human-in-the-loop systems

LangChain's current human-in-the-loop docs describe a pattern where risky actions surface as explicit interrupts, execution pauses safely, and state is persisted so the workflow can resume after a decision. The important onboarding lesson is not just runtime recovery; it is that systems should clearly tell users:

- what kind of action may require approval
- what happens when execution pauses
- how resume works

Team App already has trust and safety transitions in the pre-run path, but it does not explain them until after the user hits a blocker.

Sources:

- LangChain Docs, "Human-in-the-loop"  
  https://docs.langchain.com/oss/javascript/langchain/human-in-the-loop
- LangChain Docs, "Persistence"  
  https://docs.langchain.com/oss/javascript/langgraph/persistence

### CrewAI

CrewAI's current product docs foreground quickstart, kickoff inputs, guardrails, and observability. The product positioning is relevant here: modern multi-agent tools tend to put structured task definition and guardrails ahead of low-level runner configuration.

Team App does the opposite on first render: it exposes launcher internals before it explains what a good first task or safe kickoff looks like.

Sources:

- CrewAI Docs homepage  
  https://docs.crewai.com/en
- CrewAI Docs, "POST /kickoff"  
  https://docs.crewai.com/en/api-reference/kickoff

## Answers to the assigned questions

### Can a first-time user understand how to configure the app?

Partially, but not confidently.

They can see that the app has a task box and start button. They cannot easily infer:

- which launcher they should choose
- whether they should touch model or command overrides
- what prerequisites Codex requires
- which configuration is the recommended first-run path

### Can a first-time user understand what each setup control does?

Not well enough.

- `Task Prompt` and `Go` are clear.
- `Model` and `Command Override` are only superficially clear.
- `Dangerous mode` is not sufficiently explained.
- `Claude (legacy)` and `Custom (legacy)` are labels without context.

### Can a first-time user start safely without hidden knowledge?

No.

This answer is based on verified current behavior:

- the default launch path is Codex
- `Dangerous mode` is enabled by default
- Codex trust/setup requirements are disclosed only after startup begins
- the README does not provide a safe first-run recipe

## Improvement themes

1. Safe defaults before expert flexibility
- The safest useful mode should be the default and the UI should say so explicitly.

2. Progressive disclosure
- Keep launcher internals and command overrides available, but move them behind an `Advanced` affordance.

3. Visible preflight readiness
- Check launcher, trust, and bridge status before the run starts, not only after `Go`.

4. Meaning-first copy
- Explain consequences in user language, not only implementation language.

5. First-run guidance in both UI and README
- The README should match the actual product setup path.

## Recommended direction

The highest-value change is to redesign the pre-run toolbar around a guided kickoff:

- task first
- recommended execution mode second
- advanced launch controls collapsed
- readiness summary visible before `Go`

That would align Team App more closely with how current agent tools explain permissions, kickoff, and guardrails.

