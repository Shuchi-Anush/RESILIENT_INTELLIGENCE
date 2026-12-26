// ri/static/app.js — Vanilla JavaScript Interactive Dashboard

let allBeliefs = [];
let currentFilter = 'ALL';
let currentSearch = '';
let selectedBeliefId = null;

// Safe response parser that displays actual error text rather than failing JSON parse
async function parseJsonResponse(res) {
  if (!res.ok) {
    let message = `HTTP ${res.status}: ${res.statusText || 'Error'}`;
    try {
      const err = await res.json();
      message = err.detail || message;
    } catch (_) {
      try {
        const text = await res.text();
        if (text) message = text;
      } catch (_) {}
    }
    throw new Error(message);
  }
  return await res.json();
}

// Initialize on DOM ready
document.addEventListener('DOMContentLoaded', () => {
  initTabs();
  initFilters();
  initSearch();
  initActions();
  refreshAllData();
});

// Tab Navigation
function initTabs() {
  const tabs = document.querySelectorAll('.nav-tab');
  tabs.forEach(tab => {
    tab.addEventListener('click', () => {
      tabs.forEach(t => t.classList.remove('active'));
      document.querySelectorAll('.tab-pane').forEach(p => p.classList.remove('active'));

      tab.classList.add('active');
      const paneId = tab.getAttribute('data-tab');
      const pane = document.getElementById(paneId);
      if (pane) pane.classList.add('active');

      if (paneId === 'tab-graph') {
        renderDependencyGraph();
      }
    });
  });
}

// Data Fetching & Refresh
async function refreshAllData() {
  await fetchStatus();
  await fetchBeliefs();
}

async function fetchStatus() {
  try {
    const res = await fetch('/api/status');
    const data = await parseJsonResponse(res);

    const statusPill = document.getElementById('system-status-pill');
    const statusText = document.getElementById('system-status-text');
    const statusDot = statusPill.querySelector('.status-dot');

    statusText.textContent = data.status;
    statusDot.className = 'status-dot ' + data.status.toLowerCase();

    document.getElementById('last-system-time').textContent = data.last_system_time
      ? data.last_system_time.split('.')[0].replace('T', ' ')
      : 'Uninitialized';

    document.getElementById('header-belief-count').textContent = data.total_beliefs;
    document.getElementById('footer-db-path').textContent = data.db_path;

    if (data.stats && data.total_beliefs > 0) {
      const avoidedRatio = data.stats.total > 0 ? `${((data.stats.current / data.stats.total) * 100).toFixed(1)}%` : '—';
      document.getElementById('header-avoided-ratio').textContent = avoidedRatio;
    }
  } catch (err) {
    console.error('Failed to fetch status:', err);
  }
}

async function fetchBeliefs() {
  try {
    const res = await fetch('/api/beliefs');
    allBeliefs = await parseJsonResponse(res);

    // Update filter counts
    const currentCount = allBeliefs.filter(b => b.status === 'CURRENT').length;
    const invCount = allBeliefs.filter(b => b.status === 'INVALIDATED').length;
    document.getElementById('count-all').textContent = allBeliefs.length;
    document.getElementById('count-current').textContent = currentCount;
    document.getElementById('count-invalidated').textContent = invCount;
    document.getElementById('header-belief-count').textContent = allBeliefs.length;

    renderBeliefs();
    renderInspectorList();
  } catch (err) {
    console.error('Failed to fetch beliefs:', err);
    document.getElementById('beliefs-container').innerHTML =
      `<div class="empty-state"><p>Error connecting to RI ledger. Please ensure application is running.</p></div>`;
  }
}

// Filter Controls
function initFilters() {
  const buttons = document.querySelectorAll('.filter-btn');
  buttons.forEach(btn => {
    btn.addEventListener('click', () => {
      buttons.forEach(b => b.classList.remove('active'));
      btn.classList.add('active');
      currentFilter = btn.getAttribute('data-filter');
      renderBeliefs();
    });
  });
}

function initSearch() {
  const input = document.getElementById('belief-search-input');
  input.addEventListener('input', (e) => {
    currentSearch = e.target.value.toLowerCase().trim();
    renderBeliefs();
  });
}

// Render Belief Cards
function renderBeliefs() {
  const container = document.getElementById('beliefs-container');
  let filtered = allBeliefs;

  if (currentFilter !== 'ALL') {
    filtered = filtered.filter(b => b.status === currentFilter);
  }

  if (currentSearch) {
    filtered = filtered.filter(b =>
      b.belief_id.toLowerCase().includes(currentSearch) ||
      b.description.toLowerCase().includes(currentSearch)
    );
  }

  if (filtered.length === 0) {
    container.innerHTML = `<div class="empty-state"><div class="empty-icon">📭</div><p>No beliefs match the selected criteria.</p></div>`;
    return;
  }

  container.innerHTML = filtered.map(b => {
    const isCurrent = b.status === 'CURRENT';
    const statusClass = isCurrent ? 'current' : 'invalidated';
    const confPercent = Math.round(b.confidence * 100);

    return `
      <div class="belief-card">
        <div>
          <div class="belief-card-header">
            <span class="belief-id" title="${b.belief_id}">${b.belief_id}</span>
            <span class="status-badge ${statusClass}">${b.status}</span>
          </div>
          <p class="belief-desc">${escapeHtml(b.description)}</p>
        </div>
        <div>
          <div class="belief-meta">
            <div class="meta-row">
              <span>Confidence:</span>
              <span><strong>${confPercent}%</strong></span>
            </div>
            <div class="confidence-bar">
              <div class="confidence-fill" style="width: ${confPercent}%"></div>
            </div>
            <div class="meta-row" style="margin-top: 0.5rem;">
              <span>Valid From:</span>
              <span class="mono">${b.valid_from.split('T')[0]}</span>
            </div>
            <div class="meta-row">
              <span>Evidence:</span>
              <span>${b.evidence_ids.length} linked</span>
            </div>
          </div>
          <div class="card-actions">
            <button class="btn-inspect" onclick="inspectBelief('${b.belief_id}')">Trace Derivation →</button>
          </div>
        </div>
      </div>
    `;
  }).join('');
}

// Inspector Tab Logic
function renderInspectorList() {
  const container = document.getElementById('inspector-list');
  if (allBeliefs.length === 0) {
    container.innerHTML = `<p style="font-size:0.8rem; color:var(--text-muted);">No beliefs loaded.</p>`;
    return;
  }

  container.innerHTML = allBeliefs.map(b => {
    const isSelected = b.belief_id === selectedBeliefId;
    return `
      <div class="inspector-item ${isSelected ? 'selected' : ''}" onclick="selectBeliefForInspection('${b.belief_id}')">
        <div class="inspector-item-id" title="${b.belief_id}">${b.belief_id}</div>
        <div class="inspector-item-meta">
          <span class="status-badge ${b.status.toLowerCase()}" style="font-size:0.6rem; padding: 0.1rem 0.3rem;">${b.status}</span>
          <span>${Math.round(b.confidence * 100)}%</span>
        </div>
      </div>
    `;
  }).join('');
}

async function selectBeliefForInspection(beliefId) {
  selectedBeliefId = beliefId;
  renderInspectorList();

  const main = document.getElementById('inspector-details');
  main.innerHTML = `<div class="loading-placeholder">Fetching complete derivation chain...</div>`;

  try {
    const res = await fetch(`/api/beliefs/${encodeURIComponent(beliefId)}`);
    const data = await parseJsonResponse(res);
    const b = data.belief;

    let assertionsHtml = `<p style="font-size:0.8rem; color:var(--text-muted);">No direct assertions (derived belief).</p>`;
    if (data.supporting_assertions && data.supporting_assertions.length > 0) {
      assertionsHtml = data.supporting_assertions.map(a => `
        <div class="evidence-tag">
          <strong>${a.kind}</strong>: ${escapeHtml(a.label || a.predicate)} (${a.source_file})
        </div>
      `).join('');
    }

    let parentsHtml = `<p style="font-size:0.8rem; color:var(--text-muted);">None (base belief).</p>`;
    if (data.parent_beliefs && data.parent_beliefs.length > 0) {
      parentsHtml = data.parent_beliefs.map(pb => `
        <div class="evidence-tag" style="cursor:pointer;" onclick="selectBeliefForInspection('${pb.belief_id}')">
          ${pb.belief_id} (${pb.status})
        </div>
      `).join('');
    }

    let downstreamHtml = `<p style="font-size:0.8rem; color:var(--text-muted);">None (leaf belief).</p>`;
    if (data.downstream_beliefs && data.downstream_beliefs.length > 0) {
      downstreamHtml = data.downstream_beliefs.map(db => `
        <div class="evidence-tag" style="cursor:pointer;" onclick="selectBeliefForInspection('${db.belief_id}')">
          ${db.belief_id} (${db.status})
        </div>
      `).join('');
    }

    let historyRowsHtml = data.history.map((h, idx) => `
      <tr>
        <td>#${idx + 1}</td>
        <td><span class="status-badge ${h.status.toLowerCase()}">${h.status}</span></td>
        <td class="mono">${h.valid_from ? h.valid_from.split('.')[0] : '—'} .. ${h.valid_to ? h.valid_to.split('.')[0] : 'OPEN'}</td>
        <td class="mono">${h.system_from ? h.system_from.split('.')[0] : '—'} .. ${h.system_to ? h.system_to.split('.')[0] : 'CURRENT'}</td>
        <td>${escapeHtml(h.description)}</td>
      </tr>
    `).join('');

    main.innerHTML = `
      <div class="detail-section">
        <div style="display:flex; justify-content:space-between; align-items:flex-start;">
          <h2 style="font-size:1.15rem; color:var(--accent-cyan); font-family:var(--font-mono); margin-bottom:0.5rem;">${b.belief_id}</h2>
          <span class="status-badge ${b.status.toLowerCase()}">${b.status}</span>
        </div>
        <p style="font-size:0.95rem; margin-bottom:1rem;">${escapeHtml(b.description)}</p>
        <div class="explanation-callout">
          <strong>Human-Centered Provenance Explanation:</strong><br>
          ${escapeHtml(data.explanation)}
        </div>
      </div>

      <div class="detail-section">
        <h4>Supporting AST Evidence Assertions</h4>
        ${assertionsHtml}
      </div>

      <div class="detail-section">
        <h4>Upstream Parent Beliefs (Derivation Fan-in)</h4>
        ${parentsHtml}
      </div>

      <div class="detail-section">
        <h4>Downstream Dependent Beliefs (Impact Fan-out)</h4>
        ${downstreamHtml}
      </div>

      <div class="detail-section">
        <h4>Bitemporal Ledger Version History (${data.history.length} versions recorded)</h4>
        <div style="overflow-x:auto;">
          <table class="history-table">
            <thead>
              <tr>
                <th>Ver</th>
                <th>Status</th>
                <th>Valid Interval [from .. to]</th>
                <th>System Interval [from .. to]</th>
                <th>Description</th>
              </tr>
            </thead>
            <tbody>
              ${historyRowsHtml}
            </tbody>
          </table>
        </div>
      </div>
    `;
  } catch (err) {
    main.innerHTML = `<div class="empty-state"><p>Error loading belief details: ${err.message}</p></div>`;
  }
}

function inspectBelief(beliefId) {
  // Switch to inspector tab and select
  const inspectorTab = document.querySelector('[data-tab="tab-traceability"]');
  if (inspectorTab) inspectorTab.click();
  selectBeliefForInspection(beliefId);
}

// Dependency Graph Visualizer (Lightweight Pure SVG)
async function renderDependencyGraph() {
  const viewport = document.getElementById('graph-viewport');
  const svg = document.getElementById('dependency-svg');
  svg.innerHTML = `<text x="50%" y="50%" text-anchor="middle" fill="#64748b">Loading dependency topology...</text>`;

  try {
    const res = await fetch('/api/dependencies');
    const data = await res.json();
    if (data.nodes.length === 0) {
      svg.innerHTML = `<text x="50%" y="50%" text-anchor="middle" fill="#64748b">No active nodes in graph.</text>`;
      return;
    }

    svg.innerHTML = '';
    const width = viewport.clientWidth || 900;
    const height = 580;

    // Separate nodes into evidence and beliefs
    const evidenceNodes = data.nodes.filter(n => n.type === 'evidence');
    const beliefNodes = data.nodes.filter(n => n.type === 'belief');

    // Layout coordinates: Evidence on left column, beliefs on right columns
    const nodeCoords = new Map();
    const evYStep = height / (evidenceNodes.length + 1);
    evidenceNodes.forEach((n, idx) => {
      nodeCoords.set(n.id, { x: 120, y: (idx + 1) * evYStep, ...n });
    });

    const bYStep = height / (beliefNodes.length + 1);
    beliefNodes.forEach((n, idx) => {
      nodeCoords.set(n.id, { x: width - 240, y: (idx + 1) * bYStep, ...n });
    });

    // Draw edges
    data.edges.forEach(e => {
      const src = nodeCoords.get(e.source);
      const tgt = nodeCoords.get(e.target);
      if (src && tgt) {
        const path = document.createElementNS('http://www.w3.org/2000/svg', 'path');
        const dx = (tgt.x - src.x) * 0.5;
        const d = `M ${src.x} ${src.y} C ${src.x + dx} ${src.y}, ${tgt.x - dx} ${tgt.y}, ${tgt.x} ${tgt.y}`;
        path.setAttribute('d', d);
        path.setAttribute('fill', 'none');
        path.setAttribute('stroke', e.type === 'supports' ? 'rgba(56, 189, 248, 0.25)' : 'rgba(168, 85, 247, 0.4)');
        path.setAttribute('stroke-width', '1.5');
        svg.appendChild(path);
      }
    });

    // Draw nodes
    nodeCoords.forEach((node) => {
      const g = document.createElementNS('http://www.w3.org/2000/svg', 'g');
      g.style.cursor = 'pointer';
      g.onclick = () => {
        if (node.type === 'belief') {
          inspectBelief(node.full_id);
        }
      };

      const circle = document.createElementNS('http://www.w3.org/2000/svg', 'circle');
      circle.setAttribute('cx', node.x);
      circle.setAttribute('cy', node.y);
      circle.setAttribute('r', node.type === 'belief' ? '7' : '5');

      if (node.type === 'belief') {
        circle.setAttribute('fill', node.status === 'CURRENT' ? '#10b981' : '#f43f5e');
      } else {
        circle.setAttribute('fill', '#38bdf8');
      }
      g.appendChild(circle);

      const text = document.createElementNS('http://www.w3.org/2000/svg', 'text');
      text.setAttribute('x', node.type === 'evidence' ? node.x - 12 : node.x + 12);
      text.setAttribute('y', node.y + 4);
      text.setAttribute('text-anchor', node.type === 'evidence' ? 'end' : 'start');
      text.setAttribute('fill', '#cbd5e1');
      text.setAttribute('font-size', '10px');
      text.setAttribute('font-family', 'monospace');
      text.textContent = node.label.length > 28 ? node.label.slice(0, 26) + '…' : node.label;
      g.appendChild(text);

      svg.appendChild(g);
    });

  } catch (err) {
    console.error('Failed to render dependency graph:', err);
  }
}

// Interactive Studio Actions
function initActions() {
  document.getElementById('btn-refresh-data').addEventListener('click', refreshAllData);

  // Bootstrap baseline
  document.getElementById('btn-action-bootstrap').addEventListener('click', async () => {
    try {
      const res = await fetch('/api/bootstrap', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({}),
      });
      const data = await parseJsonResponse(res);
      alert(`Bootstrap complete: ${data.assertion_count} assertions loaded.`);
      refreshAllData();
    } catch (err) {
      alert(`Bootstrap error: ${err.message}`);
    }
  });

  // Run Scenario: Rename reserve in sample.py
  document.getElementById('btn-scenario-rename').addEventListener('click', async () => {
    const resultsContainer = document.getElementById('studio-results');
    resultsContainer.innerHTML = `<div class="loading-placeholder">Executing live mutation & revalidation...</div>`;

    try {
      const res = await fetch('/api/reconcile', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ scenario: 'rename_reserve' }),
      });
      const data = await parseJsonResponse(res);
      renderReconciliationReport(data);
      refreshAllData();
    } catch (err) {
      resultsContainer.innerHTML = `<div class="empty-state"><p style="color:var(--accent-rose);">Error: ${escapeHtml(err.message)}</p></div>`;
    }
  });

  // Custom File Reconcile
  document.getElementById('btn-reconcile-file').addEventListener('click', async () => {
    const file = document.getElementById('custom-file-input').value.trim();
    if (!file) return alert('Enter a source file name (e.g. sample.py)');

    const resultsContainer = document.getElementById('studio-results');
    resultsContainer.innerHTML = `<div class="loading-placeholder">Reconciling ${file}...</div>`;

    try {
      const res = await fetch('/api/reconcile', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ changed_file: file }),
      });
      const data = await parseJsonResponse(res);
      renderReconciliationReport(data);
      refreshAllData();
    } catch (err) {
      resultsContainer.innerHTML = `<div class="empty-state"><p style="color:var(--accent-rose);">Error: ${escapeHtml(err.message)}</p></div>`;
    }
  });

  // Time Machine Queries
  document.getElementById('btn-query-system-time').addEventListener('click', async () => {
    const timeVal = document.getElementById('system-time-input').value;
    if (!timeVal) return alert('Select a system timestamp');
    const isoTime = new Date(timeVal).toISOString();

    const results = document.getElementById('timemachine-results');
    results.innerHTML = `<div class="loading-placeholder">Querying knowledge state as of ${isoTime}...</div>`;

    try {
      const res = await fetch(`/api/history/system?as_of=${encodeURIComponent(isoTime)}`);
      const beliefs = await parseJsonResponse(res);
      renderTimeMachineResults(beliefs, `System Knowledge State as of ${isoTime}`);
    } catch (err) {
      results.innerHTML = `<p style="color:var(--accent-rose);">Query failed: ${escapeHtml(err.message)}</p>`;
    }
  });

  document.getElementById('btn-query-valid-time').addEventListener('click', async () => {
    const timeVal = document.getElementById('valid-time-input').value;
    if (!timeVal) return alert('Select a valid timestamp');
    const isoTime = new Date(timeVal).toISOString();

    const results = document.getElementById('timemachine-results');
    results.innerHTML = `<div class="loading-placeholder">Querying domain validity at ${isoTime}...</div>`;

    try {
      const res = await fetch(`/api/history/valid?as_of=${encodeURIComponent(isoTime)}`);
      const beliefs = await parseJsonResponse(res);
      renderTimeMachineResults(beliefs, `Domain Validity at ${isoTime}`);
    } catch (err) {
      results.innerHTML = `<p style="color:var(--accent-rose);">Query failed: ${escapeHtml(err.message)}</p>`;
    }
  });
}

function renderReconciliationReport(report) {
  const container = document.getElementById('studio-results');
  const avoidedPct = (report.avoided_ratio * 100).toFixed(1);

  const explanationsHtml = report.explanations.map(e => `
    <div style="padding:0.5rem 0.75rem; background:var(--bg-card); border-radius:4px; margin-bottom:0.4rem; border-left:3px solid ${e.disposition === 'INVALIDATED' ? 'var(--accent-rose)' : 'var(--accent-cyan)'}; font-size:0.8rem;">
      <strong>[${e.disposition}]</strong> ${e.belief_id}<br>
      <span style="color:var(--text-secondary);">${escapeHtml(e.reason)}</span>
    </div>
  `).join('');

  container.innerHTML = `
    <div class="report-header">
      <h3 style="font-size:1.1rem; color:var(--accent-cyan);">Targeted Revalidation Results</h3>
      <p style="font-size:0.85rem; color:var(--text-secondary);">Scope: <code>${report.changed_file}</code></p>
    </div>

    <div class="report-metrics-grid">
      <div class="stat-box avoided">
        <div class="stat-lbl">Avoided (Untouched)</div>
        <div class="stat-val">${report.avoided_count}</div>
      </div>
      <div class="stat-box invalidated">
        <div class="stat-lbl">Invalidated</div>
        <div class="stat-val">${report.invalidated_count}</div>
      </div>
      <div class="stat-box added">
        <div class="stat-lbl">Added</div>
        <div class="stat-val">${report.added_count}</div>
      </div>
      <div class="stat-box revalidated">
        <div class="stat-lbl">Workload Avoided</div>
        <div class="stat-val">${avoidedPct}%</div>
      </div>
    </div>

    <div class="explanation-callout" style="margin: 1.25rem 0;">
      <strong>Human-Centered Synthesis:</strong><br>
      ${escapeHtml(report.human_narrative)}
    </div>

    <h4 style="font-size:0.85rem; text-transform:uppercase; color:var(--text-muted); margin-bottom:0.6rem;">Affected Belief Item Detail</h4>
    ${explanationsHtml}
  `;
}

function renderTimeMachineResults(beliefs, title) {
  const container = document.getElementById('timemachine-results');
  if (beliefs.length === 0) {
    container.innerHTML = `<div class="empty-state"><p>No beliefs were recorded or valid at the specified point in time.</p></div>`;
    return;
  }

  const rows = beliefs.map(b => `
    <tr>
      <td class="mono">${b.belief_id}</td>
      <td><span class="status-badge ${b.status.toLowerCase()}">${b.status}</span></td>
      <td>${Math.round(b.confidence * 100)}%</td>
      <td class="mono">${b.valid_from.split('T')[0]}</td>
      <td>${escapeHtml(b.description)}</td>
    </tr>
  `).join('');

  container.innerHTML = `
    <h4 style="font-size:0.95rem; margin-bottom:1rem; color:var(--accent-cyan);">${title} (${beliefs.length} records)</h4>
    <div style="overflow-x:auto;">
      <table class="history-table">
        <thead>
          <tr>
            <th>Belief ID</th>
            <th>Status</th>
            <th>Confidence</th>
            <th>Valid From</th>
            <th>Description</th>
          </tr>
        </thead>
        <tbody>
          ${rows}
        </tbody>
      </table>
    </div>
  `;
}

function escapeHtml(str) {
  if (!str) return '';
  return str.replace(/[&<>"']/g, (m) => ({
    '&': '&amp;',
    '<': '&lt;',
    '>': '&gt;',
    '"': '&quot;',
    "'": '&#039;'
  })[m]);
}
