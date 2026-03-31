import { escapeHtml, StyleUris } from './html-utils';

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

/** @deprecated Use StyleUris from html-utils instead */
export type AutomationPanelStyleUris = StyleUris;

export function renderAutomationPanel(state: AutomationPanelState, styleUris?: StyleUris): string {
    const teamCards = state.teams.length > 0
        ? state.teams.map((team, index) => renderTeamCard(team, index)).join('\n')
        : '<div class="empty" data-testid="automation-empty-state">No teams yet. Use the demo seed or create a real team.</div>';

    const lastMessage = state.lastMessage || 'Ready. Use the docked automation view for fast OCR-safe actions.';
    const bodyClass = state.hintsVisible ? 'hints-visible' : 'hints-hidden';

    const styleBlock = styleUris
        ? `<link rel="stylesheet" href="${styleUris.sharedCss}" />\n  <link rel="stylesheet" href="${styleUris.panelCss}" />`
        : `<style>
    :root {
      --wz-bg: #f3efe5; --wz-panel: #fffaf0; --wz-line: #d7c7a7;
      --wz-text: #24170b; --wz-muted: #6f5b44;
      --wz-accent: #9d4d14; --wz-accent-strong: #6f2e05;
      --wz-secondary: #47677a; --wz-secondary-strong: #294354;
      --wz-ghost: #5b6a3b; --wz-ghost-strong: #3a4a20;
      --wz-ok: #2b6f3a;
      --wz-hint-fill: rgba(157,77,20,0.12); --wz-hint-outline: rgba(157,77,20,0.75);
    }
    body[data-vscode-theme-kind="vscode-dark"]{--wz-accent:#d97a3e;--wz-accent-strong:#b5622a;--wz-secondary:#6999b3;--wz-secondary-strong:#4e7a94;--wz-ghost:#8da36d;--wz-ghost-strong:#6b8050;--wz-ok:#4ec98a;--wz-hint-fill:rgba(217,122,62,.15);--wz-hint-outline:rgba(217,122,62,.75)}
    body[data-vscode-theme-kind="vscode-high-contrast"]{--wz-accent:#ffa04d;--wz-accent-strong:#ff8a2e;--wz-secondary:#7ec8f0;--wz-secondary-strong:#5ab4e0;--wz-ghost:#a3d672;--wz-ghost-strong:#8cc055;--wz-ok:#5cffa0;--wz-hint-fill:rgba(255,160,77,.2);--wz-hint-outline:rgba(255,160,77,.9)}
    body[data-vscode-theme-kind="vscode-high-contrast-light"]{--wz-accent:#6e3200;--wz-accent-strong:#4a2000;--wz-secondary:#1a4a6a;--wz-secondary-strong:#0d3350;--wz-ghost:#2d4a10;--wz-ghost-strong:#1c3500;--wz-ok:#0a5520;--wz-hint-fill:rgba(110,50,0,.15);--wz-hint-outline:rgba(110,50,0,.9)}
    *,*::before,*::after{box-sizing:border-box}html,body{margin:0;padding:0;min-height:100%}h1,h2,h3,p{margin:0}
    :focus-visible{outline:2px solid var(--vscode-focusBorder,#007acc);outline-offset:1px}
    body{position:relative;padding:12px;background:var(--wz-bg);color:var(--wz-text);font-family:var(--vscode-font-family,'Segoe UI',sans-serif);font-size:var(--vscode-font-size,13px);line-height:1.45;-webkit-font-smoothing:antialiased}
    .shell{position:relative;display:grid;gap:12px;padding-bottom:20px}
    .panel{background:var(--wz-panel);border:1px solid var(--wz-line);border-radius:10px;padding:14px;box-shadow:0 2px 8px rgba(0,0,0,.06)}
    .panel-header,.panel-subheader,.team-card-header{display:flex;align-items:center;justify-content:space-between;gap:8px;flex-wrap:wrap}
    h1{font-size:18px;font-weight:700;letter-spacing:.02em}h2{font-size:15px;font-weight:600}
    .sub{color:var(--wz-muted);margin-top:4px;font-size:12px}
    .version-badge,.status-badge{display:inline-flex;align-items:center;gap:4px;border-radius:999px;border:1px solid var(--wz-line);background:var(--vscode-badge-background,#fff);color:var(--vscode-badge-foreground,var(--wz-muted));padding:4px 8px;font-size:11px;font-weight:600;white-space:nowrap}
    .stats{display:grid;grid-template-columns:repeat(auto-fit,minmax(100px,1fr));gap:8px}
    .stat{background:var(--vscode-editor-background,#fff);border:1px solid var(--wz-line);border-radius:8px;padding:10px;text-align:center}
    .stat strong{display:block;font-size:20px;margin-bottom:2px;color:var(--wz-accent)}
    .stat span{font-size:11px;color:var(--wz-muted)}
    .toolbar{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:8px}
    .action-button{min-height:36px;border:0;border-radius:6px;padding:8px 12px;font:inherit;font-size:12px;font-weight:600;color:white;background:var(--wz-accent);cursor:pointer;transition:filter .1s ease,transform .08s ease}
    .action-button:hover{filter:brightness(1.1)}.action-button:active{transform:scale(.97)}
    .action-button.secondary{background:var(--wz-secondary)}.action-button.ghost{background:var(--wz-ghost)}
    .hint{color:var(--wz-muted);margin-top:8px;font-size:11px;line-height:1.4}
    .message{border-left:3px solid var(--wz-ok);padding:10px 12px;background:var(--vscode-editor-background,#f2f8f2);color:var(--vscode-foreground,#1f4727);border-radius:6px;font-weight:600;font-size:12px}
    .message span{display:block;font-weight:400;margin-top:4px;font-size:11px;color:var(--wz-muted)}
    .form{display:grid;gap:8px;grid-template-columns:1fr;align-items:start;margin-top:10px}
    .form input,.form textarea{width:100%;border:1px solid var(--wz-line);border-radius:6px;background:var(--vscode-input-background,white);color:var(--vscode-input-foreground,var(--wz-text));padding:8px 10px;font:inherit;font-size:12px}
    .form input:focus,.form textarea:focus{border-color:var(--vscode-focusBorder,var(--wz-accent));outline:none}
    .form textarea{min-height:64px;resize:vertical}
    .teams{display:grid;gap:10px;margin-top:8px}
    .team-card{background:var(--vscode-editor-background,#fff);border:1px solid var(--wz-line);border-radius:8px;padding:12px;display:grid;gap:6px}
    .meta,.task,.empty{color:var(--wz-muted);font-size:12px}
    .team-actions{display:flex;flex-wrap:wrap;gap:6px;margin-top:4px}
    .team-actions .action-button{min-height:28px;padding:4px 10px;font-size:11px}
    .empty{border:1px dashed var(--wz-line);border-radius:8px;padding:16px;background:var(--vscode-editor-background,rgba(255,255,255,.65));text-align:center}
    .automation-overlay{position:fixed;inset:0;z-index:40;pointer-events:none}
    .overlay-hit{position:fixed;border-radius:6px;border:0;padding:0;margin:0;background:transparent;pointer-events:auto;cursor:pointer}
    .overlay-hit .overlay-label{display:none}
    body.hints-visible .overlay-hit{outline:2px dashed var(--wz-hint-outline);background:var(--wz-hint-fill);box-shadow:inset 0 0 0 1px rgba(255,255,255,.25)}
    body.hints-visible .overlay-hit .overlay-label{display:inline-flex;position:absolute;top:3px;left:3px;max-width:calc(100% - 6px);border-radius:999px;background:rgba(0,0,0,.78);color:white;padding:2px 7px;font-size:10px;font-weight:600;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
    body.hints-hidden .overlay-hit{outline:none}
    ::-webkit-scrollbar{width:10px;height:10px}::-webkit-scrollbar-thumb{background:var(--vscode-scrollbarSlider-background,rgba(121,121,121,.4));border-radius:5px}::-webkit-scrollbar-thumb:hover{background:var(--vscode-scrollbarSlider-hoverBackground,rgba(100,100,100,.7))}::-webkit-scrollbar-track{background:transparent}
    @media(max-width:260px){body{padding:8px}.shell{gap:8px}.panel{padding:10px;border-radius:6px}h1{font-size:15px}.sub{font-size:11px}.toolbar{grid-template-columns:1fr;gap:6px}.stats{grid-template-columns:repeat(2,1fr);gap:6px}.stat{padding:8px}.stat strong{font-size:16px}.version-badge,.status-badge{font-size:10px;padding:2px 6px}.panel-header{flex-direction:column;align-items:flex-start}.team-actions{flex-direction:column}.team-actions .action-button{width:100%}}
    @media(min-width:261px) and (max-width:400px){.toolbar{grid-template-columns:1fr 1fr}.stats{grid-template-columns:repeat(2,1fr)}}
    @media(min-width:561px){body{padding:16px 20px}.shell{gap:14px;max-width:720px}.panel{padding:18px;border-radius:12px}h1{font-size:20px}.toolbar{grid-template-columns:repeat(3,1fr)}.stats{grid-template-columns:repeat(4,1fr)}.form{grid-template-columns:1fr 1fr}.form textarea{grid-column:1/-1}.form .action-button{grid-column:1/-1}}
    @media(min-width:800px){.shell{max-width:860px;margin:0 auto}.toolbar{grid-template-columns:repeat(5,1fr)}.teams{grid-template-columns:repeat(2,1fr)}}
    @media(prefers-reduced-motion:reduce){.action-button{transition:none}}
  </style>`;

    return `<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0" />
  <title>Wizard Erasmus Automation</title>
  ${styleBlock}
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
