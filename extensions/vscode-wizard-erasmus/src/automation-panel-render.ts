export interface AutomationPanelTeamSummary {
    id: string;
    name: string;
    task: string;
    status: string;
    memberCount: number;
    workerCount: number;
    fenrusAttached: boolean;
}

export interface AutomationPanelState {
    generatedAt: string;
    teamCount: number;
    workerCount: number;
    fenrusAvailable: boolean;
    recoveryEnabled: boolean;
    lastMessage?: string;
    teams: AutomationPanelTeamSummary[];
}

function escapeHtml(value: string): string {
    return value
        .replace(/&/g, '&amp;')
        .replace(/</g, '&lt;')
        .replace(/>/g, '&gt;')
        .replace(/"/g, '&quot;')
        .replace(/'/g, '&#39;');
}

function renderTeamCard(team: AutomationPanelTeamSummary): string {
    return [
        `<article class="team-card" data-team-id="${escapeHtml(team.id)}">`,
        `<h3>${escapeHtml(team.name)}</h3>`,
        `<p class="meta">Status: ${escapeHtml(team.status)} | Members: ${team.memberCount} | Workers: ${team.workerCount}</p>`,
        `<p class="meta">Fenrus attached: ${team.fenrusAttached ? 'yes' : 'no'}</p>`,
        `<p class="task">${escapeHtml(team.task)}</p>`,
        '<div class="team-actions">',
        `<button type="button" data-action="bootstrapTeam" data-team-id="${escapeHtml(team.id)}">Bootstrap Team</button>`,
        `<button type="button" data-action="addFenrus" data-team-id="${escapeHtml(team.id)}">Add Fenrus</button>`,
        `<button type="button" data-action="applyProtocol" data-team-id="${escapeHtml(team.id)}">Apply Protocol</button>`,
        '</div>',
        '</article>',
    ].join('');
}

export function renderAutomationPanel(state: AutomationPanelState): string {
    const teamCards = state.teams.length > 0
        ? state.teams.map((team) => renderTeamCard(team)).join('\n')
        : '<div class="empty">No teams yet. Use the demo seed or create a real team.</div>';

    return `<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0" />
  <title>Wizard Erasmus Automation Panel</title>
  <style>
    :root {
      color-scheme: light;
      --bg: #f3efe5;
      --panel: #fffaf0;
      --line: #d7c7a7;
      --text: #24170b;
      --muted: #6f5b44;
      --accent: #9d4d14;
      --accent-strong: #6f2e05;
      --ok: #2b6f3a;
    }
    * { box-sizing: border-box; }
    body {
      margin: 0;
      padding: 20px;
      background: linear-gradient(180deg, #f7f2e8 0%, var(--bg) 100%);
      color: var(--text);
      font: 14px/1.45 "Segoe UI", "Helvetica Neue", sans-serif;
    }
    .shell {
      max-width: 1080px;
      margin: 0 auto;
      display: grid;
      gap: 16px;
    }
    .panel {
      background: var(--panel);
      border: 1px solid var(--line);
      border-radius: 14px;
      padding: 18px;
      box-shadow: 0 10px 24px rgba(59, 40, 17, 0.08);
    }
    h1, h2, h3 { margin: 0; }
    h1 {
      font-size: 24px;
      letter-spacing: 0.03em;
    }
    .sub {
      color: var(--muted);
      margin-top: 6px;
    }
    .stats {
      display: grid;
      grid-template-columns: repeat(auto-fit, minmax(150px, 180px));
      gap: 10px;
      margin-top: 16px;
    }
    .stat {
      background: #fff;
      border: 1px solid var(--line);
      border-radius: 12px;
      padding: 12px;
    }
    .stat strong {
      display: block;
      font-size: 20px;
      margin-bottom: 4px;
    }
    .toolbar {
      display: grid;
      grid-template-columns: repeat(2, 220px);
      gap: 12px;
      justify-content: start;
    }
    .toolbar button, .team-actions button, .form button {
      min-height: 46px;
      border: 0;
      border-radius: 10px;
      padding: 10px 14px;
      font: inherit;
      font-weight: 700;
      color: white;
      background: linear-gradient(180deg, var(--accent) 0%, var(--accent-strong) 100%);
      cursor: pointer;
    }
    .toolbar button.secondary, .team-actions button.secondary {
      background: linear-gradient(180deg, #47677a 0%, #294354 100%);
    }
    .toolbar button.ghost {
      background: linear-gradient(180deg, #5b6a3b 0%, #3a4a20 100%);
    }
    .hint {
      color: var(--muted);
      margin-top: 10px;
    }
    .form {
      display: grid;
      gap: 10px;
      grid-template-columns: 220px 1fr 220px;
      align-items: start;
    }
    .form input, .form textarea {
      width: 100%;
      border: 1px solid var(--line);
      border-radius: 10px;
      background: white;
      padding: 11px 12px;
      font: inherit;
      color: var(--text);
    }
    .form textarea {
      min-height: 76px;
      resize: vertical;
    }
    .message {
      border-left: 4px solid var(--ok);
      padding: 12px 14px;
      background: #f2f8f2;
      color: #1f4727;
      border-radius: 10px;
      font-weight: 600;
    }
    .teams {
      display: grid;
      gap: 12px;
    }
    .team-card {
      background: #fff;
      border: 1px solid var(--line);
      border-radius: 12px;
      padding: 14px;
      display: grid;
      gap: 8px;
    }
    .meta, .task, .empty {
      margin: 0;
      color: var(--muted);
    }
    .team-actions {
      display: flex;
      flex-wrap: wrap;
      gap: 10px;
    }
  </style>
</head>
<body>
  <div class="shell">
    <section class="panel">
      <h1>Wizard Erasmus Automation Panel</h1>
      <p class="sub">Stable controls for DAB, visual smoke tests, and fast operator actions. Hotkeys: <strong>1</strong> seed demo, <strong>2</strong> refresh, <strong>3</strong> health, <strong>4</strong> snapshot.</p>
      <div class="stats">
        <div class="stat"><strong>${state.teamCount}</strong>Active Teams</div>
        <div class="stat"><strong>${state.workerCount}</strong>Tracked Workers</div>
        <div class="stat"><strong>${state.fenrusAvailable ? 'Yes' : 'No'}</strong>Fenrus CLI</div>
        <div class="stat"><strong>${state.recoveryEnabled ? 'On' : 'Off'}</strong>Recovery</div>
      </div>
    </section>
    <section class="panel">
      <div class="toolbar">
        <button type="button" data-action="seedDemoTeam">[1] Seed Demo Team</button>
        <button type="button" data-action="refresh">[2] Refresh</button>
        <button type="button" class="secondary" data-action="runHealthCheck">[3] Run Health Check</button>
        <button type="button" class="ghost" data-action="exportSnapshot">[4] Export Snapshot</button>
      </div>
      <p class="hint">The demo seed avoids real agent launches. It creates Erasmus/Fenrus/workers in the shared DB so OCR and click automation can verify the UI safely.</p>
    </section>
    <section class="panel">
      <h2>Create Real Team</h2>
      <div class="form">
        <input id="team-name" type="text" value="automation-demo-real" aria-label="Team name" />
        <textarea id="team-task" aria-label="Team task">Refactor auth, run tests, and prepare a review-ready patch.</textarea>
        <button type="button" data-action="createRealTeam">Create Real Team</button>
      </div>
    </section>
    ${state.lastMessage ? `<section class="panel"><div class="message">${escapeHtml(state.lastMessage)}</div></section>` : ''}
    <section class="panel">
      <h2>Teams</h2>
      <p class="sub">Generated at ${escapeHtml(state.generatedAt)}</p>
      <div class="teams">${teamCards}</div>
    </section>
  </div>
  <script>
    const vscode = acquireVsCodeApi();
    const post = (payload) => vscode.postMessage(payload);
    const byId = (id) => document.getElementById(id);

    document.addEventListener('click', (event) => {
      const button = event.target.closest('button[data-action]');
      if (!button) {
        return;
      }
      const action = button.getAttribute('data-action');
      const teamId = button.getAttribute('data-team-id');
      if (action === 'createRealTeam') {
        post({
          action,
          name: byId('team-name')?.value || '',
          task: byId('team-task')?.value || '',
        });
        return;
      }
      post({ action, teamId });
    });

    window.addEventListener('keydown', (event) => {
      const target = event.target;
      if (target instanceof HTMLInputElement || target instanceof HTMLTextAreaElement) {
        return;
      }
      if (event.key === '1') {
        post({ action: 'seedDemoTeam' });
      } else if (event.key === '2') {
        post({ action: 'refresh' });
      } else if (event.key === '3') {
        post({ action: 'runHealthCheck' });
      } else if (event.key === '4') {
        post({ action: 'exportSnapshot' });
      }
    });
  </script>
</body>
</html>`;
}
