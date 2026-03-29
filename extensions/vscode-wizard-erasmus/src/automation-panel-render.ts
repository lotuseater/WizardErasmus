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
    overlayEnabled: boolean;
    hintsVisible: boolean;
    extensionVersion: string;
    lastMessage: string;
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

function renderTeamCard(team: AutomationPanelTeamSummary, index: number): string {
    const escapedId = escapeHtml(team.id);
    return [
        `<article class="team-card" data-team-id="${escapedId}" data-testid="automation-team-card" data-team-slot="${index}">`,
        '<div class="team-card-header">',
        `<h3>${escapeHtml(team.name)}</h3>`,
        `<span class="status-badge">${escapeHtml(team.status)}</span>`,
        '</div>',
        `<p class="meta">Members: ${team.memberCount} | Workers: ${team.workerCount} | Fenrus attached: ${team.fenrusAttached ? 'yes' : 'no'}</p>`,
        `<p class="task">${escapeHtml(team.task)}</p>`,
        '<div class="team-actions">',
        `<button type="button" class="action-button" data-testid="bootstrap-team-${escapedId}" data-hotspot-source="true" data-hotspot-label="Bootstrap ${escapeHtml(team.name)}" data-action="bootstrapTeam" data-team-id="${escapedId}">Bootstrap Team</button>`,
        `<button type="button" class="action-button secondary" data-testid="add-fenrus-${escapedId}" data-hotspot-source="true" data-hotspot-label="Add Fenrus to ${escapeHtml(team.name)}" data-action="addFenrus" data-team-id="${escapedId}">Add Fenrus</button>`,
        `<button type="button" class="action-button ghost" data-testid="apply-protocol-${escapedId}" data-hotspot-source="true" data-hotspot-label="Apply protocol to ${escapeHtml(team.name)}" data-action="applyProtocol" data-team-id="${escapedId}">Apply Protocol</button>`,
        '</div>',
        '</article>',
    ].join('');
}

export function renderAutomationPanel(state: AutomationPanelState): string {
    const teamCards = state.teams.length > 0
        ? state.teams.map((team, index) => renderTeamCard(team, index)).join('\n')
        : '<div class="empty" data-testid="automation-empty-state">No teams yet. Use the demo seed or create a real team.</div>';

    const lastMessage = state.lastMessage || 'Ready. Use the docked automation view for fast OCR-safe actions.';
    const bodyClass = state.hintsVisible ? 'hints-visible' : 'hints-hidden';

    return `<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0" />
  <title>Wizard Erasmus Automation</title>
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
      --secondary: #47677a;
      --secondary-strong: #294354;
      --ghost: #5b6a3b;
      --ghost-strong: #3a4a20;
      --ok: #2b6f3a;
      --hint-fill: rgba(157, 77, 20, 0.12);
      --hint-outline: rgba(157, 77, 20, 0.75);
    }
    * { box-sizing: border-box; }
    html, body {
      margin: 0;
      min-height: 100%;
    }
    body {
      position: relative;
      padding: 16px;
      background: linear-gradient(180deg, #f7f2e8 0%, var(--bg) 100%);
      color: var(--text);
      font: 13px/1.45 "Segoe UI", "Helvetica Neue", sans-serif;
    }
    .shell {
      position: relative;
      display: grid;
      gap: 14px;
      padding-bottom: 24px;
    }
    .panel {
      background: var(--panel);
      border: 1px solid var(--line);
      border-radius: 14px;
      padding: 16px;
      box-shadow: 0 8px 22px rgba(59, 40, 17, 0.08);
    }
    .panel-header,
    .panel-subheader,
    .team-card-header {
      display: flex;
      align-items: center;
      justify-content: space-between;
      gap: 10px;
      flex-wrap: wrap;
    }
    h1, h2, h3, p {
      margin: 0;
    }
    h1 {
      font-size: 22px;
      letter-spacing: 0.03em;
    }
    h2 {
      font-size: 16px;
    }
    .sub {
      color: var(--muted);
      margin-top: 6px;
    }
    .version-badge,
    .status-badge {
      display: inline-flex;
      align-items: center;
      gap: 6px;
      border-radius: 999px;
      border: 1px solid var(--line);
      background: #fff;
      color: var(--muted);
      padding: 6px 10px;
      font-size: 12px;
      font-weight: 700;
      white-space: nowrap;
    }
    .stats {
      display: grid;
      grid-template-columns: repeat(auto-fit, minmax(130px, 1fr));
      gap: 10px;
    }
    .stat {
      background: #fff;
      border: 1px solid var(--line);
      border-radius: 12px;
      padding: 11px 12px;
    }
    .stat strong {
      display: block;
      font-size: 18px;
      margin-bottom: 4px;
    }
    .toolbar {
      display: grid;
      grid-template-columns: repeat(2, minmax(0, 1fr));
      gap: 10px;
    }
    .action-button {
      min-height: 44px;
      border: 0;
      border-radius: 10px;
      padding: 10px 12px;
      font: inherit;
      font-weight: 700;
      color: white;
      background: linear-gradient(180deg, var(--accent) 0%, var(--accent-strong) 100%);
      cursor: pointer;
    }
    .action-button.secondary {
      background: linear-gradient(180deg, var(--secondary) 0%, var(--secondary-strong) 100%);
    }
    .action-button.ghost {
      background: linear-gradient(180deg, var(--ghost) 0%, var(--ghost-strong) 100%);
    }
    .hint {
      color: var(--muted);
      margin-top: 10px;
    }
    .message {
      border-left: 4px solid var(--ok);
      padding: 12px 14px;
      background: #f2f8f2;
      color: #1f4727;
      border-radius: 10px;
      font-weight: 700;
    }
    .message span {
      display: block;
      font-weight: 500;
      margin-top: 4px;
    }
    .form {
      display: grid;
      gap: 10px;
      grid-template-columns: 1fr;
      align-items: start;
      margin-top: 10px;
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
    .teams {
      display: grid;
      gap: 12px;
      margin-top: 10px;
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
      color: var(--muted);
    }
    .team-actions {
      display: flex;
      flex-wrap: wrap;
      gap: 10px;
    }
    .empty {
      border: 1px dashed var(--line);
      border-radius: 12px;
      padding: 18px;
      background: rgba(255, 255, 255, 0.65);
    }
    .automation-overlay {
      position: fixed;
      inset: 0;
      z-index: 40;
      pointer-events: none;
    }
    .overlay-hit {
      position: fixed;
      border-radius: 10px;
      border: 0;
      padding: 0;
      margin: 0;
      background: transparent;
      pointer-events: auto;
      cursor: pointer;
    }
    .overlay-hit .overlay-label {
      display: none;
    }
    body.hints-visible .overlay-hit {
      outline: 2px dashed var(--hint-outline);
      background: var(--hint-fill);
      box-shadow: inset 0 0 0 1px rgba(255,255,255,0.35);
    }
    body.hints-visible .overlay-hit .overlay-label {
      display: inline-flex;
      position: absolute;
      top: 4px;
      left: 4px;
      max-width: calc(100% - 8px);
      border-radius: 999px;
      background: rgba(36, 23, 11, 0.84);
      color: white;
      padding: 3px 8px;
      font-size: 11px;
      font-weight: 700;
      white-space: nowrap;
      overflow: hidden;
      text-overflow: ellipsis;
    }
    body.hints-hidden .overlay-hit {
      outline: none;
    }
    @media (max-width: 560px) {
      .toolbar {
        grid-template-columns: 1fr;
      }
    }
  </style>
</head>
<body class="${bodyClass}">
  <div class="shell" data-testid="automation-shell">
    <section class="panel" data-testid="automation-header-panel">
      <div class="panel-header">
        <div>
          <h1>Wizard Erasmus Automation</h1>
          <p class="sub">Docked sidebar surface for DAB, seeded smoke tests, and fast controls.</p>
        </div>
        <span class="version-badge" data-testid="automation-version-badge">v${escapeHtml(state.extensionVersion)} | overlay ${state.overlayEnabled ? 'on' : 'off'} | hints ${state.hintsVisible ? 'on' : 'off'}</span>
      </div>
    </section>
    <section class="panel" data-testid="automation-toolbar-panel">
      <div class="toolbar">
        <button type="button" class="action-button" data-testid="seed-demo-team" data-hotspot-source="true" data-hotspot-label="Seed Demo Team" data-action="seedDemoTeam">[1] Seed Demo Team</button>
        <button type="button" class="action-button secondary" data-testid="refresh-automation" data-hotspot-source="true" data-hotspot-label="Refresh Automation View" data-action="refresh">[2] Refresh</button>
        <button type="button" class="action-button secondary" data-testid="run-health-check" data-hotspot-source="true" data-hotspot-label="Run Health Check" data-action="runHealthCheck">[3] Run Health Check</button>
        <button type="button" class="action-button ghost" data-testid="export-snapshot" data-hotspot-source="true" data-hotspot-label="Export Snapshot" data-action="exportSnapshot">[4] Export Snapshot</button>
        <button type="button" class="action-button ghost" data-testid="toggle-hints" data-hotspot-source="true" data-hotspot-label="Toggle Automation Hints" data-action="toggleHints">[5] Toggle Hints</button>
      </div>
      <p class="hint">Hotkeys map to the same actions. The overlay only intercepts the hotspot rectangles above visible controls. Turn hints on when DAB needs visible outlines.</p>
    </section>
    <section class="panel" data-testid="automation-last-action-panel">
      <div class="message" data-testid="automation-last-action">Last action: ${escapeHtml(lastMessage)}<span>Generated at ${escapeHtml(state.generatedAt)}</span></div>
    </section>
    <section class="panel" data-testid="automation-stats-panel">
      <div class="stats">
        <div class="stat"><strong>${state.teamCount}</strong>Active Teams</div>
        <div class="stat"><strong>${state.workerCount}</strong>Tracked Workers</div>
        <div class="stat"><strong>${state.fenrusAvailable ? 'Yes' : 'No'}</strong>Fenrus CLI</div>
        <div class="stat"><strong>${state.recoveryEnabled ? 'On' : 'Off'}</strong>Recovery</div>
      </div>
    </section>
    <section class="panel" data-testid="automation-create-team-panel">
      <div class="panel-subheader">
        <h2>Create Real Team</h2>
        <span class="version-badge">Surface: docked sidebar</span>
      </div>
      <div class="form">
        <input id="team-name" type="text" value="automation-demo-real" aria-label="Team name" />
        <textarea id="team-task" aria-label="Team task">Refactor auth, run tests, and prepare a review-ready patch.</textarea>
        <button type="button" class="action-button" data-testid="create-real-team" data-hotspot-source="true" data-hotspot-label="Create Real Team" data-action="createRealTeam">Create Real Team</button>
      </div>
    </section>
    <section class="panel" data-testid="automation-teams-panel">
      <div class="panel-subheader">
        <h2>Teams</h2>
        <span class="version-badge">${state.teams.length} team cards</span>
      </div>
      <div class="teams">${teamCards}</div>
    </section>
  </div>
  <div id="automation-overlay" class="automation-overlay" aria-hidden="true" data-testid="automation-overlay"></div>
  <script>
    const vscode = acquireVsCodeApi();
    const overlayEnabled = ${state.overlayEnabled ? 'true' : 'false'};
    const hintsVisible = ${state.hintsVisible ? 'true' : 'false'};
    const overlay = document.getElementById('automation-overlay');
    const byId = (id) => document.getElementById(id);

    const postAction = (payload) => vscode.postMessage(payload);

    const buildPayload = (source) => {
      const action = source.getAttribute('data-action');
      const teamId = source.getAttribute('data-team-id');
      if (action === 'createRealTeam') {
        return {
          action,
          name: byId('team-name')?.value || '',
          task: byId('team-task')?.value || '',
        };
      }
      if (action === 'toggleHints') {
        return {
          action,
          visible: !hintsVisible,
        };
      }
      return {
        action,
        teamId,
      };
    };

    const syncHotspots = () => {
      if (!overlay) {
        return;
      }
      overlay.innerHTML = '';
      if (!overlayEnabled) {
        return;
      }
      const sources = Array.from(document.querySelectorAll('[data-hotspot-source="true"]'));
      for (const source of sources) {
        const rect = source.getBoundingClientRect();
        if (rect.width < 4 || rect.height < 4) {
          continue;
        }
        const hit = document.createElement('button');
        hit.type = 'button';
        hit.className = 'overlay-hit';
        hit.style.left = rect.left + 'px';
        hit.style.top = rect.top + 'px';
        hit.style.width = rect.width + 'px';
        hit.style.height = rect.height + 'px';
        const testId = source.getAttribute('data-testid');
        if (testId) {
          hit.setAttribute('data-testid', 'overlay-' + testId);
        }
        const label = source.getAttribute('data-hotspot-label') || source.textContent || 'automation hotspot';
        hit.title = label;
        const badge = document.createElement('span');
        badge.className = 'overlay-label';
        badge.textContent = label;
        hit.appendChild(badge);
        hit.addEventListener('click', () => {
          postAction(buildPayload(source));
        });
        overlay.appendChild(hit);
      }
    };

    document.addEventListener('click', (event) => {
      const target = event.target.closest('[data-action]');
      if (!target) {
        return;
      }
      postAction(buildPayload(target));
    });

    window.addEventListener('keydown', (event) => {
      const target = event.target;
      if (target instanceof HTMLInputElement || target instanceof HTMLTextAreaElement) {
        return;
      }
      if (event.key === '1') {
        postAction({ action: 'seedDemoTeam' });
      } else if (event.key === '2') {
        postAction({ action: 'refresh' });
      } else if (event.key === '3') {
        postAction({ action: 'runHealthCheck' });
      } else if (event.key === '4') {
        postAction({ action: 'exportSnapshot' });
      } else if (event.key === '5') {
        postAction({ action: 'toggleHints', visible: !hintsVisible });
      }
    });

    window.addEventListener('load', () => {
      syncHotspots();
      requestAnimationFrame(syncHotspots);
    });
    window.addEventListener('resize', syncHotspots);
    window.addEventListener('scroll', syncHotspots, true);
  </script>
</body>
</html>`;
}
