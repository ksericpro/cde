(() => {
  'use strict';

  const state = {
    config: null,
    health: null,
    activeView: 'launchpad',
    activeCategory: 'all',
    searchQuery: '',
    envMode: 'local', // 'local' | 'lan' | 'cloudflare'
    lanHost: '',
    wsOpenTabs: [], // [{ serviceId, url }]
    wsActiveId: null,
    pollTimer: null,
  };

  const els = {
    viewTabs: document.querySelectorAll('.view-tab'),
    viewPanels: {
      launchpad: document.getElementById('view-launchpad'),
      workspace: document.getElementById('view-workspace'),
      health: document.getElementById('view-health'),
    },
    envButtons: document.querySelectorAll('#env-switcher .seg-btn'),
    lanInput: document.getElementById('lan-host-input'),
    refreshBtn: document.getElementById('refresh-btn'),
    refreshIcon: document.getElementById('refresh-icon'),
    authLabel: document.getElementById('auth-label'),
    authActionBtn: document.getElementById('auth-action-btn'),
    ssoBanner: document.getElementById('sso-setup-banner'),
    ssoCopyRedirect: document.getElementById('sso-copy-redirect'),
    ssoOpenConsole: document.getElementById('sso-open-console'),
    kpiUp: document.getElementById('kpi-up'),
    kpiTotal: document.getElementById('kpi-total'),
    kpiDown: document.getElementById('kpi-down'),
    kpiDownSub: document.getElementById('kpi-down-sub'),
    kpiTunnels: document.getElementById('kpi-tunnels'),
    kpiTunnelsSub: document.getElementById('kpi-tunnels-sub'),
    kpiLatency: document.getElementById('kpi-latency'),
    kpiChecked: document.getElementById('kpi-checked'),
    categoryFilters: document.getElementById('category-filters'),
    searchInput: document.getElementById('service-search'),
    servicesContainer: document.getElementById('services-container'),
    tunnelsGrid: document.getElementById('tunnels-grid'),
    healthTableBody: document.getElementById('health-table-body'),
    tunnelTableBody: document.getElementById('tunnel-table-body'),
    healthMatrixMeta: document.getElementById('health-matrix-meta'),
    wsTabCount: document.getElementById('ws-tab-count'),
    wsSidebar: document.getElementById('ws-sidebar'),
    wsSidebarList: document.getElementById('ws-sidebar-list'),
    wsCollapseBtn: document.getElementById('ws-collapse-btn'),
    wsExpandBtn: document.getElementById('ws-expand-btn'),
    wsTabs: document.getElementById('ws-tabs'),
    wsStage: document.getElementById('ws-stage'),
    wsEmpty: document.getElementById('ws-empty'),
    wsNotice: document.getElementById('ws-notice'),
    wsNoticeText: document.getElementById('ws-notice-text'),
    wsReloadBtn: document.getElementById('ws-reload-btn'),
    wsExternalBtn: document.getElementById('ws-external-btn'),
    toast: document.getElementById('toast'),
  };

  let toastTimer = null;
  function showToast(msg) {
    els.toast.textContent = msg;
    els.toast.classList.remove('hidden');
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => els.toast.classList.add('hidden'), 2400);
  }

  function escapeHtml(str) {
    return String(str ?? '')
      .replace(/&/g, '&amp;')
      .replace(/</g, '&lt;')
      .replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;');
  }

  function detectDefaultEnv(defaultLanHost) {
    const saved = localStorage.getItem('cde_portal_env');
    if (saved && ['local', 'lan', 'cloudflare'].includes(saved)) {
      return saved;
    }
    const host = window.location.hostname;
    if (host === 'localhost' || host === '127.0.0.1' || host === '::1') {
      return 'local';
    }
    if (/^(10\.|192\.168\.|172\.(1[6-9]|2\d|3[01])\.)/.test(host)) {
      if (!localStorage.getItem('cde_portal_lan_host')) {
        state.lanHost = host;
      }
      return 'lan';
    }
    return defaultLanHost ? 'cloudflare' : 'local';
  }

  function resolveServiceUrl(svc) {
    if (!svc.urls) return null;
    if (state.envMode === 'local') return svc.urls.local;
    if (state.envMode === 'cloudflare') return svc.urls.cloudflare;
    if (state.envMode === 'lan') {
      const raw = svc.urls.lan;
      if (!raw) return null;
      const defaultLan = state.config.app.lanHost;
      if (state.lanHost && defaultLan && state.lanHost !== defaultLan) {
        return raw.replace(defaultLan, state.lanHost);
      }
      return raw;
    }
    return null;
  }

  function getStatusInfo(id, isTunnel = false) {
    if (!state.health) {
      return { status: 'unknown', label: 'Checking', latencyMs: null, detail: 'Probing...', target: '' };
    }
    const map = isTunnel ? state.health.tunnels : state.health.services;
    const rec = map && map[id];
    if (!rec) {
      return { status: 'unknown', label: 'Unknown', latencyMs: null, detail: 'No probe', target: '' };
    }
    const labels = { up: 'Online', degraded: 'Degraded', down: 'Offline', unknown: 'Unknown' };
    return {
      status: rec.status || 'unknown',
      label: labels[rec.status] || 'Unknown',
      latencyMs: rec.latencyMs,
      detail: rec.detail || '',
      target: rec.target || '',
    };
  }

  function statusBadgeHtml(info) {
    const latency = info.status === 'up' && info.latencyMs !== null ? ` · ${info.latencyMs}ms` : '';
    return `<span class="status-badge status-${info.status}" title="${escapeHtml(info.detail)}">
      <span class="dot dot-${info.status}"></span>${info.label}${latency}
    </span>`;
  }

  function setEnvMode(mode) {
    state.envMode = mode;
    localStorage.setItem('cde_portal_env', mode);
    els.envButtons.forEach((b) => b.classList.toggle('active', b.dataset.env === mode));
    els.lanInput.classList.toggle('hidden', mode !== 'lan');
    renderLaunchpad();
    renderWorkspaceSidebar();
    renderHealthMatrix();
  }

  function setActiveView(view) {
    state.activeView = view;
    els.viewTabs.forEach((tab) => {
      const active = tab.dataset.view === view;
      tab.classList.toggle('active', active);
      tab.setAttribute('aria-selected', String(active));
    });
    Object.entries(els.viewPanels).forEach(([key, panel]) => {
      panel.classList.toggle('active', key === view);
    });
  }

  function renderKpis() {
    if (!state.health) return;
    const s = state.health.summary;
    els.kpiUp.textContent = String(s.up);
    els.kpiTotal.textContent = `/ ${s.total} services`;

    const issueCount = s.degraded + s.down;
    els.kpiDown.textContent = String(issueCount);
    els.kpiDown.className = `kpi-value ${issueCount === 0 ? 'text-green' : s.down > 0 ? 'text-amber' : 'text-amber'}`;
    els.kpiDownSub.textContent = s.degraded > 0 ? `${s.degraded} degraded, ${s.down} offline` : `${s.down} offline`;

    els.kpiTunnels.textContent = `${s.tunnelsUp} / ${s.tunnelsTotal}`;
    els.kpiTunnelsSub.textContent = s.tunnelsUp === s.tunnelsTotal ? 'all public edges reachable' : 'check cloudflared';

    els.kpiLatency.textContent = s.avgLatencyMs ? `${s.avgLatencyMs} ms` : '—';
    const checkedTime = new Date(state.health.checkedAt).toLocaleTimeString();
    els.kpiChecked.textContent = `checked ${checkedTime}`;
    els.healthMatrixMeta.innerHTML = `Last probed at <code>${escapeHtml(checkedTime)}</code> (${state.health.durationMs}ms total) · Auto-refresh every ${Math.round(state.config.app.pollIntervalMs / 1000)}s.`;
  }

  function renderCategoryFilters() {
    if (!state.config) return;
    const pills = [
      { id: 'all', label: `All (${state.config.services.length})` },
      ...state.config.categories.map((cat) => {
        const count = state.config.services.filter((s) => s.category === cat.id).length;
        return { id: cat.id, label: `${cat.label} (${count})` };
      }),
    ];
    els.categoryFilters.innerHTML = pills
      .map(
        (p) =>
          `<button class="filter-pill ${state.activeCategory === p.id ? 'active' : ''}" data-cat="${escapeHtml(p.id)}">${escapeHtml(p.label)}</button>`
      )
      .join('');

    els.categoryFilters.querySelectorAll('.filter-pill').forEach((btn) => {
      btn.addEventListener('click', () => {
        state.activeCategory = btn.dataset.cat;
        renderCategoryFilters();
        renderLaunchpad();
      });
    });
  }

  function renderLaunchpad() {
    if (!state.config) return;
    const q = state.searchQuery.trim().toLowerCase();

    const filtered = state.config.services.filter((svc) => {
      if (state.activeCategory !== 'all' && svc.category !== state.activeCategory) return false;
      if (!q) return true;
      const hay = `${svc.name} ${svc.description} ${svc.container} ${(svc.ports || []).join(' ')} ${svc.protocol}`.toLowerCase();
      return hay.includes(q);
    });

    if (filtered.length === 0) {
      els.servicesContainer.innerHTML = `<div class="kpi-card" style="text-align:center;color:var(--text-dim);padding:32px;">No CDE services match "<strong>${escapeHtml(state.searchQuery)}</strong>".</div>`;
      return;
    }

    const groupsHtml = state.config.categories
      .map((cat) => {
        const items = filtered.filter((s) => s.category === cat.id);
        if (items.length === 0) return '';
        const upCount = items.filter((s) => getStatusInfo(s.id).status === 'up').length;
        const cardsHtml = items
          .map((svc) => {
            const info = getStatusInfo(svc.id);
            const url = resolveServiceUrl(svc);
            const isWebUrl = url && /^https?:\/\//i.test(url);
            const displayUrl = url || svc.endpointDisplay || (state.envMode === 'cloudflare' ? 'Internal / LAN only (not exposed via Cloudflare)' : 'Internal Docker service');

            const portChips = (svc.ports || []).map((p) => `<span class="chip">${escapeHtml(p)}</span>`).join('');
            const medallionBadge = svc.medallionTier
              ? `<span class="chip chip-medallion">${escapeHtml(svc.medallionTier)}</span>`
              : '';
            const lanOnlyBadge =
              state.envMode === 'cloudflare' && !url
                ? `<span class="chip chip-lan">LAN / Internal Only</span>`
                : '';

            const openBtn = isWebUrl
              ? `<a class="btn btn-sm btn-primary" href="${escapeHtml(url)}" target="_blank" rel="noopener noreferrer">Open ↗</a>`
              : `<button class="btn btn-sm btn-primary" disabled title="Not a browser HTTP endpoint in this mode">Open ↗</button>`;

            const embedBtn =
              svc.embeddable && isWebUrl
                ? `<button class="btn btn-sm btn-secondary" data-action="embed" data-id="${escapeHtml(svc.id)}">Workspace ◫</button>`
                : '';

            const copyTarget = url || svc.endpointDisplay || '';
            const copyBtn = copyTarget
              ? `<button class="btn btn-sm btn-ghost" data-action="copy" data-copy="${escapeHtml(copyTarget)}" title="Copy endpoint URL">Copy</button>`
              : '';

            return `
              <article class="service-card">
                <div class="card-top">
                  <div>
                    <h3 class="card-title">${escapeHtml(svc.name)}</h3>
                    <div class="card-container">${escapeHtml(svc.container)}</div>
                  </div>
                  ${statusBadgeHtml(info)}
                </div>
                <p class="card-desc">${escapeHtml(svc.description)}</p>
                <div class="card-meta">
                  ${medallionBadge}
                  <span class="chip">${escapeHtml(svc.protocol)}</span>
                  ${portChips}
                  ${lanOnlyBadge}
                </div>
                <div class="card-url" title="${escapeHtml(displayUrl)}">${escapeHtml(displayUrl)}</div>
                <div class="card-hint">${escapeHtml(svc.credentialsHint || '')}</div>
                <div class="card-actions">
                  ${openBtn}
                  ${embedBtn}
                  ${copyBtn}
                </div>
              </article>
            `;
          })
          .join('');

        return `
          <div class="category-group">
            <div class="category-heading">
              <h2>${escapeHtml(cat.label)}</h2>
              <span class="category-count">${upCount} / ${items.length} online</span>
            </div>
            <div class="cards-grid">${cardsHtml}</div>
          </div>
        `;
      })
      .join('');

    els.servicesContainer.innerHTML = groupsHtml;

    // Bind card buttons
    els.servicesContainer.querySelectorAll('[data-action="embed"]').forEach((btn) => {
      btn.addEventListener('click', () => openInWorkspace(btn.dataset.id));
    });
    els.servicesContainer.querySelectorAll('[data-action="copy"]').forEach((btn) => {
      btn.addEventListener('click', () => copyText(btn.dataset.copy));
    });

    renderTunnelsStrip();
  }

  function renderTunnelsStrip() {
    if (!state.config) return;
    els.tunnelsGrid.innerHTML = state.config.tunnels
      .map((t) => {
        const info = getStatusInfo(t.id, true);
        const isHttp = /^https?:\/\//i.test(t.url);
        return `
          <div class="tunnel-card">
            <div class="card-top">
              <div>
                <div class="card-title" style="font-size:14px;">${escapeHtml(t.name)}</div>
                <div class="card-container">→ ${escapeHtml(t.target)}</div>
              </div>
              ${statusBadgeHtml(info)}
            </div>
            <div class="card-url" title="${escapeHtml(t.url)}">${escapeHtml(t.url)}</div>
            <div class="card-actions">
              ${isHttp ? `<a class="btn btn-sm btn-primary" href="${escapeHtml(t.url)}" target="_blank" rel="noopener noreferrer">Open ↗</a>` : ''}
              <button class="btn btn-sm btn-ghost" data-action="copy" data-copy="${escapeHtml(t.url)}">Copy URL</button>
              <span class="card-hint" style="margin-left:auto;">${escapeHtml(info.detail)}</span>
            </div>
          </div>
        `;
      })
      .join('');

    els.tunnelsGrid.querySelectorAll('[data-action="copy"]').forEach((btn) => {
      btn.addEventListener('click', () => copyText(btn.dataset.copy));
    });
  }

  function renderHealthMatrix() {
    if (!state.config) return;
    const catById = Object.fromEntries(state.config.categories.map((c) => [c.id, c.label]));

    els.healthTableBody.innerHTML = state.config.services
      .map((svc) => {
        const info = getStatusInfo(svc.id);
        const url = resolveServiceUrl(svc);
        const isWeb = url && /^https?:\/\//i.test(url);
        return `
          <tr>
            <td>${statusBadgeHtml(info)}</td>
            <td><strong>${escapeHtml(svc.name)}</strong></td>
            <td>${escapeHtml(catById[svc.category] || svc.category)}</td>
            <td class="mono">${escapeHtml(svc.container)}</td>
            <td class="mono">${escapeHtml(info.target || '—')}</td>
            <td class="mono">${info.latencyMs !== null ? `${info.latencyMs} ms` : '—'}</td>
            <td class="mono">${escapeHtml(info.detail)}</td>
            <td>
              ${isWeb ? `<a class="btn btn-sm btn-ghost" href="${escapeHtml(url)}" target="_blank" rel="noopener noreferrer">Open ↗</a>` : '<span class="card-hint">Internal</span>'}
            </td>
          </tr>
        `;
      })
      .join('');

    els.tunnelTableBody.innerHTML = state.config.tunnels
      .map((t) => {
        const info = getStatusInfo(t.id, true);
        return `
          <tr>
            <td>${statusBadgeHtml(info)}</td>
            <td><strong>${escapeHtml(t.name)}</strong></td>
            <td class="mono">${escapeHtml(t.url)}</td>
            <td class="mono">${escapeHtml(t.target)}</td>
            <td class="mono">${info.latencyMs !== null ? `${info.latencyMs} ms` : '—'}</td>
            <td class="mono">${escapeHtml(info.detail)}</td>
          </tr>
        `;
      })
      .join('');
  }

  // ==================== WORKSPACE (EMBEDDED IFRAMES) ====================
  function renderWorkspaceSidebar() {
    if (!state.config) return;
    const embeddables = state.config.services.filter((s) => s.embeddable);
    els.wsSidebarList.innerHTML = embeddables
      .map((svc) => {
        const info = getStatusInfo(svc.id);
        const url = resolveServiceUrl(svc);
        const active = state.wsActiveId === svc.id;
        return `
          <button class="ws-nav-item ${active ? 'active' : ''}" data-id="${escapeHtml(svc.id)}" ${!url ? 'disabled title="Not available in Cloudflare mode — switch to Local or LAN"' : ''}>
            <span class="ws-nav-left">
              <span class="dot dot-${info.status}"></span>
              <span class="ws-nav-name">${escapeHtml(svc.name)}</span>
            </span>
          </button>
        `;
      })
      .join('');

    els.wsSidebarList.querySelectorAll('.ws-nav-item').forEach((btn) => {
      btn.addEventListener('click', () => openInWorkspace(btn.dataset.id));
    });
  }

  function openInWorkspace(serviceId) {
    const svc = state.config.services.find((s) => s.id === serviceId);
    if (!svc) return;
    const url = resolveServiceUrl(svc);
    if (!url || !/^https?:\/\//i.test(url)) {
      showToast(`${svc.name} is only available in Local or LAN mode`);
      return;
    }

    setActiveView('workspace');

    let tab = state.wsOpenTabs.find((t) => t.serviceId === serviceId);
    if (!tab) {
      tab = { serviceId, url };
      state.wsOpenTabs.push(tab);
      const iframe = document.createElement('iframe');
      iframe.className = 'ws-frame';
      iframe.dataset.serviceId = serviceId;
      iframe.src = url;
      iframe.title = svc.name;
      els.wsStage.appendChild(iframe);
    } else if (tab.url !== url) {
      tab.url = url;
      const frame = els.wsStage.querySelector(`iframe[data-service-id="${serviceId}"]`);
      if (frame) frame.src = url;
    }

    activateWorkspaceTab(serviceId);
  }

  function activateWorkspaceTab(serviceId) {
    state.wsActiveId = serviceId;
    els.wsEmpty.classList.toggle('hidden', state.wsOpenTabs.length > 0);
    els.wsTabCount.textContent = String(state.wsOpenTabs.length);

    els.wsStage.querySelectorAll('iframe.ws-frame').forEach((f) => {
      f.classList.toggle('hidden', f.dataset.serviceId !== serviceId);
    });

    const activeTab = state.wsOpenTabs.find((t) => t.serviceId === serviceId);
    const activeSvc = activeTab ? state.config.services.find((s) => s.id === serviceId) : null;

    els.wsReloadBtn.disabled = !activeTab;
    if (activeTab) {
      els.wsExternalBtn.href = activeTab.url;
      els.wsExternalBtn.classList.remove('disabled');
    } else {
      els.wsExternalBtn.href = '#';
      els.wsExternalBtn.classList.add('disabled');
    }

    if (activeSvc && activeSvc.embedNote) {
      els.wsNoticeText.textContent = `Note (${activeSvc.name}): ${activeSvc.embedNote}`;
      els.wsNotice.classList.remove('hidden');
    } else {
      els.wsNotice.classList.add('hidden');
    }

    renderWorkspaceTabs();
    renderWorkspaceSidebar();
  }

  function closeWorkspaceTab(serviceId) {
    state.wsOpenTabs = state.wsOpenTabs.filter((t) => t.serviceId !== serviceId);
    const frame = els.wsStage.querySelector(`iframe[data-service-id="${serviceId}"]`);
    if (frame) frame.remove();

    if (state.wsActiveId === serviceId) {
      const next = state.wsOpenTabs[state.wsOpenTabs.length - 1];
      activateWorkspaceTab(next ? next.serviceId : null);
    } else {
      els.wsTabCount.textContent = String(state.wsOpenTabs.length);
      renderWorkspaceTabs();
    }
  }

  function renderWorkspaceTabs() {
    els.wsTabs.innerHTML = state.wsOpenTabs
      .map((t) => {
        const svc = state.config.services.find((s) => s.id === t.serviceId);
        const info = getStatusInfo(t.serviceId);
        return `
          <div class="ws-tab ${state.wsActiveId === t.serviceId ? 'active' : ''}" data-id="${escapeHtml(t.serviceId)}">
            <span class="dot dot-${info.status}"></span>
            <span>${escapeHtml(svc ? svc.name : t.serviceId)}</span>
            <button class="ws-tab-close" data-close="${escapeHtml(t.serviceId)}" title="Close tab">×</button>
          </div>
        `;
      })
      .join('');

    els.wsTabs.querySelectorAll('.ws-tab').forEach((el) => {
      el.addEventListener('click', (e) => {
        if (e.target.dataset.close) {
          closeWorkspaceTab(e.target.dataset.close);
          return;
        }
        activateWorkspaceTab(el.dataset.id);
      });
    });
  }

  async function copyText(text) {
    try {
      await navigator.clipboard.writeText(text);
      showToast(`Copied: ${text}`);
    } catch {
      const ta = document.createElement('textarea');
      ta.value = text;
      document.body.appendChild(ta);
      ta.select();
      document.execCommand('copy');
      ta.remove();
      showToast(`Copied: ${text}`);
    }
  }

  async function fetchHealth(force = false) {
    els.refreshIcon.classList.add('spinning');
    try {
      const res = await fetch(force ? '/api/health?refresh=1' : '/api/health', { cache: 'no-store' });
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      state.health = await res.json();
      renderKpis();
      renderLaunchpad();
      renderHealthMatrix();
      renderWorkspaceSidebar();
      renderWorkspaceTabs();
    } catch (err) {
      showToast(`Health probe failed: ${err.message}`);
    } finally {
      els.refreshIcon.classList.remove('spinning');
    }
  }

  async function init() {
    const res = await fetch('/api/config', { cache: 'no-store' });
    state.config = await res.json();

    state.lanHost = localStorage.getItem('cde_portal_lan_host') || state.config.app.lanHost || '192.168.50.197';
    els.lanInput.value = state.lanHost;

    const auth = state.config.app.auth;
    const userRole = (auth.user && auth.user.roles && auth.user.roles[0]) || 'ADMIN';
    if (auth.mode === 'sso_active') {
      const displayName = (auth.user && auth.user.name) || 'User';
      els.authLabel.textContent = `${displayName} · ${userRole}`;
      els.authActionBtn.textContent = 'Sign Out';
      els.authActionBtn.href = '/auth/logout';
      els.authActionBtn.classList.remove('hidden');
    } else if (auth.mode === 'setup_required') {
      els.authLabel.textContent = `${userRole} · Logto Setup`;
      els.authActionBtn.textContent = 'Login Page';
      els.authActionBtn.href = '/login';
      els.authActionBtn.classList.remove('hidden');
      els.ssoBanner.classList.remove('hidden');
      if (auth.adminEndpoint) els.ssoOpenConsole.href = auth.adminEndpoint;
      els.ssoCopyRedirect.addEventListener('click', () => copyText(auth.redirectUri));
    } else {
      els.authLabel.textContent = `${userRole} · Local`;
    }

    const initialEnv = detectDefaultEnv(state.config.app.lanHost);
    els.lanInput.value = state.lanHost;
    renderCategoryFilters();
    setEnvMode(initialEnv);

    // Event wiring
    els.viewTabs.forEach((tab) => {
      tab.addEventListener('click', () => setActiveView(tab.dataset.view));
    });

    els.envButtons.forEach((btn) => {
      btn.addEventListener('click', () => setEnvMode(btn.dataset.env));
    });

    els.lanInput.addEventListener('change', () => {
      const val = els.lanInput.value.trim();
      if (val) {
        state.lanHost = val;
        localStorage.setItem('cde_portal_lan_host', val);
        renderLaunchpad();
        renderHealthMatrix();
        showToast(`LAN host updated to ${val}`);
      }
    });

    els.searchInput.addEventListener('input', () => {
      state.searchQuery = els.searchInput.value;
      renderLaunchpad();
    });

    document.addEventListener('keydown', (e) => {
      if (e.key === '/' && document.activeElement.tagName !== 'INPUT') {
        e.preventDefault();
        setActiveView('launchpad');
        els.searchInput.focus();
      }
    });

    els.refreshBtn.addEventListener('click', () => fetchHealth(true));

    els.wsCollapseBtn.addEventListener('click', () => {
      els.wsSidebar.classList.add('collapsed');
      els.wsExpandBtn.classList.remove('hidden');
    });
    els.wsExpandBtn.addEventListener('click', () => {
      els.wsSidebar.classList.remove('collapsed');
      els.wsExpandBtn.classList.add('hidden');
    });

    els.wsReloadBtn.addEventListener('click', () => {
      if (!state.wsActiveId) return;
      const frame = els.wsStage.querySelector(`iframe[data-service-id="${state.wsActiveId}"]`);
      if (frame) frame.src = frame.src;
    });

    await fetchHealth(false);
    const interval = Math.max(5000, state.config.app.pollIntervalMs || 15000);
    state.pollTimer = setInterval(() => fetchHealth(false), interval);
  }

  init().catch((err) => {
    console.error('Portal init error:', err);
    showToast(`Portal failed to load: ${err.message}`);
  });
})();
