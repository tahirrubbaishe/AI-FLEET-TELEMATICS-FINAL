// ==========================================
// WORKSHOP MODULE (workshop.js) - Enterprise Workflow
// Job life-cycle:
//   Pending -> In Transit -> In Progress -> Ready for Pickup -> Awaiting Approval -> Completed
// Real-world features:
//   - Manage Workshops (name, address, phone, GPS coordinates, specialties, capacity)
//   - Create Work Order suggests the NEAREST workshop from the vehicle's live GPS position
//   - Assign Workshop for jobs created without one (e.g. auto-created from a failed DVIR)
//   - "Work Completed" asks for labour cost, parts cost and notes (real cost tracking)
// ==========================================

let workshopTabState = 'jobs';
let _workshopJobsCache = [];
let _workshopsCache = [];

const WS_SPECIALTIES = ['Engine', 'Brakes', 'Tires', 'Oil Change', 'Transmission', 'Electrical', 'AC', 'Body Work', 'Alignment', 'Heavy Vehicles'];
const WS_SERVICE_TYPES = ['Oil Change', 'Brake Service', 'Tire Service', 'Engine Repair', 'Transmission Service', 'Electrical Repair', 'AC Service', 'Wheel Alignment', 'Body Work', 'General Inspection'];

// ------------------------------------------
// HELPERS
// ------------------------------------------
function _wsEsc(str) {
    if (str === null || str === undefined) return '';
    return String(str)
        .replace(/&/g, '&amp;')
        .replace(/</g, '&lt;')
        .replace(/>/g, '&gt;')
        .replace(/"/g, '&quot;')
        .replace(/'/g, '&#39;');
}

function _wsStatusStyle(status) {
    switch (status) {
        case 'Pending':           return { bg: '#e3f2fd', fg: '#1565c0' };
        case 'In Transit':        return { bg: '#fff3e0', fg: '#e65100' };
        case 'In Progress':       return { bg: '#f3e5f5', fg: '#6a1b9a' };
        case 'Ready for Pickup':  return { bg: '#e0f2f1', fg: '#00695c' };
        case 'Awaiting Approval': return { bg: '#fff8e1', fg: '#f57f17' };
        case 'Completed':         return { bg: '#e8f5e9', fg: '#2e7d32' };
        default:                  return { bg: '#eceff1', fg: '#546e7a' };
    }
}

function _wsStatusBadge(status, big) {
    const c = _wsStatusStyle(status);
    const size = big ? 'font-size:0.85rem; padding:6px 12px;' : 'font-size:0.75rem; padding:4px 10px;';
    return `<span style="display:inline-block; ${size} border-radius:12px; font-weight:700; background:${c.bg}; color:${c.fg};">${_wsEsc(status)}</span>`;
}

async function _wsErrorText(res) {
    try {
        const data = await res.json();
        if (typeof data.detail === 'string') return data.detail;
        if (data.detail) return JSON.stringify(data.detail);
    } catch (e) { /* ignore */ }
    return 'Request failed (HTTP ' + res.status + ')';
}

function _wsNotify(msg, kind) {
    if (typeof showNotification === 'function') showNotification(msg, kind || 'info');
    else alert(msg);
}

function _wsJsonHeaders() {
    return { ...authHeaders(), 'Content-Type': 'application/json' };
}

function _wsMoney(n) {
    return 'Rs. ' + Number(n || 0).toLocaleString();
}

function _wsOverlay(id, innerHtml, width) {
    document.getElementById(id)?.remove();
    const modal = document.createElement('div');
    modal.className = 'modal-overlay active';
    modal.id = id;
    modal.style.cssText = 'position:fixed;inset:0;background:rgba(0,0,0,0.6);z-index:10010;display:flex;align-items:center;justify-content:center;backdrop-filter:blur(4px);';
    modal.innerHTML = `<div class="premium-card" style="width:${width || 720}px; max-width:95vw; max-height:90vh; padding:0; background:#fff; border-radius:16px; display:flex; flex-direction:column; overflow:hidden;">${innerHtml}</div>`;
    document.body.appendChild(modal);
    safeCreateIcons();
    return modal;
}

function _wsModalHeader(title, subtitle) {
    return `
        <div style="padding:18px 26px; border-bottom:1px solid #f1f5f9; display:flex; justify-content:space-between; align-items:center; background:#f8fafc;">
            <div>
                <h3 style="margin:0; font-size:1.2rem; font-weight:800; color:#1e293b;">${title}</h3>
                ${subtitle ? `<p style="margin:4px 0 0; color:#64748b; font-size:0.82rem;">${subtitle}</p>` : ''}
            </div>
            <button onclick="this.closest('.modal-overlay').remove()" style="background:none; border:none; font-size:1.6rem; cursor:pointer; color:#94a3b8;">&times;</button>
        </div>`;
}

const _wsInputStyle = 'width:100%; padding:10px 12px; border:1px solid #cbd5e1; border-radius:8px; font-size:0.9rem; box-sizing:border-box; background:#fff;';
const _wsLabelStyle = 'display:block; font-size:0.72rem; font-weight:700; color:#64748b; text-transform:uppercase; margin-bottom:6px;';

// ------------------------------------------
// LOAD
// ------------------------------------------
function initWorkshop() {
    loadWorkshopDashboard();
    // Auto refresh every 30 s so changes made from the driver app show up by themselves.
    if (_wsAutoTimer) clearInterval(_wsAutoTimer);
    _wsAutoTimer = setInterval(() => {
        const tc = document.getElementById('workshop-tab-content');
        if (!tc || tc.offsetParent === null) return;                       // workshop page not visible
        if (_wsDrag) return;                                               // user is dragging a card
        if (WS_MODAL_IDS.some(id => document.getElementById(id))) return;  // a dialog is open
        loadWorkshopDashboard(true);
    }, 30000);
}

async function loadWorkshopDashboard(silent) {
    const quiet = silent === true;
    try {
        const [dashRes, jobsRes] = await Promise.all([
            fetch('/api/maintenance/workshop/dashboard', { headers: authHeaders() }),
            fetch('/api/maintenance/workshop/jobs', { headers: authHeaders() })
        ]);

        if (dashRes.ok && jobsRes.ok) {
            const dashData = await dashRes.json();
            const jobsData = await jobsRes.json();

            _workshopJobsCache = jobsData.jobs || [];
            renderWorkshopKPI(dashData.kpis || {});
            _wsUpdateInventoryBadge((dashData.kpis || {}).low_stock_parts);
            if (quiet) {
                if (workshopTabState === 'jobs' && document.getElementById('ws-jobs-content')) _wsRenderJobsContent();
            } else {
                switchWorkshopTab(workshopTabState);
            }
        } else if (!quiet) {
            renderWorkshopEmptyState();
        }
    } catch (e) {
        console.error('Workshop API Error:', e);
        if (!quiet) renderWorkshopEmptyState();
    }
}

function renderWorkshopEmptyState() {
    renderWorkshopKPI({});
    const tc = document.getElementById('workshop-tab-content');
    if (tc) {
        tc.innerHTML = `<div class="premium-card" style="padding:60px 20px; text-align:center; color:var(--text-dim);">
            <i data-lucide="wrench" style="width:48px; height:48px; margin-bottom:16px; opacity:0.3;"></i>
            <h3 style="font-size:1.2rem; font-weight:700;">Workshop API Offline</h3>
            <p>Please check backend routes.</p>
        </div>`;
        safeCreateIcons();
    }
}

function renderWorkshopKPI(kpis) {
    const c = document.getElementById('workshop-kpi-cards');
    if (!c) return;

    const items = [
        { label: 'Active Jobs', value: kpis.active_jobs || 0, icon: 'clipboard-list', color: '#3b82f6' },
        { label: 'Pending Jobs', value: kpis.pending_jobs || 0, icon: 'clock', color: '#f59e0b' },
        { label: 'Completed', value: kpis.completed_jobs || 0, icon: 'check-circle', color: '#10b981' },
        { label: 'Vehicles in Shop', value: kpis.vehicles_in_workshop || 0, icon: 'warehouse', color: '#8b5cf6' },
    ];

    c.innerHTML = items.map(i => `
        <div class="premium-card mini-stat" style="padding:16px; text-align:center;">
            <div style="display:flex; align-items:center; justify-content:center; gap:8px; margin-bottom:8px;">
                <i data-lucide="${i.icon}" style="width:18px; color:${i.color};"></i>
                <span class="card-label" style="font-size:0.75rem; color:var(--text-dim); text-transform:uppercase; font-weight:600;">${i.label}</span>
            </div>
            <div class="card-value" style="font-size:1.6rem; font-weight:800; color:${i.color};">${i.value}</div>
        </div>
    `).join('');

    safeCreateIcons();
}

function switchWorkshopTab(tab) {
    workshopTabState = tab;

    document.querySelectorAll('.workshop-tab-btn').forEach(b => {
        b.classList.remove('active');
        b.style.background = 'transparent';
        b.style.color = 'var(--text-secondary)';
    });

    const btn = document.querySelector(`.workshop-tab-btn[data-wstab="${tab}"]`);
    if (btn) {
        btn.classList.add('active');
        btn.style.background = 'var(--brand-primary)';
        btn.style.color = '#fff';
    }

    const tc = document.getElementById('workshop-tab-content');
    if (!tc) return;

    if (tab === 'jobs') {
        renderWorkshopJobsTable(tc);
    } else if (tab === 'technicians') {
        renderTechniciansTab(tc);
    } else if (tab === 'inventory') {
        renderInventoryTab(tc);
    }
}

// ==========================================
// JOBS TAB: List view + Kanban Board view
// ==========================================
let _wsViewMode = 'list';
try { if (localStorage.getItem('ws_view_mode') === 'board') _wsViewMode = 'board'; } catch (e) { /* ignore */ }
const _wsFilters = { workshop: '', driver: '', priority: '', q: '' };
let _wsDrag = null;
let _wsAutoTimer = null;

const WS_COLUMNS = ['Pending', 'In Transit', 'In Progress', 'Ready for Pickup', 'Awaiting Approval', 'Completed'];
// Moves the ADMIN is allowed to make by drag and drop (everything else is a driver step).
const WS_MOVES = {
    'In Progress': ['Ready for Pickup'],
    'Awaiting Approval': ['Completed', 'In Progress']
};
// After this many hours in a status the card is marked late (red).
const WS_LATE_HOURS = { 'Pending': 24, 'In Transit': 6, 'In Progress': 72, 'Ready for Pickup': 12, 'Awaiting Approval': 24 };
const WS_MODAL_IDS = ['workshop-job-modal', 'create-wo-modal-v2', 'assign-ws-modal', 'work-complete-modal',
                      'manage-ws-modal', 'workshop-form-modal', 'reject-modal',
                      'part-form-modal', 'stock-move-modal', 'part-history-modal'];

function _wsPriorityRank(p) {
    switch (String(p || '').toLowerCase()) {
        case 'critical': return 0;
        case 'high': return 1;
        case 'medium': return 2;
        case 'low': return 3;
        default: return 4;
    }
}

function _wsPriorityColor(p) {
    switch (String(p || '').toLowerCase()) {
        case 'critical': return '#dc2626';
        case 'high': return '#f97316';
        case 'medium': return '#3b82f6';
        case 'low': return '#94a3b8';
        default: return '#cbd5e1';
    }
}

function _wsPriorityChip(p) {
    if (!p) return '';
    const c = _wsPriorityColor(p);
    return `<span style="font-size:0.66rem; font-weight:800; padding:2px 8px; border-radius:8px; background:${c}22; color:${c}; text-transform:uppercase;">${_wsEsc(p)}</span>`;
}

function _wsAgeText(h) {
    if (h === null || h === undefined || !isFinite(Number(h))) return '--';
    const n = Number(h);
    if (n < 1) return '&lt;1h';
    if (n < 48) return Math.round(n) + 'h';
    return Math.floor(n / 24) + 'd';
}

function _wsIsLate(job) {
    const limit = WS_LATE_HOURS[job.status];
    return !!limit && Number(job.age_hours) > limit;
}

function _wsAgeChip(job) {
    if (job.status === 'Completed') return '';
    const late = _wsIsLate(job);
    const color = late ? '#dc2626' : '#64748b';
    const bg = late ? '#fee2e2' : '#f1f5f9';
    return `<span title="Time in this status" style="font-size:0.7rem; font-weight:700; padding:2px 8px; border-radius:8px; background:${bg}; color:${color};">${late ? '! ' : ''}${_wsAgeText(job.age_hours)} in status</span>`;
}

function _wsFilteredJobs() {
    const q = _wsFilters.q.trim().toLowerCase();
    return _workshopJobsCache.filter(j => {
        if (_wsFilters.workshop && (j.workshop || '') !== _wsFilters.workshop) return false;
        if (_wsFilters.driver && (j.driver || '') !== _wsFilters.driver) return false;
        if (_wsFilters.priority && String(j.priority || '').toLowerCase() !== _wsFilters.priority) return false;
        if (q) {
            const hay = `${j.id} ${j.vehicle || ''} ${j.driver || ''} ${j.workshop || ''} ${j.type || ''}`.toLowerCase();
            if (!hay.includes(q)) return false;
        }
        return true;
    });
}

function _wsOptionList(values, selected, allLabel) {
    return `<option value="">${allLabel}</option>` + values.map(v =>
        `<option value="${_wsEsc(v)}" ${v === selected ? 'selected' : ''}>${_wsEsc(v)}</option>`).join('');
}

function renderWorkshopJobsTable(container) {
    const workshops = [...new Set(_workshopJobsCache.map(j => j.workshop).filter(Boolean))].sort();
    const drivers = [...new Set(_workshopJobsCache.map(j => j.driver).filter(Boolean))].sort();
    const field = 'padding:7px 10px; border:1px solid #cbd5e1; border-radius:8px; font-size:0.8rem; background:#fff;';

    container.innerHTML = `
        <div id="ws-jobs-toolbar" style="display:flex; flex-wrap:wrap; gap:8px; align-items:center; margin-bottom:12px;">
            <div style="display:inline-flex; border:1px solid #cbd5e1; border-radius:8px; overflow:hidden;">
                <button id="ws-view-list" onclick="_wsSetView('list')" style="padding:7px 14px; border:none; font-size:0.8rem; font-weight:700; cursor:pointer;">List</button>
                <button id="ws-view-board" onclick="_wsSetView('board')" style="padding:7px 14px; border:none; font-size:0.8rem; font-weight:700; cursor:pointer;">Board</button>
            </div>
            <input id="ws-filter-q" placeholder="Search job, vehicle, driver..." value="${_wsEsc(_wsFilters.q)}" oninput="_wsSetFilter('q', this.value)" style="${field} min-width:200px;">
            <select onchange="_wsSetFilter('workshop', this.value)" style="${field}">${_wsOptionList(workshops, _wsFilters.workshop, 'All workshops')}</select>
            <select onchange="_wsSetFilter('driver', this.value)" style="${field}">${_wsOptionList(drivers, _wsFilters.driver, 'All drivers')}</select>
            <select onchange="_wsSetFilter('priority', this.value)" style="${field}">
                <option value="">All priorities</option>
                ${['critical', 'high', 'medium', 'low'].map(p => `<option value="${p}" ${_wsFilters.priority === p ? 'selected' : ''}>${p.charAt(0).toUpperCase() + p.slice(1)}</option>`).join('')}
            </select>
            <button onclick="_wsClearFilters()" class="glass-btn" style="padding:7px 12px; font-size:0.78rem; font-weight:700;">Clear</button>
            <span style="margin-left:auto;"></span>
            <button onclick="openManageWorkshopsModal()" class="glass-btn" style="padding:8px 16px; font-size:0.8rem; font-weight:700;">
                <i data-lucide="map-pin" style="width:14px; margin-right:6px;"></i> Manage Workshops
            </button>
        </div>
        <div id="ws-jobs-content"></div>`;
    _wsStyleViewButtons();
    _wsRenderJobsContent();
}

function _wsStyleViewButtons() {
    const on = 'background:var(--brand-primary, #6366f1); color:#fff;';
    const off = 'background:#fff; color:#475569;';
    const l = document.getElementById('ws-view-list');
    const b = document.getElementById('ws-view-board');
    if (l) l.style.cssText = `padding:7px 14px; border:none; font-size:0.8rem; font-weight:700; cursor:pointer; ${_wsViewMode === 'list' ? on : off}`;
    if (b) b.style.cssText = `padding:7px 14px; border:none; font-size:0.8rem; font-weight:700; cursor:pointer; ${_wsViewMode === 'board' ? on : off}`;
}

window._wsSetView = function(mode) {
    _wsViewMode = mode === 'board' ? 'board' : 'list';
    try { localStorage.setItem('ws_view_mode', _wsViewMode); } catch (e) { /* ignore */ }
    _wsStyleViewButtons();
    _wsRenderJobsContent();
};

window._wsSetFilter = function(key, value) {
    _wsFilters[key] = String(value || '');
    _wsRenderJobsContent();
};

window._wsClearFilters = function() {
    _wsFilters.workshop = ''; _wsFilters.driver = ''; _wsFilters.priority = ''; _wsFilters.q = '';
    const tc = document.getElementById('workshop-tab-content');
    if (tc) renderWorkshopJobsTable(tc);
};

function _wsRenderJobsContent() {
    const box = document.getElementById('ws-jobs-content');
    if (!box) return;
    if (!_workshopJobsCache.length) {
        box.innerHTML = '<div class="premium-card" style="padding:40px; text-align:center; color:var(--text-dim);">No workshop jobs yet.</div>';
        return;
    }
    const jobs = _wsFilteredJobs();
    const scrollLeft = document.getElementById('ws-board')?.scrollLeft || 0;
    if (_wsViewMode === 'board') {
        box.innerHTML = _wsBoardHtml(jobs);
        const board = document.getElementById('ws-board');
        if (board) board.scrollLeft = scrollLeft;
    } else {
        box.innerHTML = jobs.length
            ? _wsTableHtml(jobs)
            : '<div class="premium-card" style="padding:40px; text-align:center; color:var(--text-dim);">No jobs match the filters.</div>';
    }
    safeCreateIcons();
}

// ---------- LIST VIEW ----------
function _wsTableHtml(jobs) {
    return `
        <div class="premium-card" style="overflow-x:auto;">
            <table class="modern-table" style="width:100%;">
                <thead>
                    <tr>
                        <th>Job ID</th><th>Vehicle</th><th>Driver</th><th>Workshop</th>
                        <th>Status</th><th>In Status</th><th>Cost (PKR)</th><th>Action</th>
                    </tr>
                </thead>
                <tbody>
                    ${jobs.map(job => {
                        const needsWorkshop = !job.workshop_id && job.status === 'Pending';
                        const workshopCell = job.workshop_id
                            ? _wsEsc(job.workshop)
                            : `<span style="font-size:0.75rem; font-weight:700; color:#b45309; background:#fef3c7; padding:3px 8px; border-radius:8px;">Unassigned</span>`;
                        let quickBtn = '';
                        if (job.status === 'In Progress') {
                            quickBtn = `<button onclick="openWorkCompleteModal('${_wsEsc(job.id)}')" class="glass-btn" style="padding:6px 12px; font-size:0.75rem; font-weight:700; margin-left:6px; border:1px solid #10b981; color:#10b981; background:#fff;">
                                <i data-lucide="check" style="width:14px; margin-right:4px;"></i> Work Completed</button>`;
                        }
                        return `
                        <tr>
                            <td style="font-weight:700; color:var(--brand-primary);">${_wsEsc(job.id)}</td>
                            <td style="font-weight:600;">${_wsEsc(job.vehicle)}</td>
                            <td>${(!job.driver || job.driver === 'Unassigned') ? `<span onclick="openAssignDriverModal('${_wsEsc(job.id)}')" title="Click to assign driver" style="cursor:pointer;background:#fef3c7;color:#b45309;padding:3px 9px;border-radius:999px;font-size:0.75rem;font-weight:700;">Unassigned</span>` : _wsEsc(job.driver)}</td>
                            <td>${workshopCell}</td>
                            <td>${_wsStatusBadge(job.status)}</td>
                            <td>${_wsAgeChip(job) || '<span style="color:#94a3b8;">--</span>'}</td>
                            <td style="font-weight:600;">${_wsMoney(job.cost)}</td>
                            <td style="white-space:nowrap;">
                                <button onclick="openWorkshopJobDetails('${_wsEsc(job.id)}')" class="glass-btn" style="padding:6px 12px; font-size:0.75rem; font-weight:700;">
                                    <i data-lucide="eye" style="width:14px; margin-right:4px;"></i> View Details
                                </button>${quickBtn}
                            </td>
                        </tr>
                    `}).join('')}
                </tbody>
            </table>
        </div>`;
}

// ---------- BOARD VIEW ----------
function _wsCardHtml(job) {
    const id = _wsEsc(job.id);
    const draggable = (WS_MOVES[job.status] || []).length > 0;
    const late = _wsIsLate(job);

    let actions = '';
    if (job.status === 'Pending' && !job.workshop_id) {
        actions = `<button onclick="event.stopPropagation(); openAssignWorkshopModal('${id}')" class="glass-btn" style="padding:5px 10px; font-size:0.7rem; font-weight:700; border:1px solid #f59e0b; color:#b45309; background:#fff;">Assign Workshop</button>`;
    } else if (job.status === 'In Progress') {
        actions = `<button onclick="event.stopPropagation(); openWorkCompleteModal('${id}')" class="glass-btn" style="padding:5px 10px; font-size:0.7rem; font-weight:700; border:1px solid #10b981; color:#10b981; background:#fff;">Work Completed</button>`;
    } else if (job.status === 'Awaiting Approval') {
        actions = `
            <button onclick="event.stopPropagation(); rejectWorkshopJob('${id}')" class="glass-btn" style="padding:5px 10px; font-size:0.7rem; font-weight:700; border:1px solid #ef4444; color:#ef4444; background:#fff;">Reject</button>
            <button onclick="event.stopPropagation(); approveWorkshopJob('${id}')" class="glass-btn" style="padding:5px 10px; font-size:0.7rem; font-weight:700; border:none; color:#fff; background:#10b981;">Approve</button>`;
    }

    const reject = (job.status === 'In Progress' && job.reject_reason)
        ? `<div style="margin-top:8px; padding:6px 8px; background:#fef2f2; border:1px solid #fecaca; border-radius:8px; font-size:0.72rem; color:#991b1b;"><b>Sent back:</b> ${_wsEsc(job.reject_reason)}</div>`
        : '';

    const workshop = job.workshop_id
        ? `<span style="color:#475569;">${_wsEsc(job.workshop)}</span>`
        : `<span style="font-weight:700; color:#b45309; background:#fef3c7; padding:1px 7px; border-radius:8px;">Unassigned</span>`;

    return `
        <div class="ws-card" ${draggable ? `draggable="true" ondragstart="_wsDragStart(event, '${id}')" ondragend="_wsDragEnd()"` : ''}
             onclick="openWorkshopJobDetails('${id}')"
             style="background:#fff; border:1px solid ${late ? '#fca5a5' : '#e2e8f0'}; border-left:4px solid ${_wsPriorityColor(job.priority)}; border-radius:10px; padding:10px 12px; margin-bottom:10px; cursor:${draggable ? 'grab' : 'pointer'}; box-shadow:0 1px 2px rgba(15,23,42,0.06);">
            <div style="display:flex; justify-content:space-between; align-items:center; gap:6px;">
                <span style="font-weight:800; color:#6366f1; font-size:0.82rem;">${id}</span>
                ${_wsPriorityChip(job.priority)}
            </div>
            <div style="font-weight:700; color:#1e293b; margin-top:4px; font-size:0.9rem;">${_wsEsc(job.vehicle)}</div>
            <div style="font-size:0.75rem; color:#64748b; margin-top:2px;">${_wsEsc(job.driver)} &bull; ${_wsEsc(job.type || '')}</div>
            <div style="font-size:0.74rem; margin-top:4px;">${workshop}</div>
            ${reject}
            <div style="display:flex; justify-content:space-between; align-items:center; gap:6px; margin-top:8px; flex-wrap:wrap;">
                <span>${_wsAgeChip(job)}</span>
                ${Number(job.cost) > 0 ? `<span style="font-size:0.74rem; font-weight:700; color:#065f46;">${_wsMoney(job.cost)}</span>` : ''}
            </div>
            ${actions ? `<div style="display:flex; gap:6px; justify-content:flex-end; margin-top:8px;">${actions}</div>` : ''}
        </div>`;
}

function _wsBoardHtml(jobs) {
    const cols = WS_COLUMNS.map(status => {
        let list = jobs.filter(j => j.status === status);
        if (status === 'Completed') {
            list.sort((a, b) => Number(a.age_hours || 0) - Number(b.age_hours || 0));   // latest first
        } else {
            list.sort((a, b) => (_wsPriorityRank(a.priority) - _wsPriorityRank(b.priority)) ||
                                (Number(b.age_hours || 0) - Number(a.age_hours || 0)));   // priority, then oldest
        }
        const total = list.length;
        let note = '';
        if (status === 'Completed' && total > 20) {
            list = list.slice(0, 20);
            note = `<div style="text-align:center; font-size:0.7rem; color:#94a3b8; padding:4px;">Showing latest 20 of ${total}</div>`;
        }
        const c = _wsStatusStyle(status);
        const body = list.length
            ? list.map(_wsCardHtml).join('') + note
            : '<div style="text-align:center; font-size:0.78rem; color:#94a3b8; padding:18px 6px;">No jobs</div>';
        return `
            <div class="ws-col" data-status="${status}" ondragover="_wsDragOver(event)" ondrop="_wsDrop(event, '${status}')"
                 style="flex:0 0 280px; background:#f8fafc; border:1px solid #e2e8f0; border-top:4px solid ${c.fg}; border-radius:12px;">
                <div style="display:flex; justify-content:space-between; align-items:center; padding:10px 12px;">
                    ${_wsStatusBadge(status)}
                    <span style="font-weight:800; color:#475569; font-size:0.85rem;">${total}</span>
                </div>
                <div style="padding:0 10px 4px; min-height:80px; max-height:68vh; overflow-y:auto;">${body}</div>
            </div>`;
    }).join('');
    return `<div id="ws-board" style="display:flex; gap:12px; overflow-x:auto; padding-bottom:12px; align-items:flex-start;">${cols}</div>`;
}

// ---------- DRAG AND DROP ----------
function _wsResetDragStyles() {
    document.querySelectorAll('.ws-col').forEach(col => {
        col.style.outline = '';
        col.style.opacity = '';
        col.style.background = '#f8fafc';
    });
}

window._wsDragStart = function(ev, jobId) {
    const job = _workshopJobsCache.find(j => j.id === jobId);
    if (!job) return;
    _wsDrag = { id: jobId, status: job.status };
    try { ev.dataTransfer.setData('text/plain', jobId); ev.dataTransfer.effectAllowed = 'move'; } catch (e) { /* ignore */ }
    const valid = WS_MOVES[job.status] || [];
    document.querySelectorAll('.ws-col').forEach(col => {
        const st = col.dataset.status;
        if (st === job.status) return;
        if (valid.includes(st)) { col.style.outline = '3px solid #22c55e'; col.style.background = '#f0fdf4'; }
        else { col.style.opacity = '0.45'; }
    });
};

window._wsDragEnd = function() {
    _wsDrag = null;
    _wsResetDragStyles();
};

window._wsDragOver = function(ev) {
    if (_wsDrag) ev.preventDefault();   // allow the drop so we can explain a refused move
};

function _wsWhyNot(from) {
    switch (from) {
        case 'Pending': return 'The driver starts this job with the pre-inspection in the driver app.';
        case 'In Transit': return 'The driver checks in at the workshop from the driver app.';
        case 'In Progress': return 'From In Progress the only admin step is Work Completed (drag to Ready for Pickup).';
        case 'Ready for Pickup': return 'The driver does the post-inspection in the driver app.';
        case 'Awaiting Approval': return 'From Awaiting Approval you can only Approve (Completed) or Reject (In Progress).';
        case 'Completed': return 'Completed jobs are final and cannot be moved.';
        default: return 'This step is done from the driver app.';
    }
}

window._wsDrop = function(ev, status) {
    ev.preventDefault();
    const drag = _wsDrag;
    window._wsDragEnd();
    if (!drag || drag.status === status) return;
    const valid = WS_MOVES[drag.status] || [];
    if (!valid.includes(status)) {
        _wsNotify(_wsWhyNot(drag.status), 'warning');
        return;
    }
    if (drag.status === 'In Progress' && status === 'Ready for Pickup') {
        openWorkCompleteModal(drag.id);
    } else if (drag.status === 'Awaiting Approval' && status === 'Completed') {
        if (confirm(`Approve and close ${drag.id}?`)) approveWorkshopJob(drag.id);
    } else if (drag.status === 'Awaiting Approval' && status === 'In Progress') {
        rejectWorkshopJob(drag.id);
    }
};

// ==========================================
// WORKSHOP CHOICE LIST (shared by Create Work Order + Assign Workshop)
// ==========================================
// data = response of /workshops/nearest or /workshop/jobs/{id}/suggest-workshops
const _wsChoiceCtx = {};

function _wsRenderChoices(container, data, radioName, preselectId) {
    const items = (data && Array.isArray(data.items)) ? data.items : [];
    let html = '';

    if (data && data.position_error) {
        html += `<div style="margin-bottom:10px; padding:10px 12px; background:#fffbeb; border:1px solid #fde68a; border-radius:8px; font-size:0.78rem; color:#92400e;">${_wsEsc(data.position_error)} Showing workshops without distance.</div>`;
    } else if (data && data.vehicle_position) {
        let stale = '';
        if (data.position_age_hours !== null && data.position_age_hours !== undefined && data.position_age_hours > 6) {
            stale = ` <b style="color:#b45309;">Last GPS fix of this vehicle was ${data.position_age_hours} hours ago.</b>`;
        }
        html += `<div style="margin-bottom:10px; font-size:0.75rem; color:#64748b;">${_wsEsc(data.distance_note || '')}${stale}</div>`;
    }

    if (!items.length) {
        html += `<div style="padding:16px; border:1px dashed #cbd5e1; border-radius:10px; color:#64748b; font-size:0.85rem;">
            No active workshops saved yet. Add your own in <b>Manage Workshops</b>, or use the map backup below.</div>`;
    } else {
        const hasPreselect = preselectId !== undefined && preselectId !== null && items.some(i => i.id === preselectId);
        html += items.map(w => {
            const dist = (w.distance_km !== null && w.distance_km !== undefined) ? `${w.distance_km} km away` : 'Distance unknown';
            const tags = [];
            if (w.suggested) tags.push(`<span style="background:#dcfce7; color:#166534; font-size:0.68rem; font-weight:800; padding:2px 8px; border-radius:8px;">NEAREST / SUGGESTED</span>`);
            if (w.matches_specialty) tags.push(`<span style="background:#e0e7ff; color:#3730a3; font-size:0.68rem; font-weight:800; padding:2px 8px; border-radius:8px;">MATCHES SERVICE</span>`);
            if (w.is_full) tags.push(`<span style="background:#fee2e2; color:#991b1b; font-size:0.68rem; font-weight:800; padding:2px 8px; border-radius:8px;">FULL</span>`);
            if (w.source === 'map') tags.push(`<span style="background:#fef3c7; color:#92400e; font-size:0.68rem; font-weight:800; padding:2px 8px; border-radius:8px;">FROM MAP - VERIFY</span>`);
            const checked = hasPreselect ? (w.id === preselectId) : w.suggested;
            const border = checked ? '#22c55e' : '#e2e8f0';
            const bg = w.is_full ? '#f8fafc' : '#fff';
            return `
                <label style="display:flex; gap:12px; align-items:flex-start; padding:12px 14px; border:2px solid ${border}; background:${bg}; border-radius:12px; margin-bottom:10px; cursor:pointer; ${w.is_full ? 'opacity:0.65;' : ''}">
                    <input type="radio" name="${radioName}" value="${w.id}" ${checked ? 'checked' : ''} style="margin-top:4px;">
                    <div style="flex:1;">
                        <div style="display:flex; justify-content:space-between; gap:8px; flex-wrap:wrap;">
                            <span style="font-weight:800; color:#1e293b;">${_wsEsc(w.name)}</span>
                            <span style="font-weight:700; color:#0f766e; font-size:0.85rem;">${_wsEsc(dist)}</span>
                        </div>
                        <div style="font-size:0.78rem; color:#64748b; margin-top:2px;">${_wsEsc(w.address || 'No address')}${w.phone ? ' &bull; ' + _wsEsc(w.phone) : ''}</div>
                        <div style="font-size:0.75rem; color:#475569; margin-top:4px;">Load: ${w.active_jobs}/${w.capacity} jobs &bull; ${w.specialties.length ? _wsEsc(w.specialties.join(', ')) : 'No specialties listed'}</div>
                        ${tags.length ? `<div style="display:flex; gap:6px; flex-wrap:wrap; margin-top:6px;">${tags.join('')}</div>` : ''}
                    </div>
                </label>`;
        }).join('');
    }

    html += `
        <div style="margin-top:8px; padding-top:12px; border-top:1px dashed #e2e8f0;">
            <button type="button" onclick="_wsFindMapGarages('${radioName}')" class="glass-btn" style="padding:8px 14px; font-size:0.78rem; font-weight:700;">
                <i data-lucide="map" style="width:14px; margin-right:6px;"></i> Find nearby garages on map (backup)
            </button>
            <div id="${radioName}-map-results" style="margin-top:10px;"></div>
        </div>`;

    container.innerHTML = html;
    safeCreateIcons();
}

// Backup: garages from the map around the vehicle (OpenStreetMap). Saved as a workshop when chosen.
window._wsFindMapGarages = async function(radioName) {
    const ctx = _wsChoiceCtx[radioName];
    const box = document.getElementById(`${radioName}-map-results`);
    if (!ctx || !box) return;
    const vId = ctx.getVehicleId();
    if (!vId) {
        box.innerHTML = '<div style="font-size:0.8rem; color:#b45309;">Select a vehicle first.</div>';
        return;
    }
    box.innerHTML = '<div style="font-size:0.8rem; color:#94a3b8;">Searching the map around the vehicle...</div>';
    try {
        const res = await fetch(`/api/maintenance/workshops/nearby-map?vehicle_id=${encodeURIComponent(vId)}&radius_km=15`, { headers: authHeaders() });
        if (!res.ok) throw new Error(await _wsErrorText(res));
        const data = await res.json();
        ctx.mapItems = data.items || [];
        if (!ctx.mapItems.length) {
            box.innerHTML = '<div style="font-size:0.8rem; color:#64748b;">No garages found within 15 km on the map. Add one manually from Manage Workshops.</div>';
            return;
        }
        const warn = `<div style="margin-bottom:8px; padding:8px 10px; background:#fffbeb; border:1px solid #fde68a; border-radius:8px; font-size:0.74rem; color:#92400e;">${_wsEsc(data.note || '')}</div>`;
        box.innerHTML = warn + ctx.mapItems.map((g, i) => `
            <div style="display:flex; justify-content:space-between; gap:10px; align-items:center; padding:10px 12px; border:1px solid #e2e8f0; border-radius:10px; margin-bottom:8px;">
                <div>
                    <div style="font-weight:700; color:#1e293b; font-size:0.88rem;">${_wsEsc(g.name)} <span style="color:#0f766e; font-weight:700; font-size:0.78rem;">&bull; ${g.distance_km} km</span></div>
                    <div style="font-size:0.75rem; color:#64748b;">${_wsEsc(g.address || 'No address on map')}${g.phone ? ' &bull; ' + _wsEsc(g.phone) : ' &bull; No phone on map'}</div>
                    <a href="https://www.google.com/maps?q=${g.latitude},${g.longitude}" target="_blank" rel="noopener" style="font-size:0.72rem; color:#0f766e;">View on map</a>
                </div>
                <button type="button" onclick="_wsUseMapGarage('${radioName}', ${i})" class="glass-btn primary" style="padding:6px 12px; font-size:0.74rem; background:#6366f1; border:none; color:#fff; font-weight:700; white-space:nowrap;">Use this garage</button>
            </div>`).join('');
    } catch (e) {
        box.innerHTML = `<div style="font-size:0.8rem; color:#b91c1c;">${_wsEsc(e.message || 'Map search failed')}</div>`;
    }
};

window._wsUseMapGarage = async function(radioName, idx) {
    const ctx = _wsChoiceCtx[radioName];
    const g = ctx && ctx.mapItems ? ctx.mapItems[idx] : null;
    if (!g) return;
    try {
        const res = await fetch('/api/maintenance/workshops/from-map', {
            method: 'POST',
            headers: _wsJsonHeaders(),
            body: JSON.stringify({
                name: g.name, latitude: g.latitude, longitude: g.longitude,
                address: g.address || null, phone: g.phone || null, specialties: g.specialties || []
            })
        });
        if (!res.ok) { _wsNotify(await _wsErrorText(res), 'warning'); return; }
        const data = await res.json();
        _wsNotify(data.message || 'Garage saved to your workshops.', 'success');
        await ctx.reload(data.workshop_id);
    } catch (e) {
        console.error(e);
        _wsNotify('Network error. Is the backend running?', 'warning');
    }
};

function _wsSelectedWorkshopId(radioName) {
    const el = document.querySelector(`input[name="${radioName}"]:checked`);
    return el ? parseInt(el.value, 10) : null;
}

// ==========================================
// CREATE WORK ORDER (replaces the old static modal)
// ==========================================
window.openCreateWorkOrderModal = async function() {
    const typeOptions = WS_SERVICE_TYPES.map(t => `<option value="${_wsEsc(t)}">${_wsEsc(t)}</option>`).join('');
    _wsOverlay('create-wo-modal-v2', `
        ${_wsModalHeader('Create Work Order', 'The nearest workshop is suggested from the vehicle\'s live GPS position.')}
        <div style="padding:22px 26px; overflow-y:auto;">
            <div style="display:grid; grid-template-columns:1fr 1fr; gap:14px; margin-bottom:14px;">
                <div><label style="${_wsLabelStyle}">Vehicle</label><select id="wo2-vehicle" style="${_wsInputStyle}"><option value="">Loading...</option></select></div>
                <div><label style="${_wsLabelStyle}">Driver</label><select id="wo2-driver" style="${_wsInputStyle}"><option value="">Loading...</option></select></div>
                <div><label style="${_wsLabelStyle}">Service Type</label><select id="wo2-type" style="${_wsInputStyle}">${typeOptions}</select></div>
                <div><label style="${_wsLabelStyle}">Priority</label>
                    <select id="wo2-priority" style="${_wsInputStyle}"><option>Low</option><option selected>Medium</option><option>High</option><option>Critical</option></select></div>
            </div>
            <div style="${_wsLabelStyle}">Workshop (nearest first)</div>
            <div id="wo2-workshops"><div style="padding:14px; color:#94a3b8; font-size:0.85rem;">Select a vehicle to see nearby workshops.</div></div>
            <div style="display:flex; justify-content:flex-end; gap:10px; margin-top:18px;">
                <button onclick="this.closest('.modal-overlay').remove()" class="glass-btn" style="padding:10px 20px; font-weight:700;">Cancel</button>
                <button onclick="submitNewWorkOrder()" class="glass-btn primary" style="padding:10px 24px; background:#6366f1; border:none; color:#fff; font-weight:700;">Create Work Order</button>
            </div>
        </div>
    `, 760);

    const vSelect = document.getElementById('wo2-vehicle');
    const dSelect = document.getElementById('wo2-driver');

    try {
        const vRes = await fetch('/api/v1/vehicles/live?limit=5000', { headers: authHeaders() });
        const vData = await vRes.json();
        const vehicles = Array.isArray(vData) ? vData : (vData.items || vData.vehicles || []);
        vSelect.innerHTML = '<option value="">Select a Vehicle...</option>' +
            vehicles.map(v => `<option value="${_wsEsc(v.id)}">${_wsEsc(v.name || v.uniqueId || v.id)}</option>`).join('');
    } catch (e) { console.error(e); vSelect.innerHTML = '<option value="">Could not load vehicles</option>'; }

    try {
        const dRes = await fetch('/api/maintenance/workshop/drivers', { headers: authHeaders() });
        const dData = await dRes.json();
        dSelect.innerHTML = '<option value="">Select a Driver...</option>' +
            (dData.drivers || []).map(d => `<option value="${_wsEsc(d.id)}">${_wsEsc(d.name)}</option>`).join('');
    } catch (e) { console.error(e); dSelect.innerHTML = '<option value="">Could not load drivers</option>'; }

    const refresh = () => _wsLoadCreateSuggestions();
    vSelect.addEventListener('change', refresh);
    document.getElementById('wo2-type').addEventListener('change', refresh);
};

async function _wsLoadCreateSuggestions(preselectId) {
    const box = document.getElementById('wo2-workshops');
    const vId = document.getElementById('wo2-vehicle')?.value;
    const type = document.getElementById('wo2-type')?.value || '';
    if (!box) return;
    _wsChoiceCtx['wo2-workshop'] = {
        getVehicleId: () => document.getElementById('wo2-vehicle')?.value,
        reload: (id) => _wsLoadCreateSuggestions(id),
        mapItems: []
    };
    if (!vId) {
        box.innerHTML = '<div style="padding:14px; color:#94a3b8; font-size:0.85rem;">Select a vehicle to see nearby workshops.</div>';
        return;
    }
    box.innerHTML = '<div style="padding:14px; color:#94a3b8; font-size:0.85rem;">Finding nearest workshops...</div>';
    try {
        const res = await fetch(`/api/maintenance/workshops/nearest?vehicle_id=${encodeURIComponent(vId)}&job_type=${encodeURIComponent(type)}`, { headers: authHeaders() });
        if (!res.ok) throw new Error(await _wsErrorText(res));
        _wsRenderChoices(box, await res.json(), 'wo2-workshop', preselectId);
    } catch (e) {
        box.innerHTML = `<div style="padding:14px; color:#b91c1c; font-size:0.85rem;">${_wsEsc(e.message || 'Could not load workshops')}</div>`;
    }
}

window.submitNewWorkOrder = async function() {
    const vId = document.getElementById('wo2-vehicle')?.value;
    const dId = document.getElementById('wo2-driver')?.value;
    const type = document.getElementById('wo2-type')?.value;
    const priority = document.getElementById('wo2-priority')?.value;

    if (!vId || !dId) {
        _wsNotify('Please select both Vehicle and Driver.', 'warning');
        return;
    }

    const workshopId = _wsSelectedWorkshopId('wo2-workshop');
    if (!workshopId && !confirm('No workshop selected. The job will be created as "Unassigned". Continue?')) return;

    const payload = {
        vehicle_id: parseInt(vId, 10),
        driver_id: parseInt(dId, 10),
        workshop_id: workshopId,
        service_type: type,
        priority: priority
    };

    try {
        const res = await fetch('/api/maintenance/workshop/jobs', {
            method: 'POST',
            headers: _wsJsonHeaders(),
            body: JSON.stringify(payload)
        });
        if (res.ok) {
            document.getElementById('create-wo-modal-v2')?.remove();
            _wsNotify('Work Order created successfully!', 'success');
            loadWorkshopDashboard();
        } else {
            _wsNotify(await _wsErrorText(res), 'warning');
        }
    } catch (e) {
        console.error(e);
        _wsNotify('Network error. Is the backend running?', 'warning');
    }
};

// ==========================================
// ASSIGN WORKSHOP (for jobs created without one, e.g. from a failed DVIR)
// ==========================================
window.openAssignWorkshopModal = async function(jobId) {
    const job = _workshopJobsCache.find(j => j.id === jobId);
    _wsOverlay('assign-ws-modal', `
        ${_wsModalHeader('Assign Workshop', _wsEsc(jobId) + (job ? ' &bull; ' + _wsEsc(job.vehicle) + ' &bull; ' + _wsEsc(job.type || '') : ''))}
        <div style="padding:22px 26px; overflow-y:auto;">
            <div id="assign-ws-list"><div style="padding:14px; color:#94a3b8;">Finding nearest workshops...</div></div>
            <div style="display:flex; justify-content:flex-end; gap:10px; margin-top:18px;">
                <button onclick="this.closest('.modal-overlay').remove()" class="glass-btn" style="padding:10px 20px; font-weight:700;">Cancel</button>
                <button onclick="submitAssignWorkshop('${_wsEsc(jobId)}')" class="glass-btn primary" style="padding:10px 24px; background:#6366f1; border:none; color:#fff; font-weight:700;">Assign</button>
            </div>
        </div>
    `, 700);
    await _wsLoadAssignSuggestions(jobId);
};

async function _wsLoadAssignSuggestions(jobId, preselectId) {
    const job = _workshopJobsCache.find(j => j.id === jobId);
    _wsChoiceCtx['assign-ws'] = {
        getVehicleId: () => (job ? job.vehicle_id : null),
        reload: (id) => _wsLoadAssignSuggestions(jobId, id),
        mapItems: []
    };
    const box = document.getElementById('assign-ws-list');
    if (!box) return;
    try {
        const res = await fetch(`/api/maintenance/workshop/jobs/${encodeURIComponent(jobId)}/suggest-workshops`, { headers: authHeaders() });
        if (!res.ok) throw new Error(await _wsErrorText(res));
        _wsRenderChoices(box, await res.json(), 'assign-ws', preselectId);
    } catch (e) {
        box.innerHTML = `<div style="padding:14px; color:#b91c1c;">${_wsEsc(e.message)}</div>`;
    }
}

window.submitAssignWorkshop = async function(jobId) {
    const workshopId = _wsSelectedWorkshopId('assign-ws');
    if (!workshopId) { _wsNotify('Please choose a workshop.', 'warning'); return; }
    try {
        const res = await fetch(`/api/maintenance/workshop/jobs/${encodeURIComponent(jobId)}/assign-workshop`, {
            method: 'POST',
            headers: _wsJsonHeaders(),
            body: JSON.stringify({ workshop_id: workshopId })
        });
        if (res.ok) {
            const data = await res.json();
            _wsNotify(data.message || 'Workshop assigned.', 'success');
            document.getElementById('assign-ws-modal')?.remove();
            document.getElementById('workshop-job-modal')?.remove();
            loadWorkshopDashboard();
        } else {
            _wsNotify(await _wsErrorText(res), 'warning');
        }
    } catch (e) {
        console.error(e);
        _wsNotify('Network error. Is the backend running?', 'warning');
    }
};

// ==========================================
// WORK COMPLETED (labour, parts from stock, other parts)
// ==========================================
let _wcPartsAll = [];   // active parts of the inventory
let _wcLines = [];      // parts used on this job: {part_id, name, part_number, unit, quantity, unit_price, prevQty}

function _wcMax(line) {
    const part = _wcPartsAll.find(p => p.id === line.part_id);
    return (part ? part.quantity : 0) + (line.prevQty || 0);   // stock + what this job already holds
}

window.openWorkCompleteModal = async function(jobId) {
    const job = _workshopJobsCache.find(j => j.id === jobId);
    const log = (job && job.workLog) || {};
    _wcPartsAll = [];
    _wcLines = ((job && job.parts_used) || []).map(p => ({
        part_id: p.part_id, name: p.name, part_number: p.part_number, unit: 'pcs',
        quantity: p.quantity, unit_price: p.unit_price, prevQty: p.quantity
    }));
    _wsOverlay('work-complete-modal', `
        ${_wsModalHeader('Work Completed', _wsEsc(jobId) + (job ? ' &bull; ' + _wsEsc(job.vehicle) + ' &bull; ' + _wsEsc(job.workshop) : ''))}
        <div style="padding:22px 26px; overflow-y:auto;">
            <div style="display:grid; grid-template-columns:1fr 1fr; gap:14px; margin-bottom:14px;">
                <div><label style="${_wsLabelStyle}">Labour Cost (PKR)</label><input id="wc-labour" type="number" min="0" step="1" value="${Number(log.labour_cost || 0)}" style="${_wsInputStyle}" oninput="_wsUpdateTotal()"></div>
                <div><label style="${_wsLabelStyle}">Other Parts Cost (PKR, not in stock)</label><input id="wc-parts" type="number" min="0" step="1" value="${Number(log.other_parts_cost || 0)}" style="${_wsInputStyle}" oninput="_wsUpdateTotal()"></div>
            </div>

            <div style="${_wsLabelStyle}">Parts used from inventory</div>
            <div id="wc-parts-box" style="margin-bottom:14px;"><div style="padding:12px; color:#94a3b8; font-size:0.85rem;">Loading parts...</div></div>

            <div style="margin-bottom:14px;"><label style="${_wsLabelStyle}">Work Done (notes)</label>
                <textarea id="wc-notes" rows="3" placeholder="e.g. Engine oil + filter changed, front brake pads replaced" style="${_wsInputStyle} resize:vertical;">${_wsEsc(log.description || '')}</textarea></div>

            <div style="padding:12px 14px; background:#f0fdf4; border:1px solid #bbf7d0; border-radius:10px;">
                <div style="display:flex; justify-content:space-between; font-size:0.8rem; color:#166534;"><span>Parts from stock</span><span id="wc-stock-total">Rs. 0</span></div>
                <div style="display:flex; justify-content:space-between; align-items:center; margin-top:4px;">
                    <span style="font-weight:700; color:#166534;">Total Cost</span>
                    <span id="wc-total" style="font-weight:800; font-size:1.2rem; color:#166534;">Rs. 0</span>
                </div>
            </div>
            <div style="display:flex; justify-content:flex-end; gap:10px; margin-top:18px;">
                <button onclick="this.closest('.modal-overlay').remove()" class="glass-btn" style="padding:10px 20px; font-weight:700;">Cancel</button>
                <button onclick="submitWorkComplete('${_wsEsc(jobId)}')" class="glass-btn primary" style="padding:10px 24px; background:#10b981; border:none; color:#fff; font-weight:700;">Mark Work Completed</button>
            </div>
        </div>
    `, 700);
    _wsUpdateTotal();

    try {
        const res = await fetch('/api/maintenance/inventory/parts', { headers: authHeaders() });
        if (!res.ok) throw new Error(await _wsErrorText(res));
        _wcPartsAll = (await res.json()).items || [];
        // the stock will be re-priced at today's price when it is taken again
        _wcLines.forEach(l => { const p = _wcPartsAll.find(x => x.id === l.part_id); if (p) { l.unit_price = p.unit_price; l.unit = p.unit; } });
    } catch (e) {
        const box = document.getElementById('wc-parts-box');
        if (box) box.innerHTML = `<div style="padding:12px; color:#b91c1c; font-size:0.85rem;">${_wsEsc(e.message || 'Could not load inventory')}</div>`;
        return;
    }
    _wcRenderParts();
};

function _wcRenderParts() {
    const box = document.getElementById('wc-parts-box');
    if (!box) return;
    const options = _wcPartsAll
        .filter(p => (p.quantity + (_wcLines.find(l => l.part_id === p.id)?.prevQty || 0)) > 0)
        .map(p => `<option value="${p.id}">${_wsEsc(p.name)}${p.part_number ? ' (' + _wsEsc(p.part_number) + ')' : ''} - ${p.quantity} ${_wsEsc(p.unit)} @ ${_wsMoney(p.unit_price)}</option>`).join('');

    const picker = _wcPartsAll.length
        ? `<div style="display:flex; gap:8px; align-items:center;">
               <select id="wc-part-select" style="${_wsInputStyle} flex:1;"><option value="">Select a part...</option>${options}</select>
               <input id="wc-part-qty" type="number" min="0" step="any" value="1" style="${_wsInputStyle} width:90px;">
               <button type="button" onclick="_wcAddPart()" class="glass-btn" style="padding:9px 14px; font-weight:700; white-space:nowrap;">+ Add</button>
           </div>`
        : `<div style="padding:12px; border:1px dashed #cbd5e1; border-radius:10px; color:#64748b; font-size:0.82rem;">No parts in the inventory yet. Add parts in the <b>Inventory</b> tab, or type the cost in "Other Parts Cost".</div>`;

    const lines = _wcLines.length
        ? `<div style="margin-top:10px; border:1px solid #e2e8f0; border-radius:10px; overflow:hidden;">
               ${_wcLines.map((l, i) => `
                   <div style="display:grid; grid-template-columns:1fr 90px 100px 28px; gap:8px; align-items:center; padding:8px 10px; ${i ? 'border-top:1px solid #f1f5f9;' : ''}">
                       <div><div style="font-weight:700; font-size:0.85rem; color:#1e293b;">${_wsEsc(l.name)}</div>
                            <div style="font-size:0.7rem; color:#64748b;">${l.part_number ? _wsEsc(l.part_number) + ' &bull; ' : ''}max ${_wcMax(l)} ${_wsEsc(l.unit)} &bull; ${_wsMoney(l.unit_price)} each</div></div>
                       <input type="number" min="0" step="any" value="${l.quantity}" oninput="_wcSetQty(${i}, this.value)" style="${_wsInputStyle} padding:6px 8px;">
                       <div id="wc-line-total-${i}" style="text-align:right; font-weight:700; font-size:0.85rem;">${_wsMoney(l.quantity * l.unit_price)}</div>
                       <button type="button" onclick="_wcRemovePart(${i})" title="Remove" style="background:none; border:none; color:#ef4444; font-size:1.2rem; cursor:pointer;">&times;</button>
                   </div>`).join('')}
           </div>`
        : '';
    box.innerHTML = picker + lines;
    _wsUpdateTotal();
}

window._wcAddPart = function() {
    const id = parseInt(document.getElementById('wc-part-select')?.value, 10);
    const qty = parseFloat(document.getElementById('wc-part-qty')?.value);
    if (!id) { _wsNotify('Select a part first.', 'warning'); return; }
    if (!(qty > 0)) { _wsNotify('Quantity must be greater than 0.', 'warning'); return; }
    const part = _wcPartsAll.find(p => p.id === id);
    if (!part) return;
    let line = _wcLines.find(l => l.part_id === id);
    if (!line) {
        line = { part_id: id, name: part.name, part_number: part.part_number, unit: part.unit, quantity: 0, unit_price: part.unit_price, prevQty: 0 };
        _wcLines.push(line);
    }
    if (line.quantity + qty > _wcMax(line)) {
        _wsNotify(`Only ${_wcMax(line)} ${part.unit} of ${part.name} available.`, 'warning');
        if (!line.quantity) _wcLines = _wcLines.filter(l => l !== line);
        return;
    }
    line.quantity = Math.round((line.quantity + qty) * 1000) / 1000;
    _wcRenderParts();
};

window._wcSetQty = function(index, value) {
    const line = _wcLines[index];
    if (!line) return;
    line.quantity = parseFloat(value) || 0;
    const cell = document.getElementById(`wc-line-total-${index}`);
    if (cell) cell.textContent = _wsMoney(line.quantity * line.unit_price);
    _wsUpdateTotal();
};

window._wcRemovePart = function(index) {
    _wcLines.splice(index, 1);
    _wcRenderParts();
};

window._wsUpdateTotal = function() {
    const labour = parseFloat(document.getElementById('wc-labour')?.value) || 0;
    const other = parseFloat(document.getElementById('wc-parts')?.value) || 0;
    const stock = _wcLines.reduce((sum, l) => sum + (Number(l.quantity) || 0) * (Number(l.unit_price) || 0), 0);
    const stockEl = document.getElementById('wc-stock-total');
    if (stockEl) stockEl.textContent = _wsMoney(stock);
    const el = document.getElementById('wc-total');
    if (el) el.textContent = _wsMoney(labour + other + stock);
};

window.submitWorkComplete = async function(jobId) {
    const labour = parseFloat(document.getElementById('wc-labour')?.value) || 0;
    const other = parseFloat(document.getElementById('wc-parts')?.value) || 0;
    const notes = document.getElementById('wc-notes')?.value || '';
    if (labour < 0 || other < 0) { _wsNotify('Costs cannot be negative.', 'warning'); return; }
    const used = _wcLines.filter(l => Number(l.quantity) > 0);
    const tooMuch = used.find(l => l.quantity > _wcMax(l));
    if (tooMuch) { _wsNotify(`Only ${_wcMax(tooMuch)} ${tooMuch.unit} of ${tooMuch.name} available.`, 'warning'); return; }
    try {
        const res = await fetch(`/api/maintenance/workshop/jobs/${encodeURIComponent(jobId)}/mark-complete`, {
            method: 'POST',
            headers: _wsJsonHeaders(),
            body: JSON.stringify({
                labour_cost: labour, parts_cost: other, notes: notes,
                parts: used.map(l => ({ part_id: l.part_id, quantity: l.quantity }))
            })
        });
        if (res.ok) {
            const data = await res.json();
            _wsNotify(`Job ${jobId}: work completed. Driver can now do the post-inspection.`, 'success');
            (data.low_stock || []).forEach(p => _wsNotify(
                `${p.status === 'out' ? 'OUT OF STOCK' : 'Low stock'}: ${p.name} - ${p.quantity} ${p.unit} left (minimum ${p.min_level}).`, 'warning'));
            document.getElementById('work-complete-modal')?.remove();
            document.getElementById('workshop-job-modal')?.remove();
            loadWorkshopDashboard();
        } else {
            _wsNotify(await _wsErrorText(res), 'warning');
            if (res.status !== 400) {
                document.getElementById('work-complete-modal')?.remove();
                loadWorkshopDashboard(true);   // someone else may have changed this job: show the real state
            }
        }
    } catch (e) {
        console.error(e);
        _wsNotify('Network error. Is the backend running?', 'warning');
    }
};

// ==========================================
// PARTS INVENTORY TAB
// ==========================================
let _invParts = [];
const _invFilters = { q: '', low: false, inactive: false };
const INV_MOVE_LABELS = { initial: 'Opening stock', in: 'Stock in', out: 'Stock out', adjust: 'Stock count', job_use: 'Used on job', job_return: 'Returned from job' };
const INV_UNITS = ['pcs', 'set', 'L', 'kg', 'm', 'box'];

function _invBadge(status) {
    const map = { ok: ['#dcfce7', '#166534', 'OK'], low: ['#fef3c7', '#92400e', 'LOW'], out: ['#fee2e2', '#991b1b', 'OUT'] };
    const c = map[status] || map.ok;
    return `<span style="font-size:0.68rem; font-weight:800; padding:2px 8px; border-radius:8px; background:${c[0]}; color:${c[1]};">${c[2]}</span>`;
}

function _wsUpdateInventoryBadge(count) {
    const btn = document.querySelector('.workshop-tab-btn[data-wstab="inventory"]');
    if (!btn) return;
    btn.querySelector('.inv-badge')?.remove();
    const n = Number(count) || 0;
    if (n > 0) {
        const span = document.createElement('span');
        span.className = 'inv-badge';
        span.title = 'Parts that are low or out of stock';
        span.style.cssText = 'margin-left:6px; background:#ef4444; color:#fff; font-size:0.68rem; font-weight:800; padding:1px 7px; border-radius:10px;';
        span.textContent = String(n);
        btn.appendChild(span);
    }
}

async function renderInventoryTab(container) {
    container.innerHTML = `
        <div id="inv-summary" style="display:grid; grid-template-columns:repeat(auto-fit, minmax(160px, 1fr)); gap:12px; margin-bottom:14px;"></div>
        <div style="display:flex; flex-wrap:wrap; gap:8px; align-items:center; margin-bottom:12px;">
            <input id="inv-q" placeholder="Search part, number, supplier..." value="${_wsEsc(_invFilters.q)}" oninput="_invSetFilter('q', this.value)" style="padding:7px 10px; border:1px solid #cbd5e1; border-radius:8px; font-size:0.8rem; min-width:220px;">
            <label style="font-size:0.8rem; display:inline-flex; align-items:center; gap:6px;"><input type="checkbox" ${_invFilters.low ? 'checked' : ''} onchange="_invSetFilter('low', this.checked)"> Low / out of stock only</label>
            <label style="font-size:0.8rem; display:inline-flex; align-items:center; gap:6px;"><input type="checkbox" ${_invFilters.inactive ? 'checked' : ''} onchange="_invSetFilter('inactive', this.checked)"> Show deactivated</label>
            <span style="margin-left:auto;"></span>
            <button onclick="exportInventoryCsv()" class="glass-btn" style="padding:8px 14px; font-size:0.8rem; font-weight:700;">Export CSV</button>
            <button onclick="openPartForm()" class="glass-btn primary" style="padding:8px 16px; background:#6366f1; border:none; color:#fff; font-weight:700; font-size:0.8rem;">+ Add Part</button>
        </div>
        <div id="inv-content"><div class="premium-card" style="padding:40px; text-align:center; color:var(--text-dim);">Loading inventory...</div></div>`;
    await _invLoad();
}

async function _invLoad() {
    try {
        const res = await fetch('/api/maintenance/inventory/parts?include_inactive=true', { headers: authHeaders() });
        if (!res.ok) throw new Error(await _wsErrorText(res));
        const data = await res.json();
        _invParts = data.items || [];
        const alerts = _invParts.filter(p => p.is_active && (p.stock_status === 'low' || p.stock_status === 'out')).length;
        _wsUpdateInventoryBadge(alerts);
        _invRender(data.summary || {});
    } catch (e) {
        const box = document.getElementById('inv-content');
        if (box) box.innerHTML = `<div class="premium-card" style="padding:30px; text-align:center; color:#b91c1c;">${_wsEsc(e.message || 'Could not load inventory')}</div>`;
    }
}

function _invFilteredParts() {
    const q = _invFilters.q.trim().toLowerCase();
    return _invParts.filter(p => {
        if (!_invFilters.inactive && !p.is_active) return false;
        if (_invFilters.low && !(p.stock_status === 'low' || p.stock_status === 'out')) return false;
        if (q && !`${p.name} ${p.part_number} ${p.category} ${p.supplier}`.toLowerCase().includes(q)) return false;
        return true;
    });
}

window._invSetFilter = function(key, value) {
    _invFilters[key] = key === 'q' ? String(value || '') : !!value;
    _invRender();
};

function _invRender(summary) {
    const sumEl = document.getElementById('inv-summary');
    if (sumEl) {
        const active = _invParts.filter(p => p.is_active);
        const sm = summary && summary.total_parts !== undefined ? summary : {
            total_parts: active.length,
            low_stock: active.filter(p => p.stock_status === 'low').length,
            out_of_stock: active.filter(p => p.stock_status === 'out').length,
            stock_value: active.reduce((t, p) => t + p.stock_value, 0)
        };
        const cards = [
            ['Total Parts', sm.total_parts, '#3b82f6'],
            ['Low Stock', sm.low_stock, sm.low_stock ? '#f59e0b' : '#10b981'],
            ['Out of Stock', sm.out_of_stock, sm.out_of_stock ? '#ef4444' : '#10b981'],
            ['Stock Value', _wsMoney(sm.stock_value), '#8b5cf6']
        ];
        sumEl.innerHTML = cards.map(c => `
            <div class="premium-card" style="padding:14px; text-align:center;">
                <div style="font-size:0.72rem; color:var(--text-dim); text-transform:uppercase; font-weight:700;">${c[0]}</div>
                <div style="font-size:1.4rem; font-weight:800; color:${c[2]}; margin-top:4px;">${c[1]}</div>
            </div>`).join('');
    }

    const box = document.getElementById('inv-content');
    if (!box) return;
    const list = _invFilteredParts();
    if (!_invParts.length) {
        box.innerHTML = '<div class="premium-card" style="padding:40px; text-align:center; color:var(--text-dim);">No parts yet. Click <b>+ Add Part</b> to add your first one.</div>';
        return;
    }
    if (!list.length) {
        box.innerHTML = '<div class="premium-card" style="padding:40px; text-align:center; color:var(--text-dim);">No parts match the filters.</div>';
        return;
    }
    box.innerHTML = `
        <div class="premium-card" style="overflow-x:auto;">
            <table class="modern-table" style="width:100%;">
                <thead><tr>
                    <th>Part</th><th>Category</th><th>In Stock</th><th>Min</th><th>Unit Price</th><th>Stock Value</th><th>Supplier</th><th>Actions</th>
                </tr></thead>
                <tbody>
                    ${list.map(p => `
                        <tr style="${p.is_active ? '' : 'opacity:0.55;'}">
                            <td><div style="font-weight:700; color:#1e293b;">${_wsEsc(p.name)}${p.is_active ? '' : ' <span style="font-size:0.68rem; color:#991b1b; background:#fee2e2; padding:1px 7px; border-radius:8px;">Deactivated</span>'}</div>
                                <div style="font-size:0.72rem; color:#64748b;">${_wsEsc(p.part_number || 'No part number')}${p.location ? ' &bull; ' + _wsEsc(p.location) : ''}</div></td>
                            <td>${_wsEsc(p.category || '--')}</td>
                            <td style="white-space:nowrap;"><b>${p.quantity}</b> ${_wsEsc(p.unit)} ${_invBadge(p.stock_status)}</td>
                            <td>${p.min_level}</td>
                            <td>${_wsMoney(p.unit_price)}</td>
                            <td>${_wsMoney(p.stock_value)}</td>
                            <td>${_wsEsc(p.supplier || '--')}</td>
                            <td style="white-space:nowrap;">
                                ${p.is_active ? `
                                    <button onclick="openStockModal(${p.id}, 'in')" class="glass-btn" style="padding:5px 10px; font-size:0.72rem; font-weight:700; border:1px solid #10b981; color:#10b981; background:#fff;">+ Stock</button>
                                    <button onclick="openStockModal(${p.id}, 'out')" class="glass-btn" style="padding:5px 10px; font-size:0.72rem; font-weight:700;">Remove / Count</button>` : ''}
                                <button onclick="openPartHistory(${p.id})" class="glass-btn" style="padding:5px 10px; font-size:0.72rem; font-weight:700;">History</button>
                                <button onclick="openPartForm(${p.id})" class="glass-btn" style="padding:5px 10px; font-size:0.72rem; font-weight:700;">Edit</button>
                                ${p.is_active
                                    ? `<button onclick="deactivatePart(${p.id})" class="glass-btn" style="padding:5px 10px; font-size:0.72rem; font-weight:700; color:#ef4444; border:1px solid #fecaca; background:#fff;">Deactivate</button>`
                                    : `<button onclick="reactivatePart(${p.id})" class="glass-btn" style="padding:5px 10px; font-size:0.72rem; font-weight:700;">Reactivate</button>`}
                            </td>
                        </tr>`).join('')}
                </tbody>
            </table>
        </div>`;
}

// ---------- add / edit a part ----------
window.openPartForm = function(partId) {
    const p = partId ? _invParts.find(x => x.id === partId) : null;
    const cats = [...new Set(_invParts.map(x => x.category).filter(Boolean))].sort();
    _wsOverlay('part-form-modal', `
        ${_wsModalHeader(p ? 'Edit Part' : 'Add Part', p ? 'The quantity is changed with + Stock or Remove / Count, so every change is recorded.' : 'The opening quantity is recorded as the first stock entry.')}
        <div style="padding:22px 26px; overflow-y:auto;">
            <div style="display:grid; grid-template-columns:1fr 1fr; gap:14px;">
                <div style="grid-column:1 / -1;"><label style="${_wsLabelStyle}">Part Name *</label><input id="pf-name" value="${_wsEsc(p ? p.name : '')}" style="${_wsInputStyle}"></div>
                <div><label style="${_wsLabelStyle}">Part Number</label><input id="pf-number" value="${_wsEsc(p ? p.part_number : '')}" style="${_wsInputStyle}"></div>
                <div><label style="${_wsLabelStyle}">Category</label><input id="pf-category" list="pf-cat-list" value="${_wsEsc(p ? p.category : '')}" placeholder="Brakes, Engine, Tires..." style="${_wsInputStyle}">
                    <datalist id="pf-cat-list">${cats.map(c => `<option value="${_wsEsc(c)}">`).join('')}</datalist></div>
                <div><label style="${_wsLabelStyle}">Unit</label><input id="pf-unit" list="pf-unit-list" value="${_wsEsc(p ? p.unit : 'pcs')}" style="${_wsInputStyle}">
                    <datalist id="pf-unit-list">${INV_UNITS.map(u => `<option value="${u}">`).join('')}</datalist></div>
                <div><label style="${_wsLabelStyle}">${p ? 'Current Stock' : 'Opening Quantity'}</label>
                    ${p ? `<div style="padding:10px 12px; background:#f8fafc; border:1px solid #e2e8f0; border-radius:8px; font-weight:700;">${p.quantity} ${_wsEsc(p.unit)}</div>`
                        : `<input id="pf-quantity" type="number" min="0" step="any" value="0" style="${_wsInputStyle}">`}</div>
                <div><label style="${_wsLabelStyle}">Minimum Level (alert when stock reaches this)</label><input id="pf-min" type="number" min="0" step="any" value="${p ? p.min_level : 0}" style="${_wsInputStyle}"></div>
                <div><label style="${_wsLabelStyle}">Unit Price (PKR) *</label><input id="pf-price" type="number" min="0" step="any" value="${p ? p.unit_price : 0}" style="${_wsInputStyle}"></div>
                <div><label style="${_wsLabelStyle}">Supplier</label><input id="pf-supplier" value="${_wsEsc(p ? p.supplier : '')}" style="${_wsInputStyle}"></div>
                <div><label style="${_wsLabelStyle}">Shelf / Location</label><input id="pf-location" value="${_wsEsc(p ? p.location : '')}" style="${_wsInputStyle}"></div>
            </div>
            <div style="display:flex; justify-content:flex-end; gap:10px; margin-top:18px;">
                <button onclick="this.closest('.modal-overlay').remove()" class="glass-btn" style="padding:10px 20px; font-weight:700;">Cancel</button>
                <button onclick="savePart(${p ? p.id : 'null'})" class="glass-btn primary" style="padding:10px 24px; background:#6366f1; border:none; color:#fff; font-weight:700;">Save Part</button>
            </div>
        </div>
    `, 680);
};

window.savePart = async function(partId) {
    const name = document.getElementById('pf-name')?.value.trim();
    if (!name) { _wsNotify('Part name is required.', 'warning'); return; }
    const existing = partId ? _invParts.find(x => x.id === partId) : null;
    const payload = {
        name: name,
        part_number: document.getElementById('pf-number')?.value.trim() || null,
        category: document.getElementById('pf-category')?.value.trim() || null,
        unit: document.getElementById('pf-unit')?.value.trim() || 'pcs',
        quantity: partId ? 0 : (parseFloat(document.getElementById('pf-quantity')?.value) || 0),
        min_level: parseFloat(document.getElementById('pf-min')?.value) || 0,
        unit_price: parseFloat(document.getElementById('pf-price')?.value) || 0,
        supplier: document.getElementById('pf-supplier')?.value.trim() || null,
        location: document.getElementById('pf-location')?.value.trim() || null,
        is_active: existing ? existing.is_active : true
    };
    try {
        const res = await fetch(partId ? `/api/maintenance/inventory/parts/${partId}` : '/api/maintenance/inventory/parts', {
            method: partId ? 'PUT' : 'POST',
            headers: _wsJsonHeaders(),
            body: JSON.stringify(payload)
        });
        if (res.ok) {
            const data = await res.json();
            _wsNotify(data.message || 'Saved.', 'success');
            document.getElementById('part-form-modal')?.remove();
            await _invLoad();
        } else {
            _wsNotify(await _wsErrorText(res), 'warning');
        }
    } catch (e) {
        console.error(e);
        _wsNotify('Network error. Is the backend running?', 'warning');
    }
};

window.deactivatePart = async function(partId) {
    if (!confirm('Deactivate this part? It will disappear from the Work Completed form. History stays.')) return;
    try {
        const res = await fetch(`/api/maintenance/inventory/parts/${partId}`, { method: 'DELETE', headers: authHeaders() });
        if (res.ok) { _wsNotify('Part deactivated.', 'success'); await _invLoad(); }
        else _wsNotify(await _wsErrorText(res), 'warning');
    } catch (e) { console.error(e); _wsNotify('Network error. Is the backend running?', 'warning'); }
};

window.reactivatePart = async function(partId) {
    const p = _invParts.find(x => x.id === partId);
    if (!p) return;
    try {
        const res = await fetch(`/api/maintenance/inventory/parts/${partId}`, {
            method: 'PUT',
            headers: _wsJsonHeaders(),
            body: JSON.stringify({ name: p.name, part_number: p.part_number || null, category: p.category || null, unit: p.unit,
                                   min_level: p.min_level, unit_price: p.unit_price, supplier: p.supplier || null,
                                   location: p.location || null, is_active: true })
        });
        if (res.ok) { _wsNotify('Part reactivated.', 'success'); await _invLoad(); }
        else _wsNotify(await _wsErrorText(res), 'warning');
    } catch (e) { console.error(e); _wsNotify('Network error. Is the backend running?', 'warning'); }
};

// ---------- stock in / out / count ----------
window.openStockModal = function(partId, movement) {
    const p = _invParts.find(x => x.id === partId);
    if (!p) return;
    _wsOverlay('stock-move-modal', `
        ${_wsModalHeader(_wsEsc(p.name), `Current stock: <b>${p.quantity} ${_wsEsc(p.unit)}</b>${p.part_number ? ' &bull; ' + _wsEsc(p.part_number) : ''}`)}
        <div style="padding:22px 26px;">
            <div style="margin-bottom:14px;"><label style="${_wsLabelStyle}">What happened?</label>
                <select id="sm-type" onchange="_invStockTypeChanged()" style="${_wsInputStyle}">
                    <option value="in" ${movement === 'in' ? 'selected' : ''}>Stock in (received / purchased)</option>
                    <option value="out" ${movement === 'out' ? 'selected' : ''}>Stock out (damaged, lost, returned to supplier)</option>
                    <option value="adjust">Stock count (set the real quantity)</option>
                </select></div>
            <div style="display:grid; grid-template-columns:1fr 1fr; gap:14px; margin-bottom:14px;">
                <div><label id="sm-qty-label" style="${_wsLabelStyle}">Quantity</label><input id="sm-qty" type="number" min="0" step="any" style="${_wsInputStyle}"></div>
                <div id="sm-price-box"><label style="${_wsLabelStyle}">New Unit Price (PKR, optional)</label><input id="sm-price" type="number" min="0" step="any" placeholder="${p.unit_price}" style="${_wsInputStyle}"></div>
            </div>
            <div><label id="sm-note-label" style="${_wsLabelStyle}">Note</label><input id="sm-note" placeholder="e.g. Purchase invoice 1042" style="${_wsInputStyle}"></div>
            <div style="display:flex; justify-content:flex-end; gap:10px; margin-top:18px;">
                <button onclick="this.closest('.modal-overlay').remove()" class="glass-btn" style="padding:10px 20px; font-weight:700;">Cancel</button>
                <button onclick="submitStockMove(${p.id})" class="glass-btn primary" style="padding:10px 24px; background:#6366f1; border:none; color:#fff; font-weight:700;">Save</button>
            </div>
        </div>
    `, 560);
    _invStockTypeChanged();
};

window._invStockTypeChanged = function() {
    const type = document.getElementById('sm-type')?.value;
    const label = document.getElementById('sm-qty-label');
    const price = document.getElementById('sm-price-box');
    const noteLabel = document.getElementById('sm-note-label');
    if (label) label.textContent = type === 'adjust' ? 'Counted quantity (total now on the shelf)' : (type === 'out' ? 'Quantity removed' : 'Quantity received');
    if (price) price.style.display = type === 'in' ? '' : 'none';
    if (noteLabel) noteLabel.textContent = type === 'in' ? 'Note (optional)' : 'Reason * (required)';
};

window.submitStockMove = async function(partId) {
    const movement = document.getElementById('sm-type')?.value;
    const quantity = parseFloat(document.getElementById('sm-qty')?.value);
    const priceRaw = document.getElementById('sm-price')?.value;
    const note = document.getElementById('sm-note')?.value.trim() || null;
    if (isNaN(quantity) || quantity < 0 || (movement !== 'adjust' && quantity <= 0)) { _wsNotify('Please enter a valid quantity.', 'warning'); return; }
    if (movement !== 'in' && (!note || note.length < 3)) { _wsNotify('Please write a short reason.', 'warning'); return; }
    try {
        const res = await fetch(`/api/maintenance/inventory/parts/${partId}/stock`, {
            method: 'POST',
            headers: _wsJsonHeaders(),
            body: JSON.stringify({ movement: movement, quantity: quantity, note: note,
                                   unit_price: (movement === 'in' && priceRaw !== '' && priceRaw !== undefined) ? parseFloat(priceRaw) : null })
        });
        if (res.ok) {
            const data = await res.json();
            _wsNotify(data.message || 'Stock updated.', 'success');
            document.getElementById('stock-move-modal')?.remove();
            await _invLoad();
        } else {
            _wsNotify(await _wsErrorText(res), 'warning');
        }
    } catch (e) {
        console.error(e);
        _wsNotify('Network error. Is the backend running?', 'warning');
    }
};

// ---------- history of one part ----------
window.openPartHistory = async function(partId) {
    const p = _invParts.find(x => x.id === partId);
    _wsOverlay('part-history-modal', `
        ${_wsModalHeader('Stock History', p ? _wsEsc(p.name) + ' &bull; now ' + p.quantity + ' ' + _wsEsc(p.unit) : '')}
        <div id="ph-body" style="padding:18px 26px; overflow-y:auto;"><div style="color:#94a3b8;">Loading...</div></div>
    `, 820);
    const body = document.getElementById('ph-body');
    try {
        const res = await fetch(`/api/maintenance/inventory/parts/${partId}/movements`, { headers: authHeaders() });
        if (!res.ok) throw new Error(await _wsErrorText(res));
        const items = (await res.json()).items || [];
        if (!items.length) { body.innerHTML = '<div style="padding:20px; text-align:center; color:#64748b;">No stock changes recorded yet.</div>'; return; }
        body.innerHTML = `
            <table class="modern-table" style="width:100%;">
                <thead><tr><th>When</th><th>What</th><th>Change</th><th>Balance</th><th>Job</th><th>Note</th><th>By</th></tr></thead>
                <tbody>${items.map(m => {
                    const up = m.quantity > 0;
                    return `<tr>
                        <td style="white-space:nowrap;">${m.created_at ? new Date(m.created_at).toLocaleString() : '--'}</td>
                        <td>${_wsEsc(INV_MOVE_LABELS[m.movement] || m.movement)}</td>
                        <td style="font-weight:800; color:${up ? '#16a34a' : '#dc2626'};">${up ? '+' : ''}${m.quantity}</td>
                        <td>${m.balance_after}</td>
                        <td>${_wsEsc(m.work_order_label || '--')}</td>
                        <td>${_wsEsc(m.note || '')}</td>
                        <td>${_wsEsc(m.changed_by || '')}</td>
                    </tr>`;
                }).join('')}</tbody>
            </table>`;
    } catch (e) {
        body.innerHTML = `<div style="color:#b91c1c;">${_wsEsc(e.message)}</div>`;
    }
};

// ---------- export ----------
window.exportInventoryCsv = function() {
    const rows = _invFilteredParts();
    const header = ['Name', 'Part number', 'Category', 'Unit', 'Quantity', 'Min level', 'Unit price', 'Stock value', 'Supplier', 'Location', 'Status', 'Active'];
    const esc = v => '"' + String(v === null || v === undefined ? '' : v).replace(/"/g, '""') + '"';
    const lines = [header].concat(rows.map(p => [p.name, p.part_number, p.category, p.unit, p.quantity, p.min_level,
        p.unit_price, p.stock_value, p.supplier, p.location, p.stock_status, p.is_active ? 'yes' : 'no']));
    const csv = '\ufeff' + lines.map(r => r.map(esc).join(',')).join('\r\n');
    const blob = new Blob([csv], { type: 'text/csv;charset=utf-8;' });
    const a = document.createElement('a');
    a.href = URL.createObjectURL(blob);
    a.download = 'parts-inventory.csv';
    document.body.appendChild(a);
    a.click();
    a.remove();
    setTimeout(() => URL.revokeObjectURL(a.href), 1000);
};

// ==========================================
// MANAGE WORKSHOPS
// ==========================================
window.openManageWorkshopsModal = async function() {
    _wsOverlay('manage-ws-modal', `
        ${_wsModalHeader('Manage Workshops', 'Add your real workshops with GPS location so the system can suggest the nearest one.')}
        <div style="padding:22px 26px; overflow-y:auto;">
            <div style="display:flex; justify-content:flex-end; margin-bottom:12px;">
                <button onclick="openWorkshopForm()" class="glass-btn primary" style="padding:8px 16px; background:#6366f1; border:none; color:#fff; font-weight:700; font-size:0.8rem;">+ Add Workshop</button>
            </div>
            <div id="manage-ws-list"><div style="padding:14px; color:#94a3b8;">Loading...</div></div>
        </div>
    `, 820);
    await _wsReloadManageList();
};

async function _wsReloadManageList() {
    const box = document.getElementById('manage-ws-list');
    if (!box) return;
    try {
        const res = await fetch('/api/maintenance/workshops?include_inactive=true', { headers: authHeaders() });
        if (!res.ok) throw new Error(await _wsErrorText(res));
        const data = await res.json();
        _workshopsCache = data.items || [];
    } catch (e) {
        box.innerHTML = `<div style="padding:14px; color:#b91c1c;">${_wsEsc(e.message)}</div>`;
        return;
    }

    if (!_workshopsCache.length) {
        box.innerHTML = '<div style="padding:30px; text-align:center; color:#64748b; border:1px dashed #cbd5e1; border-radius:12px;">No workshops yet. Click <b>+ Add Workshop</b> to add your first one.</div>';
        return;
    }

    box.innerHTML = _workshopsCache.map(w => {
        const hasGps = w.latitude !== null && w.latitude !== undefined && w.longitude !== null && w.longitude !== undefined;
        const gps = hasGps
            ? `<a href="https://www.google.com/maps?q=${w.latitude},${w.longitude}" target="_blank" rel="noopener" style="color:#0f766e; font-weight:600;">${Number(w.latitude).toFixed(5)}, ${Number(w.longitude).toFixed(5)}</a>`
            : '<span style="color:#b45309; font-weight:700;">No GPS location (cannot be suggested by distance)</span>';
        return `
            <div style="display:flex; justify-content:space-between; gap:12px; padding:14px 16px; border:1px solid #e2e8f0; border-radius:12px; margin-bottom:10px; ${w.is_active ? '' : 'opacity:0.55; background:#f8fafc;'}">
                <div>
                    <div style="font-weight:800; color:#1e293b;">${_wsEsc(w.name)} ${w.is_active ? '' : '<span style="font-size:0.7rem; color:#991b1b; background:#fee2e2; padding:2px 8px; border-radius:8px;">Deactivated</span>'} ${w.source === 'map' ? '<span style="font-size:0.7rem; color:#92400e; background:#fef3c7; padding:2px 8px; border-radius:8px;">Added from map - please verify</span>' : ''}</div>
                    <div style="font-size:0.8rem; color:#64748b; margin-top:2px;">${_wsEsc(w.address || 'No address')}${w.phone ? ' &bull; ' + _wsEsc(w.phone) : ''}</div>
                    <div style="font-size:0.78rem; color:#475569; margin-top:4px;">${gps}</div>
                    <div style="font-size:0.78rem; color:#475569; margin-top:4px;">Load ${w.active_jobs}/${w.capacity} &bull; ${w.specialties.length ? _wsEsc(w.specialties.join(', ')) : 'No specialties listed'}</div>
                </div>
                <div style="display:flex; flex-direction:column; gap:6px; white-space:nowrap;">
                    <button onclick="openWorkshopForm(${w.id})" class="glass-btn" style="padding:6px 12px; font-size:0.75rem; font-weight:700;">Edit</button>
                    ${w.is_active ? `<button onclick="deactivateWorkshop(${w.id})" class="glass-btn" style="padding:6px 12px; font-size:0.75rem; font-weight:700; color:#ef4444; border:1px solid #fecaca; background:#fff;">Deactivate</button>` : ''}
                </div>
            </div>`;
    }).join('');
}

window.openWorkshopForm = function(workshopId) {
    const w = workshopId ? _workshopsCache.find(x => x.id === workshopId) : null;
    const hasGps = w && w.latitude !== null && w.latitude !== undefined && w.longitude !== null && w.longitude !== undefined;
    const coords = hasGps ? `${w.latitude}, ${w.longitude}` : '';
    const specs = (w && w.specialties) ? w.specialties : [];
    const specBoxes = WS_SPECIALTIES.map(s => `
        <label style="display:inline-flex; align-items:center; gap:6px; margin:0 14px 8px 0; font-size:0.85rem;">
            <input type="checkbox" class="wsf-spec" value="${_wsEsc(s)}" ${specs.map(x => String(x).toLowerCase()).includes(s.toLowerCase()) ? 'checked' : ''}> ${_wsEsc(s)}
        </label>`).join('');

    _wsOverlay('workshop-form-modal', `
        ${_wsModalHeader(w ? 'Edit Workshop' : 'Add Workshop', '')}
        <div style="padding:22px 26px; overflow-y:auto;">
            <div style="display:grid; grid-template-columns:1fr 1fr; gap:14px; margin-bottom:14px;">
                <div><label style="${_wsLabelStyle}">Workshop Name *</label><input id="wsf-name" value="${_wsEsc(w ? w.name : '')}" style="${_wsInputStyle}"></div>
                <div><label style="${_wsLabelStyle}">Phone</label><input id="wsf-phone" value="${_wsEsc(w ? w.phone : '')}" style="${_wsInputStyle}"></div>
                <div style="grid-column:1 / -1;"><label style="${_wsLabelStyle}">Address</label><input id="wsf-address" value="${_wsEsc(w ? w.address : '')}" style="${_wsInputStyle}"></div>
                <div style="grid-column:1 / -1;">
                    <label style="${_wsLabelStyle}">GPS Coordinates * (paste from Google Maps)</label>
                    <input id="wsf-coords" value="${_wsEsc(coords)}" placeholder="24.8607, 67.0011" style="${_wsInputStyle}">
                    <div style="font-size:0.75rem; color:#64748b; margin-top:6px;">Google Maps mein workshop par <b>right-click</b> karo, sab se upar wale numbers par click karke copy karo (jaise 24.8607, 67.0011), phir yahan paste karo.</div>
                </div>
                <div><label style="${_wsLabelStyle}">Capacity (max jobs at once)</label><input id="wsf-capacity" type="number" min="1" value="${w ? w.capacity : 5}" style="${_wsInputStyle}"></div>
            </div>
            <div style="${_wsLabelStyle}">Specialties</div>
            <div style="margin-bottom:6px;">${specBoxes}</div>
            <div style="display:flex; justify-content:flex-end; gap:10px; margin-top:18px;">
                <button onclick="this.closest('.modal-overlay').remove()" class="glass-btn" style="padding:10px 20px; font-weight:700;">Cancel</button>
                <button onclick="saveWorkshop(${w ? w.id : 'null'})" class="glass-btn primary" style="padding:10px 24px; background:#6366f1; border:none; color:#fff; font-weight:700;">Save Workshop</button>
            </div>
        </div>
    `, 680);
};

function _wsParseCoords(text) {
    const m = String(text || '').match(/(-?\d+(?:\.\d+)?)\s*[,\s]\s*(-?\d+(?:\.\d+)?)/);
    if (!m) return null;
    const lat = parseFloat(m[1]);
    const lon = parseFloat(m[2]);
    if (isNaN(lat) || isNaN(lon) || lat < -90 || lat > 90 || lon < -180 || lon > 180) return null;
    return { lat, lon };
}

window.saveWorkshop = async function(workshopId) {
    const name = document.getElementById('wsf-name')?.value.trim();
    if (!name) { _wsNotify('Workshop name is required.', 'warning'); return; }
    const coords = _wsParseCoords(document.getElementById('wsf-coords')?.value);
    if (!coords) { _wsNotify('Please paste valid coordinates, e.g. 24.8607, 67.0011', 'warning'); return; }

    const payload = {
        name: name,
        address: document.getElementById('wsf-address')?.value.trim() || null,
        phone: document.getElementById('wsf-phone')?.value.trim() || null,
        latitude: coords.lat,
        longitude: coords.lon,
        capacity: parseInt(document.getElementById('wsf-capacity')?.value, 10) || 5,
        specialties: Array.from(document.querySelectorAll('.wsf-spec:checked')).map(c => c.value),
        is_active: true
    };

    try {
        const res = await fetch(workshopId ? `/api/maintenance/workshops/${workshopId}` : '/api/maintenance/workshops', {
            method: workshopId ? 'PUT' : 'POST',
            headers: _wsJsonHeaders(),
            body: JSON.stringify(payload)
        });
        if (res.ok) {
            _wsNotify(workshopId ? 'Workshop updated.' : 'Workshop added.', 'success');
            document.getElementById('workshop-form-modal')?.remove();
            await _wsReloadManageList();
        } else {
            _wsNotify(await _wsErrorText(res), 'warning');
        }
    } catch (e) {
        console.error(e);
        _wsNotify('Network error. Is the backend running?', 'warning');
    }
};

window.deactivateWorkshop = async function(workshopId) {
    if (!confirm('Deactivate this workshop? It will no longer be suggested for new jobs. Old jobs keep their history.')) return;
    try {
        const res = await fetch(`/api/maintenance/workshops/${workshopId}`, { method: 'DELETE', headers: authHeaders() });
        if (res.ok) {
            _wsNotify('Workshop deactivated.', 'success');
            await _wsReloadManageList();
        } else {
            _wsNotify(await _wsErrorText(res), 'warning');
        }
    } catch (e) {
        console.error(e);
        _wsNotify('Network error. Is the backend running?', 'warning');
    }
};

// ==========================================
// JOB DETAILS MODAL
// ==========================================
window.openWorkshopJobDetails = function(jobId) {
    const job = _workshopJobsCache.find(j => j.id === jobId);
    if (!job) return;

    document.getElementById('workshop-job-modal')?.remove();

    const modal = document.createElement('div');
    modal.className = 'modal-overlay active';
    modal.id = 'workshop-job-modal';
    modal.style.cssText = 'position:fixed;inset:0;background:rgba(0,0,0,0.6);z-index:10005;display:flex;align-items:center;justify-content:center;backdrop-filter:blur(4px);';

    const timeline = Array.isArray(job.timeline) ? job.timeline : [];
    const timelineHtml = timeline.map((t, index) => `
        <div style="display:flex; gap:12px; position:relative;">
            <div style="display:flex; flex-direction:column; align-items:center;">
                <div style="width:20px; height:20px; border-radius:50%; background:${t.done ? 'var(--brand-success)' : 'var(--border-light)'}; border:3px solid ${t.done ? 'rgba(16,185,129,0.2)' : 'transparent'}; display:flex; align-items:center; justify-content:center; z-index:2;"></div>
                ${index !== timeline.length - 1 ? `<div style="width:2px; height:100%; background:${t.done ? 'var(--brand-success)' : 'var(--border-light)'}; position:absolute; top:20px; bottom:-20px;"></div>` : ''}
            </div>
            <div style="padding-bottom:24px;">
                <div style="font-weight:700; font-size:0.85rem; color:${t.done ? 'var(--text-primary)' : 'var(--text-dim)'};">${_wsEsc(t.step)}</div>
                <div style="font-size:0.75rem; color:var(--text-dim); margin-top:2px;">${_wsEsc(t.time)}</div>
            </div>
        </div>
    `).join('');

    const pre = (job.inspection && job.inspection.pre) || { odometer: 0, issues: 'Not submitted yet' };
    const post = job.inspection ? job.inspection.post : null;
    const postPassed = post ? (post.pass_status === true) : false;

    const postHtml = post ? `
        <div style="font-size:0.85rem; font-weight:600; color:#1e293b; margin-top:4px;">Odometer: ${_wsEsc(post.odometer)} km</div>
        <div style="font-size:0.8rem; color:${postPassed ? '#10b981' : '#ef4444'}; font-weight:700; margin-top:4px;">${postPassed ? 'PASSED' : 'FAILED'}</div>
        ${post.notes ? `<div style="font-size:0.8rem; color:#64748b; margin-top:4px;">"${_wsEsc(post.notes)}"</div>` : ''}
    ` : '<div style="font-size:0.8rem; color:#94a3b8; margin-top:8px;">Pending...</div>';

    const wsInfo = job.workshop_id
        ? `${_wsEsc(job.workshop)}${job.workshop_address ? ' (' + _wsEsc(job.workshop_address) + ')' : ''}${job.workshop_phone ? ' &bull; ' + _wsEsc(job.workshop_phone) : ''}`
        : '<span style="color:#b45309; font-weight:700;">Workshop not assigned yet</span>';

    let actionHtml = '';
    if (job.status === 'Pending' && !job.workshop_id) {
        actionHtml = `
            <div style="border-top:1px solid #e2e8f0; padding-top:20px; display:flex; gap:12px; justify-content:flex-end; align-items:center;">
                <span style="font-size:0.8rem; color:#64748b; margin-right:auto;">Choose a workshop so the driver knows where to go.</span>
                ${(!job.driver || job.driver === 'Unassigned') ? `<button onclick="openAssignTechModal('${_wsEsc(job.id)}')" class="glass-btn" style="padding:10px 18px; border:1px solid #8b5cf6; color:#6d28d9; font-weight:700;">${(!job.technician || job.technician === 'Unassigned') ? 'Assign Technician' : 'Tech: ' + _wsEsc(job.technician)}</button><button onclick="openAssignDriverModal('${_wsEsc(job.id)}')" class="glass-btn" style="padding:10px 20px; border:1px solid #3b82f6; color:#1d4ed8; font-weight:700;">Assign Driver</button>` : `<button onclick="openAssignDriverModal('${_wsEsc(job.id)}')" class="glass-btn" style="padding:10px 18px; font-weight:700;">Change Driver</button>`}<button onclick="openAssignWorkshopModal('${_wsEsc(job.id)}')" class="glass-btn primary" style="padding:10px 24px; background:#f59e0b; border:none; color:#fff; font-weight:700;">Assign Workshop</button>
            </div>`;
    } else if (job.status === 'Pending') {
        actionHtml = `
            <div style="border-top:1px solid #e2e8f0; padding-top:20px; display:flex; gap:12px; justify-content:flex-end; align-items:center;">
                <span style="font-size:0.8rem; color:#64748b; margin-right:auto;">Waiting for the driver to do the pre-inspection.</span>
                ${(!job.driver || job.driver === 'Unassigned') ? `<button onclick="openAssignDriverModal('${_wsEsc(job.id)}')" class="glass-btn" style="padding:10px 20px; border:1px solid #3b82f6; color:#1d4ed8; font-weight:700;">Assign Driver</button>` : `<button onclick="openAssignDriverModal('${_wsEsc(job.id)}')" class="glass-btn" style="padding:10px 18px; font-weight:700;">Change Driver</button>`}<button onclick="openAssignWorkshopModal('${_wsEsc(job.id)}')" class="glass-btn" style="padding:10px 20px; font-weight:700;">Change Workshop</button>
            </div>`;
    } else if (job.status === 'In Progress') {
        actionHtml = `
            <div style="border-top:1px solid #e2e8f0; padding-top:20px; display:flex; gap:12px; justify-content:flex-end; align-items:center;">
                <span style="font-size:0.8rem; color:#64748b; margin-right:auto;">Repair finished? Enter the costs and tell the driver to collect the vehicle.</span>
                <button onclick="openWorkCompleteModal('${_wsEsc(job.id)}')" class="glass-btn primary" style="padding:10px 24px; background:#10b981; border:none; color:#fff; font-weight:700;">Work Completed</button>
            </div>`;
    } else if (job.status === 'Ready for Pickup') {
        actionHtml = `<div style="border-top:1px solid #e2e8f0; padding-top:16px; font-size:0.85rem; color:#00695c; font-weight:600;">Waiting for the driver to do the post-inspection.</div>`;
    } else if (job.status === 'Awaiting Approval') {
        actionHtml = `
            <div style="border-top:1px solid #e2e8f0; padding-top:20px; display:flex; gap:12px; justify-content:flex-end;">
                <button onclick="rejectWorkshopJob('${_wsEsc(job.id)}')" class="glass-btn" style="padding:10px 20px; border:1px solid #ef4444; color:#ef4444; font-weight:700; background:#fff;">Reject</button>
                <button onclick="approveWorkshopJob('${_wsEsc(job.id)}')" class="glass-btn primary" style="padding:10px 24px; background:#10b981; border:none; color:#fff; font-weight:700;">Approve &amp; Close Job</button>
            </div>`;
    }

    const workLog = job.workLog;
    const workLogHtml = workLog ? `
        <div style="display:flex; gap:8px; flex-wrap:wrap; margin-bottom:12px;">
            ${(workLog.parts || []).map(p => `<span style="background:#fff; border:1px solid #e2e8f0; padding:4px 10px; border-radius:6px; font-size:0.75rem; font-weight:600;">${_wsEsc(p)}</span>`).join('')}
            <span style="background:#ecfdf5; border:1px solid #a7f3d0; color:#065f46; padding:4px 10px; border-radius:6px; font-size:0.75rem; font-weight:800;">Total: ${_wsMoney(job.cost)}</span>
        </div>
        <div style="font-size:0.85rem; color:#475569;">${_wsEsc(workLog.description || 'No notes entered.')}</div>
    ` : '<div style="font-size:0.8rem; color:#94a3b8;">Work log and costs will appear after the workshop completes the work.</div>';

    modal.innerHTML = `
        <div class="premium-card" style="width:900px; max-width:95vw; max-height:90vh; padding:0; background:#fff; border-radius:16px; display:flex; flex-direction:column; overflow:hidden;">
            <div style="padding:20px 28px; border-bottom:1px solid #f1f5f9; display:flex; justify-content:space-between; align-items:center; background:#f8fafc;">
                <div>
                    <h3 style="margin:0; font-size:1.3rem; font-weight:800; color:#1e293b;">Workshop Job: <span style="color:#6366f1;">${_wsEsc(job.id)}</span></h3>
                    <p style="margin:4px 0 0; color:#64748b; font-size:0.85rem;">${_wsEsc(job.vehicle)} &bull; Driver: ${_wsEsc(job.driver)} &bull; ${_wsEsc(job.type || '')}</p>
                    <p style="margin:4px 0 0; color:#475569; font-size:0.82rem;">Workshop: ${wsInfo}</p>
                    ${(job.status === 'In Progress' && job.reject_reason) ? `<p style="margin:8px 0 0; padding:8px 10px; background:#fef2f2; border:1px solid #fecaca; border-radius:8px; color:#991b1b; font-size:0.8rem;"><b>Sent back:</b> ${_wsEsc(job.reject_reason)}</p>` : ''}
                </div>
                <div style="display:flex; align-items:center; gap:12px;">
                    ${_wsStatusBadge(job.status, true)}
                    <button onclick="this.closest('.modal-overlay').remove()" style="background:none; border:none; font-size:1.6rem; cursor:pointer; color:#94a3b8;">&times;</button>
                </div>
            </div>

            <div style="padding:24px 28px; overflow-y:auto; display:grid; grid-template-columns:1fr 1.5fr; gap:32px;">
                <div>
                    <h4 style="font-size:0.9rem; font-weight:800; text-transform:uppercase; color:#64748b; letter-spacing:0.5px; margin-bottom:20px;">Workflow Timeline</h4>
                    <div>${timelineHtml}</div>
                </div>
                <div style="display:flex; flex-direction:column; gap:20px;">
                    <div style="background:#f8fafc; border-radius:12px; padding:20px; border:1px solid #e2e8f0;">
                        <h4 style="font-size:0.9rem; font-weight:800; color:#1e293b; margin-bottom:12px; display:flex; align-items:center; gap:8px;">
                            <i data-lucide="clipboard-check" style="color:#3b82f6; width:18px;"></i> Inspection Records
                        </h4>
                        <div style="display:grid; grid-template-columns:1fr 1fr; gap:16px;">
                            <div>
                                <div style="font-size:0.7rem; color:#94a3b8; font-weight:700; text-transform:uppercase;">Pre-Inspection (Driver)</div>
                                <div style="font-size:0.85rem; font-weight:600; color:#1e293b; margin-top:4px;">Odometer: ${_wsEsc(pre.odometer)} km</div>
                                <div style="font-size:0.8rem; color:#64748b; margin-top:4px;">"${_wsEsc(pre.issues)}"</div>
                            </div>
                            <div>
                                <div style="font-size:0.7rem; color:#94a3b8; font-weight:700; text-transform:uppercase;">Post-Inspection (Driver)</div>
                                ${postHtml}
                            </div>
                        </div>
                    </div>

                    <div style="background:#f8fafc; border-radius:12px; padding:20px; border:1px solid #e2e8f0;">
                        <h4 style="font-size:0.9rem; font-weight:800; color:#1e293b; margin-bottom:12px; display:flex; align-items:center; gap:8px;">
                            <i data-lucide="wrench" style="color:#f59e0b; width:18px;"></i> Workshop Work Log &amp; Cost
                        </h4>
                        ${workLogHtml}
                    </div>

                    ${actionHtml}
                </div>
            </div>
        </div>
    `;

    document.body.appendChild(modal);
    safeCreateIcons();
};

// ==========================================
// APPROVE / REJECT (show the backend's error message if refused)
// ==========================================
async function _wsPostAction(jobId, action, okMsg, okKind) {
    try {
        const res = await fetch(`/api/maintenance/workshop/jobs/${encodeURIComponent(jobId)}/${action}`, {
            method: 'POST',
            headers: authHeaders()
        });
        if (res.ok) {
            _wsNotify(okMsg, okKind || 'success');
            document.getElementById('workshop-job-modal')?.remove();
            loadWorkshopDashboard();
        } else {
            _wsNotify(await _wsErrorText(res), 'warning');
            loadWorkshopDashboard(true);   // card snaps back to its real column
        }
    } catch (e) {
        console.error(e);
        _wsNotify('Network error. Is the backend running?', 'warning');
    }
}

window.approveWorkshopJob = function(jobId) {
    return _wsPostAction(jobId, 'approve', `Job ${jobId} Approved!`, 'success');
};

// Reject asks for a reason first (shown to the workshop team and to the driver).
window.rejectWorkshopJob = function(jobId) {
    const job = _workshopJobsCache.find(j => j.id === jobId);
    _wsOverlay('reject-modal', `
        ${_wsModalHeader('Reject &amp; Send Back to Workshop', _wsEsc(jobId) + (job ? ' &bull; ' + _wsEsc(job.vehicle) : ''))}
        <div style="padding:22px 26px;">
            <label style="${_wsLabelStyle}">Reason * (the driver and the workshop will see this)</label>
            <textarea id="rj-reason" rows="4" placeholder="e.g. Brake still makes noise, please re-check the front pads" style="${_wsInputStyle} resize:vertical;"></textarea>
            <div style="display:flex; justify-content:flex-end; gap:10px; margin-top:18px;">
                <button onclick="this.closest('.modal-overlay').remove()" class="glass-btn" style="padding:10px 20px; font-weight:700;">Cancel</button>
                <button onclick="submitReject('${_wsEsc(jobId)}')" class="glass-btn primary" style="padding:10px 24px; background:#ef4444; border:none; color:#fff; font-weight:700;">Reject Job</button>
            </div>
        </div>
    `, 520);
};

window.submitReject = async function(jobId) {
    const reason = (document.getElementById('rj-reason')?.value || '').trim();
    if (reason.length < 3) { _wsNotify('Please write a reason.', 'warning'); return; }
    try {
        const res = await fetch(`/api/maintenance/workshop/jobs/${encodeURIComponent(jobId)}/reject`, {
            method: 'POST',
            headers: _wsJsonHeaders(),
            body: JSON.stringify({ reason: reason })
        });
        document.getElementById('reject-modal')?.remove();
        if (res.ok) {
            _wsNotify(`Job ${jobId} rejected and sent back to workshop.`, 'warning');
            document.getElementById('workshop-job-modal')?.remove();
            loadWorkshopDashboard();
        } else {
            _wsNotify(await _wsErrorText(res), 'warning');
            loadWorkshopDashboard(true);
        }
    } catch (e) {
        console.error(e);
        _wsNotify('Network error. Is the backend running?', 'warning');
    }
};

// Kept for older buttons/pages: opens the cost form instead of completing blindly.
window.markWorkshopJobComplete = function(jobId) {
    return window.openWorkCompleteModal(jobId);
};

// Helper
function safeCreateIcons() {
    if (typeof lucide !== 'undefined') lucide.createIcons();
}

window.initWorkshop = initWorkshop;
window.switchWorkshopTab = switchWorkshopTab;

window.openAssignDriverModal = async function(jobId) {
  const job = _workshopJobsCache.find(j => j.id === jobId);
  _wsOverlay('assign-drv-modal', `${_wsModalHeader('Assign Driver', _wsEsc(jobId) + (job ? ' &bull; ' + _wsEsc(job.vehicle) : ''))}<div style="padding:22px 26px;"><input id="assign-drv-q" class="glass-input" placeholder="Search driver name or phone..." oninput="_wsFilterDrivers(this.value)" style="width:100%;margin-bottom:10px;"><select id="assign-drv-sel" class="glass-input" style="width:100%;"><option value="">Loading drivers...</option></select><div style="display:flex;justify-content:flex-end;gap:10px;margin-top:18px;"><button onclick="this.closest('.modal-overlay').remove()" class="glass-btn" style="padding:10px 20px;font-weight:700;">Cancel</button><button onclick="submitAssignDriver('${_wsEsc(jobId)}')" class="glass-btn primary" style="padding:10px 24px;background:#2563eb;border:none;color:#fff;font-weight:700;">Assign Driver</button></div></div>`, 520);
  await _wsFilterDrivers('');
};
window._wsFilterDrivers = async function(q) {
  const sel = document.getElementById('assign-drv-sel'); if (!sel) return;
  const res = await fetch(`/api/maintenance/workshop/drivers?q=${encodeURIComponent(q || '')}`, { headers: authHeaders() });
  const list = res.ok ? await res.json() : [];
  sel.innerHTML = `<option value="">-- Select Driver (${list.length}) --</option>` + list.map(d => `<option value="${d.id}">${_wsEsc(d.name)}${d.phone ? ' (' + _wsEsc(d.phone) + ')' : ''}</option>`).join('');
};
window.submitAssignDriver = async function(jobId) {
  const driverId = Number(document.getElementById('assign-drv-sel')?.value);
  if (!driverId) { _wsNotify('Please select a driver.', 'warning'); return; }
  const res = await fetch(`/api/maintenance/workshop/jobs/${encodeURIComponent(jobId)}/assign-driver`, { method: 'POST', headers: _wsJsonHeaders(), body: JSON.stringify({ driver_id: driverId }) });
  if (res.ok) { const d = await res.json(); _wsNotify(d.message || 'Driver assigned.', 'success'); document.getElementById('assign-drv-modal')?.remove(); document.getElementById('workshop-job-modal')?.remove(); if (typeof loadWorkshopData === 'function') loadWorkshopData(); } else { _wsNotify(await _wsErrorText(res), 'error'); }
};
let _wsTechCache = { kpis: {}, technicians: [], workshops: [] }, _wsTechSearch = "", _wsTechStatus = "ALL";
window.renderTechniciansTab = async function(tc) {
  const box = tc || document.getElementById("workshop-tab-content"); if (!box) return;
  box.innerHTML = "<div class=\"premium-card\" style=\"padding:32px;text-align:center;color:#64748b;\">Loading technicians...</div>";
  const res = await fetch("/api/maintenance/workshop/technicians", { headers: authHeaders() });
  if (res.ok) _wsTechCache = await res.json();
  _wsDrawTechnicians(box);
};
function _wsDrawTechnicians(box) {
  const k = _wsTechCache.kpis || {}, q = _wsTechSearch.toLowerCase();
  const list = (_wsTechCache.technicians || []).filter(t => (!q || `${t.name} ${t.specialty} ${t.workshop_name || ""} ${t.phone || ""}`.toLowerCase().includes(q)) && (_wsTechStatus === "ALL" || t.status === _wsTechStatus));
  const kpiCard = (lbl, val, col) => `<div class="premium-card" style="padding:16px 18px;border-left:4px solid ${col};"><div style="font-size:0.72rem;font-weight:700;color:var(--text-secondary);">${lbl}</div><div style="font-size:1.6rem;font-weight:800;margin-top:4px;">${val}</div></div>`;
  const kpis = `<div style="display:grid;grid-template-columns:repeat(auto-fit,minmax(180px,1fr));gap:14px;margin-bottom:18px;">${kpiCard("TOTAL TECHNICIANS", k.total || 0, "#6366f1")}${kpiCard("AVAILABLE NOW", k.available || 0, "#10b981")}${kpiCard("BUSY / ON JOB", k.busy || 0, "#f59e0b")}${kpiCard("ACTIVE JOBS ASSIGNED", k.active_jobs || 0, "#2563eb")}</div>`;
  const bar = `<div style="display:flex;justify-content:space-between;align-items:center;flex-wrap:wrap;gap:10px;margin-bottom:14px;"><div style="display:flex;gap:8px;flex-wrap:wrap;"><input class="glass-input" style="min-width:240px;" placeholder="Search technician, specialty, workshop..." value="${_wsEsc(_wsTechSearch)}" oninput="_wsTechSearch=this.value;_wsDrawTechnicians(document.getElementById(\x27workshop-tab-content\x27))"><select class="glass-input" style="max-width:170px;" onchange="_wsTechStatus=this.value;_wsDrawTechnicians(document.getElementById(\x27workshop-tab-content\x27))"><option value="ALL" ${_wsTechStatus==="ALL"?"selected":""}>All Statuses</option><option value="Available" ${_wsTechStatus==="Available"?"selected":""}>Available</option><option value="Busy" ${_wsTechStatus==="Busy"?"selected":""}>Busy</option><option value="On Leave" ${_wsTechStatus==="On Leave"?"selected":""}>On Leave</option></select></div><button onclick="openAddTechModal()" class="glass-btn primary" style="padding:9px 16px;font-weight:700;">+ Add Technician</button></div>`;
  const rows = list.length ? list.map(t => `<tr style="border-bottom:1px solid #f1f5f9;"><td style="padding:12px 10px;"><strong>${_wsEsc(t.name)}</strong>${t.certification ? `<div style="font-size:0.74rem;color:#64748b;">Cert: ${_wsEsc(t.certification)}</div>` : ""}</td><td style="padding:12px 10px;"><span style="background:#eef2ff;color:#4338ca;padding:3px 9px;border-radius:999px;font-size:0.75rem;font-weight:700;">${_wsEsc(t.specialty)}</span></td><td style="padding:12px 10px;">${_wsEsc(t.workshop_name || "Unassigned")}</td><td style="padding:12px 10px;">${_wsEsc(t.phone || "-")}</td><td style="padding:12px 10px;font-weight:700;color:#2563eb;">${t.active_jobs}</td><td style="padding:12px 10px;font-weight:700;color:#16a34a;">${t.completed_jobs}</td><td style="padding:12px 10px;">${_wsMoney(t.hourly_rate)}/hr</td><td style="padding:12px 10px;"><select class="glass-input" style="padding:4px 8px;font-size:0.76rem;max-width:120px;" onchange="updateTechStatus(${t.id}, this.value)"><option ${t.status==="Available"?"selected":""}>Available</option><option ${t.status==="Busy"?"selected":""}>Busy</option><option ${t.status==="On Leave"?"selected":""}>On Leave</option></select></td><td style="padding:12px 10px;"><button onclick="deleteTech(${t.id})" class="glass-btn" style="padding:5px 10px;font-size:0.75rem;color:#dc2626;">Delete</button></td></tr>`).join("") : `<tr><td colspan="9" style="text-align:center;padding:34px;color:var(--text-secondary);">No technicians added yet. Click <strong>+ Add Technician</strong> to register your workshop mechanics & specialists.</td></tr>`;
  box.innerHTML = kpis + bar + `<div class="premium-card" style="padding:0;overflow-x:auto;"><table class="data-table" style="width:100%;border-collapse:collapse;"><thead><tr style="border-bottom:2px solid #e2e8f0;text-align:left;font-size:0.74rem;color:var(--text-secondary);"><th style="padding:10px;">TECHNICIAN</th><th style="padding:10px;">SPECIALTY</th><th style="padding:10px;">WORKSHOP</th><th style="padding:10px;">PHONE</th><th style="padding:10px;">ACTIVE JOBS</th><th style="padding:10px;">COMPLETED</th><th style="padding:10px;">RATE</th><th style="padding:10px;">STATUS</th><th style="padding:10px;">ACTION</th></tr></thead><tbody>${rows}</tbody></table></div>`;
}
window.openAddTechModal = function() {
  const wsOpts = (_wsTechCache.workshops || []).map(w => `<option value="${w.id}">${_wsEsc(w.name)}</option>`).join("");
  const specs = ["General Service", "Engine & Powertrain", "Electrical & Diagnostics", "Brakes & Suspension", "HVAC & Cooling", "Body & Chassis", "Tyres & Alignment"];
  _wsOverlay("add-tech-modal", `${_wsModalHeader("Add Workshop Technician", "Register mechanic or diagnostic specialist")}<div style="padding:22px 26px;display:flex;flex-direction:column;gap:10px;"><input id="wt-name" class="glass-input" placeholder="Full Name *"><input id="wt-phone" class="glass-input" placeholder="Phone Number"><select id="wt-spec" class="glass-input">${specs.map(s => `<option>${s}</option>`).join("")}</select><select id="wt-ws" class="glass-input"><option value="">-- Assign Home Workshop (Optional) --</option>${wsOpts}</select><div style="display:grid;grid-template-columns:1fr 1fr;gap:8px;"><input id="wt-rate" type="number" class="glass-input" placeholder="Hourly Rate"><input id="wt-cert" class="glass-input" placeholder="Certification / Trade ID"></div><div style="display:flex;justify-content:flex-end;gap:10px;margin-top:8px;"><button onclick="this.closest(\x27.modal-overlay\x27).remove()" class="glass-btn" style="padding:9px 18px;">Cancel</button><button onclick="submitAddTech()" class="glass-btn primary" style="padding:9px 22px;font-weight:700;">Save Technician</button></div></div>`, 520);
};
window.submitAddTech = async function() {
  const name = document.getElementById("wt-name")?.value.trim(); if (!name) return _wsNotify("Technician name required", "warning");
  const wsVal = document.getElementById("wt-ws")?.value;
  const body = { name, phone: document.getElementById("wt-phone")?.value || "", specialty: document.getElementById("wt-spec")?.value || "General Service", workshop_id: wsVal ? Number(wsVal) : null, hourly_rate: Number(document.getElementById("wt-rate")?.value || 0), certification: document.getElementById("wt-cert")?.value || "" };
  const r = await fetch("/api/maintenance/workshop/technicians", { method: "POST", headers: _wsJsonHeaders(), body: JSON.stringify(body) });
  if (r.ok) { _wsNotify("Technician added", "success"); document.getElementById("add-tech-modal")?.remove(); renderTechniciansTab(); } else _wsNotify(await _wsErrorText(r), "error");
};
window.updateTechStatus = async function(id, status) { await fetch(`/api/maintenance/workshop/technicians/${id}`, { method: "PATCH", headers: _wsJsonHeaders(), body: JSON.stringify({ status }) }); _wsNotify("Status updated", "success"); renderTechniciansTab(); };
window.deleteTech = async function(id) { if (!confirm("Delete this technician?")) return; await fetch(`/api/maintenance/workshop/technicians/${id}`, { method: "DELETE", headers: authHeaders() }); _wsNotify("Technician deleted", "success"); renderTechniciansTab(); };
window.openAssignTechModal = async function(jobId) {
  const r = await fetch("/api/maintenance/workshop/technicians", { headers: authHeaders() });
  const data = r.ok ? await r.json() : { technicians: [] };
  const opts = (data.technicians || []).map(t => `<option value="${t.id}">${_wsEsc(t.name)} (${_wsEsc(t.specialty)} - ${_wsEsc(t.status)})</option>`).join("");
  _wsOverlay("assign-tech-modal", `${_wsModalHeader("Assign Technician", _wsEsc(jobId))}<div style="padding:22px 26px;"><select id="assign-tech-sel" class="glass-input" style="width:100%;"><option value="">-- Select Technician (${(data.technicians || []).length}) --</option>${opts}</select><div style="display:flex;justify-content:flex-end;gap:10px;margin-top:16px;"><button onclick="this.closest(\x27.modal-overlay\x27).remove()" class="glass-btn" style="padding:9px 18px;">Cancel</button><button onclick="submitAssignTech(\x27${_wsEsc(jobId)}\x27)" class="glass-btn primary" style="padding:9px 22px;background:#7c3aed;border:none;color:#fff;font-weight:700;">Assign</button></div></div>`, 480);
};
window.submitAssignTech = async function(jobId) {
  const tid = Number(document.getElementById("assign-tech-sel")?.value); if (!tid) return _wsNotify("Select a technician", "warning");
  const r = await fetch(`/api/maintenance/workshop/jobs/${encodeURIComponent(jobId)}/assign-technician`, { method: "POST", headers: _wsJsonHeaders(), body: JSON.stringify({ technician_id: tid }) });
  if (r.ok) { const d = await r.json(); _wsNotify(d.message || "Technician assigned", "success"); document.getElementById("assign-tech-modal")?.remove(); document.getElementById("workshop-job-modal")?.remove(); if (typeof loadWorkshopData === "function") loadWorkshopData(); } else _wsNotify(await _wsErrorText(r), "error");
};
