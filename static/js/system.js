// ==========================================
// SYSTEM MODULES: TIMELINE, SETTINGS, USER GUIDE, SCHEDULER
// (system.js)
// ==========================================

// --- 1. PROJECT TIMELINE ---
let _projectTimelineCache = null;
let _fullTimelineData = [];
let _fullTimelineFilter = 'all';

async function fetchProjectTimeline() {
    if (_projectTimelineCache) return _projectTimelineCache;
    try {
        const resp = await fetch('/static/timeline-data.json?' + Date.now());
        if (!resp.ok) return [];
        const data = await resp.json();
        _projectTimelineCache = data.entries || [];
        return _projectTimelineCache;
    } catch (e) {
        return [];
    }
}

function getProjectTimelineMeta(type) {
    const t = (type || '').toUpperCase();
    if (t === 'FEAT') return { icon: 'sparkles', color: '#10b981', label: 'New Feature', tagClass: 'feat' };
    if (t === 'FIX')  return { icon: 'bug', color: '#ef4444', label: 'Bug Fix', tagClass: 'fix' };
    if (t === 'CONFIG') return { icon: 'settings', color: '#f59e0b', label: 'Config Change', tagClass: 'config' };
    return { icon: 'git-branch', color: '#3b82f6', label: 'Change', tagClass: 'feat' };
}

function escapeHtmlTimeline(str) {
    if (!str) return '';
    const div = document.createElement('div');
    div.textContent = str;
    return div.innerHTML;
}

async function loadFullProjectTimeline() {
    try {
        const entries = await fetchProjectTimeline();
        _fullTimelineData = entries;
        renderFullTimeline(entries);
    } catch(e) { console.error('Timeline load error:', e); }
}

function renderFullTimeline(entries) {
    const container = document.getElementById('project-timeline-full');
    if (!container) return;

    const filtered = _fullTimelineFilter === 'all'
        ? entries
        : entries.filter(e => (e.type || '').toUpperCase() === _fullTimelineFilter);

    const featCount = entries.filter(e => e.type === 'FEAT').length;
    const fixCount = entries.filter(e => e.type === 'FIX').length;
    const configCount = entries.filter(e => e.type === 'CONFIG').length;
    
    const setEl = (id, val) => { const el = document.getElementById(id); if(el) el.textContent = val; };
    setEl('tl-feat-count', featCount);
    setEl('tl-fix-count', fixCount);
    setEl('tl-config-count', configCount);
    setEl('tl-total-count', `${filtered.length} Events`);

    if (!filtered.length) {
        container.innerHTML = `<div style="text-align:center; padding:60px 20px; color:var(--ds-text-muted);">No events match this filter.</div>`;
        return;
    }

    const grouped = {};
    filtered.forEach(e => {
        const d = e.date || 'Unknown';
        if (!grouped[d]) grouped[d] = [];
        grouped[d].push(e);
    });

    let html = '';
    for (const [date, items] of Object.entries(grouped)) {
        const d = new Date(date + 'T00:00:00');
        const dayLabel = d.toLocaleDateString('en-US', { weekday: 'long', year: 'numeric', month: 'long', day: 'numeric' });

        html += `<div class="tl-day-separator"><span class="tl-day-label">${dayLabel}</span><span class="tl-day-line"></span></div>`;

        items.forEach(e => {
            const type = (e.type || '').toLowerCase();
            const typeUpper = (e.type || '').toUpperCase();
            let tagLabel = 'Change';
            if (typeUpper === 'FEAT') tagLabel = 'Feature';
            else if (typeUpper === 'FIX') tagLabel = 'Bug Fix';
            else if (typeUpper === 'CONFIG') tagLabel = 'Config';

            html += `<div class="tl-entry ${type}">
                <div class="tl-entry-card">
                    <div class="tl-entry-header">
                        <span class="tl-entry-tag ${type}">${tagLabel}</span>
                        <span class="tl-entry-date">${e.time || ''}</span>
                    </div>
                    <div class="tl-entry-text">${escapeHtmlTimeline(e.text)}</div>
                </div>
            </div>`;
        });
    }
    container.innerHTML = `<div style="position:absolute; left:15px; top:0; bottom:0; width:2px; background:var(--ds-border,#e2e8f0); border-radius:1px;"></div>` + html;
    safeCreateIcons();
}

function filterTimeline(type) {
    _fullTimelineFilter = type;
    document.querySelectorAll('.tl-chip').forEach(c => c.classList.remove('active'));
    const activeChip = document.querySelector(`.tl-chip[onclick="filterTimeline('${type}')"]`);
    if (activeChip) activeChip.classList.add('active');
    renderFullTimeline(_fullTimelineData);
}

// --- 2. SETTINGS ---
function initSettingsView() {
    const settings = JSON.parse(localStorage.getItem('fleet_settings') || '{}');
    const el = document.getElementById('settings-user-display');
    const userName = document.getElementById('user-name-display');
    if (el && userName) el.textContent = userName.textContent || 'Admin';

    const profileName = document.getElementById('settings-profile-name');
    const profileEmail = document.getElementById('settings-profile-email');
    const profileRole = document.getElementById('settings-profile-role');
    const profileAvatar = document.getElementById('settings-profile-avatar');
    if (profileName && userName) profileName.value = userName.textContent || '';
    if (profileEmail) profileEmail.value = localStorage.getItem('fleet_user_email') || '';
    if (profileRole) profileRole.textContent = localStorage.getItem('fleet_user_role') || 'Admin';
    if (profileAvatar && userName) profileAvatar.textContent = (userName.textContent || 'A').charAt(0).toUpperCase();

    updateThemeCards(settings.theme || 'dark');

    const syncEls = {'setting-auto-sync':'autoSync','setting-sync-interval':'syncInterval'};
    Object.entries(syncEls).forEach(([id,key]) => {
        const el = document.getElementById(id);
        if (el && settings[key] !== undefined) el.value = settings[key];
    });
    safeCreateIcons();
}

function switchSettingsPanel(panel) {
    document.querySelectorAll('.settings-panel').forEach(p => p.style.display = 'none');
    const target = document.getElementById('settings-panel-' + panel);
    if (target) target.style.display = 'block';
    document.querySelectorAll('[data-settings-nav]').forEach(btn => btn.classList.remove('active'));
    const navBtn = document.querySelector(`[data-settings-nav="${panel}"]`);
    if (navBtn) navBtn.classList.add('active');
    safeCreateIcons();
}

function updateThemeCards(mode) {
    document.querySelectorAll('.ds-theme-card').forEach(card => {
        card.classList.remove('active');
        if (card.dataset.themeCard === mode) card.classList.add('active');
    });
}

function saveSetting(key, value) {
    const settings = JSON.parse(localStorage.getItem('fleet_settings') || '{}');
    settings[key] = value;
    localStorage.setItem('fleet_settings', JSON.stringify(settings));
}

function saveProfile() {
    var name = document.getElementById('settings-profile-name');
    if (name && name.value) {
        var userName = document.getElementById('user-name-display');
        if (userName) userName.textContent = name.value;
        var initials = document.querySelector('.profile-initials');
        if (initials) initials.textContent = name.value.charAt(0).toUpperCase();
        localStorage.setItem('fleet_user_name', name.value);
    }
    if(typeof showToast === 'function') showToast('Profile saved successfully');
}

function setTheme(mode, silent) {
    if (mode === 'dark') {
        document.body.classList.remove('light-theme');
        document.body.setAttribute('data-theme', 'dark');
    } else if (mode === 'light') {
        document.body.classList.add('light-theme');
        document.body.setAttribute('data-theme', 'light');
    } else {
        const prefersDark = window.matchMedia('(prefers-color-scheme: dark)').matches;
        document.body.classList.toggle('light-theme', !prefersDark);
        document.body.setAttribute('data-theme', prefersDark ? 'dark' : 'light');
    }
    localStorage.setItem('fleet_theme', mode === 'light' ? 'light' : 'dark');
    updateThemeCards(mode);

    const icon = document.querySelector('#global-theme-toggle i');
    if (icon) {
        icon.setAttribute('data-lucide', mode === 'light' ? 'moon' : 'sun');
        safeCreateIcons();
    }
    if (typeof switchMapMode === 'function') {
        switchMapMode(mode === 'light' ? 'light' : 'dark');
    }
    if (!silent) saveSetting('theme', mode);
}

function showSyncStatus() {
    const resultBox = document.getElementById('sync-result-box');
    const resultContent = document.getElementById('sync-result-content');
    if (resultBox && resultContent) {
        resultBox.style.display = 'block';
        resultContent.innerHTML = '<p style="color:var(--ds-text-muted);">Loading sync status...</p>';
        fetch('/api/v1/scheduler/status').then(r => r.json()).then(data => {
            resultContent.innerHTML = '<pre style="font-size:0.8rem; color:var(--ds-text-muted); white-space:pre-wrap;">' + JSON.stringify(data, null, 2) + '</pre>';
        }).catch(e => {
            resultContent.innerHTML = '<p style="color:var(--ds-danger);">Error: ' + e.message + '</p>';
        });
    }
}

// --- 3. USER GUIDE ---
function scrollToGuide(id) {
    document.querySelectorAll('.guide-article').forEach(a => a.style.display = 'none');
    const el = document.getElementById(id);
    if (el) el.style.display = 'block';

    document.querySelectorAll('[data-guide-nav]').forEach(btn => btn.classList.remove('active'));
    const navKey = id.replace('guide-', '');
    const navBtn = document.querySelector(`[data-guide-nav="${navKey}"]`);
    if (navBtn) navBtn.classList.add('active');

    const contentArea = document.getElementById('guide-content-area');
    if (contentArea) contentArea.scrollTop = 0;
}

function filterGuide(query) {
    const q = query.toLowerCase().trim();
    document.querySelectorAll('.guide-article').forEach(article => {
        if (!q) { article.style.display = 'block'; return; }
        const text = article.textContent.toLowerCase();
        article.style.display = text.includes(q) ? 'block' : 'none';
    });
}

function initUserGuideView() {
    document.querySelectorAll('.guide-article').forEach(a => a.style.display = 'none');
    const overview = document.getElementById('guide-overview');
    if (overview) overview.style.display = 'block';
    safeCreateIcons();
}

// --- 4. SCHEDULER & SYNC ---
let _schedulerLoaded = false;

async function initSchedulerView() {
    if (_schedulerLoaded) return;
    _schedulerLoaded = true;
    await loadSchedulerStatus();
    await loadSyncHistory();
}

async function loadSchedulerStatus() {
    const token = localStorage.getItem('fleet_token');
    if (!token) return;

    try {
        const resp = await fetch('/api/v1/stats/summary', { headers: { 'Authorization': `Bearer ${token}` } });
        if (resp.ok) {
            const data = await resp.json();
            const devices = data.total_vehicles || data.devices || 0;
            const users = data.total_users || data.users || 0;
            const el = document.getElementById('sched-records');
            if(el) el.textContent = `${devices} devices, ${users} users`;
        }
    } catch (e) { const el = document.getElementById('sched-records'); if(el) el.textContent = 'Error'; }

    try {
        const resp = await fetch('/api/v1/sync/status', { headers: { 'Authorization': `Bearer ${token}` } });
        if (resp.ok) {
            const data = await resp.json();
            const statusEl = document.getElementById('sched-status');
            const lastSyncEl = document.getElementById('sched-last-sync');
            if (data.entries && data.entries.length > 0) {
                const last = data.entries[0];
                const status = last.status || 'unknown';
                if(statusEl) { statusEl.textContent = status === 'success' ? 'Running' : status; statusEl.style.color = status === 'success' ? '#059669' : '#d97706'; }
                if(lastSyncEl) lastSyncEl.textContent = last.end_time || '?';
            } else {
                if(statusEl) statusEl.textContent = 'No sync yet';
                if(lastSyncEl) lastSyncEl.textContent = 'Never';
            }
        }
    } catch (e) { const statusEl = document.getElementById('sched-status'); if(statusEl) { statusEl.textContent = 'Offline'; statusEl.style.color = '#dc2626'; } }
}

async function triggerManualSync() {
    const token = localStorage.getItem('fleet_token');
    if (!token) return;

    const btn = document.getElementById('sync-now-btn');
    if(btn) { btn.disabled = true; btn.innerHTML = '<i data-lucide="loader" style="width:16px; margin-right:8px; animation:spin 1s linear infinite;"></i> Syncing...'; safeCreateIcons(); }

    try {
        const resp = await fetch('/api/v1/sync/start', { method: 'POST', headers: { 'Authorization': `Bearer ${token}` } });
        const data = await resp.json();
        const resultBox = document.getElementById('sync-result-box');
        const resultContent = document.getElementById('sync-result-content');
        if(resultBox) resultBox.style.display = 'block';

        if (resp.ok && data.status === 'success') {
            const synced = data.synced || {};
            if(resultContent) resultContent.innerHTML = `
                <div style="display:flex; align-items:center; gap:12px; margin-bottom:12px;">
                    <span style="background:rgba(5,150,105,0.1); color:#059669; padding:6px 16px; border-radius:20px; font-weight:700; font-size:0.85rem;">SUCCESS</span>
                </div>
                <div style="display:grid; grid-template-columns:repeat(4,1fr); gap:12px;">
                    <div style="padding:12px; background:var(--fleet-bg); border-radius:10px; text-align:center;"><div style="font-size:1.4rem; font-weight:800; color:#2563eb;">${synced.users || 0}</div><div style="font-size:0.75rem; color:var(--text-dim);">Users</div></div>
                    <div style="padding:12px; background:var(--fleet-bg); border-radius:10px; text-align:center;"><div style="font-size:1.4rem; font-weight:800; color:#059669;">${synced.devices || 0}</div><div style="font-size:0.75rem; color:var(--text-dim);">Devices</div></div>
                </div>`;
        } else {
            if(resultContent) resultContent.innerHTML = `<div style="color:#dc2626; padding:12px; background:rgba(239,68,68,0.1); border-radius:8px;">Failed: ${data.detail || 'Unknown error'}</div>`;
        }
        await loadSchedulerStatus();
        await loadSyncHistory();
    } catch (e) {
        const resultBox = document.getElementById('sync-result-box');
        const resultContent = document.getElementById('sync-result-content');
        if(resultBox) resultBox.style.display = 'block';
        if(resultContent) resultContent.innerHTML = `<div style="color:#dc2626;">Network error: ${e.message}</div>`;
    }

    if(btn) { btn.disabled = false; btn.innerHTML = '<i data-lucide="refresh-cw" style="width:16px; margin-right:8px;"></i> Sync Now'; safeCreateIcons(); }
}

async function loadSyncHistory() {
    const token = localStorage.getItem('fleet_token');
    if (!token) return;
    const container = document.getElementById('sync-history-content');
    if(!container) return;

    try {
        const resp = await fetch('/api/v1/sync/status', { headers: { 'Authorization': `Bearer ${token}` } });
        if (!resp.ok) { container.innerHTML = '<p style="color:var(--text-dim);">Could not load sync history.</p>'; return; }
        const data = await resp.json();
        if (!data.entries || data.entries.length === 0) {
            container.innerHTML = '<p style="color:var(--text-dim);">No sync history yet.</p>'; return;
        }

        let html = '<div style="display:flex; flex-direction:column; gap:8px;">';
        for (const entry of data.entries) {
            const status = entry.status || 'unknown';
            const color = status === 'success' ? '#059669' : status === 'error' ? '#dc2626' : '#d97706';
            const bg = status === 'success' ? 'rgba(5,150,105,0.1)' : status === 'error' ? 'rgba(239,68,68,0.1)' : 'rgba(217,119,6,0.1)';
            const synced = entry.synced || {};
            html += `
                <div style="display:flex; align-items:center; gap:12px; padding:12px 16px; background:var(--fleet-bg); border-radius:10px; border-left:3px solid ${color};">
                    <span style="background:${bg}; color:${color}; padding:4px 12px; border-radius:16px; font-size:0.75rem; font-weight:700; min-width:70px; text-align:center;">${status.toUpperCase()}</span>
                    <div style="flex:1;"><span style="font-size:0.85rem; font-weight:600;">${entry.start_time || '-'}</span></div>
                    <span style="font-size:0.8rem; color:var(--text-dim);">U:${synced.users || 0} D:${synced.devices || 0}</span>
                </div>`;
        }
        html += '</div>';
        container.innerHTML = html;
    } catch (e) {
        container.innerHTML = `<p style="color:var(--text-dim);">Error loading history: ${e.message}</p>`;
    }
}

// Exports
window.loadFullProjectTimeline = loadFullProjectTimeline;
window.filterTimeline = filterTimeline;
window.initSettingsView = initSettingsView;
window.switchSettingsPanel = switchSettingsPanel;
window.saveSetting = saveSetting;
window.saveProfile = saveProfile;
window.setTheme = setTheme;
window.showSyncStatus = showSyncStatus;
window.scrollToGuide = scrollToGuide;
window.filterGuide = filterGuide;
window.initUserGuideView = initUserGuideView;
window.initSchedulerView = initSchedulerView;
window.triggerManualSync = triggerManualSync;