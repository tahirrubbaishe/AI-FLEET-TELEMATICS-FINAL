// ==========================================
// DRIVER MANAGEMENT MODULE (With Integrated Metrics)
// ==========================================

let _driversMgmtState = { page: 1, pageSize: 500, search: '', totalPages: 1, loaded: false };

// Helper for HTML Escaping
function escHtml(s) {
    if (s === null || s === undefined) return '';
    return String(s).replace(/[&<>"']/g, c => ({ '&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;' }[c]));
}

function initDriversView() {
    if (!_driversMgmtState.loaded) {
        _driversMgmtState.loaded = true;
        loadDriversPage(1);
    }
}

function refreshDrivers() {
    _driversMgmtState.loaded = false;
    initDriversView();
}

function searchDrivers(q) {
    _driversMgmtState.search = q || '';
    _driversMgmtState.page = 1;
    loadDriversPage(1);
}

function loadDriversPage(page) {
    const tbody = document.getElementById('drivers-table-body');
    if (!tbody) {
        console.error("Table body not found!");
        return;
    }
    tbody.innerHTML = '<tr><td colspan="10" style="text-align:center; padding:24px; color:#94a3b8;">Loading drivers & metrics...</td></tr>';
    
    const params = new URLSearchParams({ page, page_size: _driversMgmtState.pageSize });
    if (_driversMgmtState.search) params.set('search', _driversMgmtState.search);

    // Fetch both Driver List and Leaderboard simultaneously
    Promise.all([
        fetch(`/api/v1/drivers?${params.toString()}`, { headers: authHeaders() }).then(r => {
            if (!r.ok) throw new Error('Failed to load drivers'); 
            return r.json();
        }),
        // Fetch last 30 days leaderboard for metrics
        fetch(`/api/analytics/driver/leaderboard?days=30`, { headers: authHeaders() }).then(r => {
            if (!r.ok) return []; 
            return r.json();
        }).catch(() => [])
    ])
    .then(([driversData, leaderboardData]) => {
        _driversMgmtState.page = driversData.page || page;
        _driversMgmtState.totalPages = driversData.total_pages || 1;
        const items = driversData.items || [];
        
        // Create a fast lookup map for metrics by Driver ID
        const metricsMap = {};
        if (Array.isArray(leaderboardData)) {
            leaderboardData.forEach(lb => {
                if (lb.driver_id) metricsMap[lb.driver_id] = lb;
            });
        }

        // Update Stats
        const setTextSafe = (id, val) => { const el = document.getElementById(id); if(el) el.textContent = val; };
        setTextSafe('drvm-total', driversData.total || 0);
        setTextSafe('drvm-assigned', items.filter(d => (d.vehicles && d.vehicles.length > 0) || d.vehicle).length);
        setTextSafe('drvm-unassigned', items.filter(d => (!d.vehicles || d.vehicles.length === 0) && !d.vehicle).length);

        if (!items.length) {
            tbody.innerHTML = '<tr><td colspan="10" style="text-align:center; padding:24px; color:#94a3b8;">No drivers found</td></tr>';
        } else {
            tbody.innerHTML = items.map(d => {
                // Vehicle Data
                const vehicles = d.vehicles || (d.vehicle ? [d.vehicle] : []);
                const vehCell = vehicles.length > 0
                    ? vehicles.map(v => 
                        `<div style="font-weight:600; color:#1e293b; margin-bottom:4px;">${escHtml(v.name)}</div>
                         <div style="font-size:0.68rem; color:#94a3b8;">ID: ${escHtml(v.id)} · ${escHtml(v.plate_number || v.uniqueid)}</div>`
                      ).join('<hr style="margin:4px 0; border-color:#f1f5f9;">')
                    : '<span style="color:#94a3b8;">Not assigned</span>';
                const vehStatus = vehicles.length > 0
                    ? vehicles.map(v => 
                        `<span style="display:inline-flex; align-items:center; gap:4px; margin:2px 0; font-size:0.7rem;">
                            <span style="width:7px;height:7px;border-radius:50%;background:${v.status === 'online' ? '#10b981' : v.status === 'offline' ? '#ef4444' : '#94a3b8'};"></span>
                            ${escHtml(v.status || 'unknown')}
                        </span>`
                      ).join('<br>')
                    : '<span style="color:#94a3b8;">--</span>';
                
                const status = d.status === 'active'
                    ? '<span style="color:#10b981; font-weight:600;">Active</span>'
                    : '<span style="color:#94a3b8; font-weight:600;">Inactive</span>';
                
                const action = vehicles.length > 0
                    ? `<button class="glass-btn" onclick="openAssignVehicleModal(${d.id}, '${escHtml(d.name).replace(/'/g, "\\'")}')" style="padding:6px 12px; font-size:0.72rem;">+ Assign More</button>
                       <button class="glass-btn danger" onclick="unassignDriverVehicle(${d.id})" style="padding:6px 12px; font-size:0.72rem; margin-top:4px;">Unassign All</button>`
                    : `<button class="glass-btn" onclick="openAssignVehicleModal(${d.id}, '${escHtml(d.name).replace(/'/g, "\\'")}')" style="padding:6px 12px; font-size:0.72rem;">Assign Vehicle</button>`;

                // Metrics Data (from Leaderboard)
                const metrics = metricsMap[d.id] || {};
                const score = metrics.score !== undefined ? metrics.score : '--';
                const brake = metrics.brake !== undefined ? metrics.brake : '--';
                const accel = metrics.accel !== undefined ? metrics.accel : '--';
                const corner = metrics.corner !== undefined ? metrics.corner : '--';

                // Score Color Styling
                let scoreColor = '#64748b'; // default gray for '--'
                if (score !== '--') {
                    if (score >= 80) scoreColor = '#10b981'; // Green
                    else if (score >= 50) scoreColor = '#f59e0b'; // Orange
                    else scoreColor = '#ef4444'; // Red
                }

                return `<tr style="border-bottom:1px solid #f1f5f9;">
                    <td style="padding:12px 8px;"><div style="font-weight:700; color:#1e293b;">${escHtml(d.name)}</div><div style="font-size:0.7rem; color:#94a3b8;">ID: ${d.id}</div></td>
                    <td style="padding:12px 8px; color:#475569;">${escHtml(d.email) || '--'}</td>
                    <td style="padding:12px 8px;">${status}</td>
                    <td style="padding:12px 8px;">${vehCell}</td>
                    <td style="padding:12px 8px;">${vehStatus}</td>
                    
                    <!-- NEW METRICS COLUMNS -->
                    <td style="padding:12px 8px; text-align:center; font-weight:800; font-size:0.95rem; color:${scoreColor};">${score}</td>
                    <td style="padding:12px 8px; text-align:center; font-weight:600; color:#ef4444;">${brake}</td>
                    <td style="padding:12px 8px; text-align:center; font-weight:600; color:#f59e0b;">${accel}</td>
                    <td style="padding:12px 8px; text-align:center; font-weight:600; color:#f97316;">${corner}</td>
                    <!-- END NEW METRICS -->
                    
                    <td style="padding:12px 8px; text-align:center;">${action}</td>
                </tr>`;
            }).join('');
        }
        renderDriversPagination();
    })
    .catch(err => {
        tbody.innerHTML = `<tr><td colspan="10" style="text-align:center; padding:24px; color:#ef4444;">${escHtml(err.message)}</td></tr>`;
    });
}

function renderDriversPagination() {
    const el = document.getElementById('drivers-pagination');
    if (!el) return;
    const p = _driversMgmtState.page, t = _driversMgmtState.totalPages;
    el.innerHTML = `
        <button class="glass-btn" onclick="loadDriversPage(${Math.max(1, p - 1)})" ${p <= 1 ? 'disabled style="opacity:0.4;"' : 'style="padding:6px 12px; font-size:0.75rem;"'}>&#8592; Prev</button>
        <span style="font-size:0.78rem; color:#64748b; font-weight:600;">Page ${p} / ${t}</span>
        <button class="glass-btn" onclick="loadDriversPage(${Math.min(t, p + 1)})" ${p >= t ? 'disabled style="opacity:0.4;"' : 'style="padding:6px 12px; font-size:0.75rem;"'}>Next &#8594;</button>`;
}

// --- Assign Vehicle Modal ---
function openAssignVehicleModal(driverId, driverName) {
    const modal = document.createElement('div');
    modal.className = 'modal-overlay active';
    modal.id = 'assign-vehicle-modal';
    modal.style.cssText = 'position:fixed;inset:0;background:rgba(0,0,0,0.55);z-index:10001;display:flex;align-items:center;justify-content:center;backdrop-filter:blur(4px);';
    modal.innerHTML = `
        <style>
            .assign-modal .dropdown-list { max-height:220px; overflow-y:auto; border:1px solid #e2e8f0; border-radius:10px; margin-top:4px; background:#fff; }
            .assign-modal .dropdown-item { padding:10px 14px; cursor:pointer; border-bottom:1px solid #f1f5f9; transition:background 0.15s; display:flex; align-items:center; gap:10px; }
            .assign-modal .dropdown-item:hover { background:#f0f4ff; }
            .assign-modal .dropdown-item.selected { background:#eef2ff; border-left:3px solid #6366f1; }
            .assign-modal .item-avatar { width:34px; height:34px; border-radius:8px; display:flex; align-items:center; justify-content:center; font-weight:700; font-size:0.8rem; flex-shrink:0; }
            .assign-modal .item-info { flex:1; min-width:0; }
            .assign-modal .item-name { font-weight:600; font-size:0.84rem; color:#1e293b; white-space:nowrap; overflow:hidden; text-overflow:ellipsis; }
            .assign-modal .item-sub { font-size:0.72rem; color:#94a3b8; white-space:nowrap; overflow:hidden; text-overflow:ellipsis; }
            .assign-modal .item-badge { font-size:0.65rem; padding:2px 7px; border-radius:6px; font-weight:600; flex-shrink:0; }
            .assign-modal .empty-msg { padding:20px; text-align:center; color:#94a3b8; font-size:0.82rem; }
            .assign-modal .assign-preview { display:flex; align-items:center; justify-content:center; gap:16px; padding:16px; background:linear-gradient(135deg,#f0f4ff,#faf5ff); border-radius:12px; margin-top:12px; border:1px dashed #c7d2fe; }
            .assign-modal .preview-box { background:#fff; border-radius:10px; padding:10px 14px; text-align:center; min-width:120px; box-shadow:0 1px 3px rgba(0,0,0,0.06); }
            .assign-modal .preview-label { font-size:0.65rem; color:#94a3b8; text-transform:uppercase; letter-spacing:0.5px; margin-bottom:4px; }
            .assign-modal .preview-name { font-weight:700; font-size:0.82rem; color:#1e293b; }
        </style>
        <div class="modal-content assign-modal" style="max-width:540px; border-radius:16px; overflow:hidden; background:#fff;">
            <div style="padding:20px 24px 16px; border-bottom:1px solid #f1f5f9; display:flex; justify-content:space-between; align-items:center;">
                <div><h3 style="margin:0; font-size:1.05rem; font-weight:700; color:#1e293b;">Assign Vehicle</h3><p style="margin:3px 0 0; font-size:0.75rem; color:#94a3b8;">Link a driver to a vehicle</p></div>
                <button onclick="this.closest('.modal-overlay').remove()" style="background:none; border:none; color:#94a3b8; cursor:pointer; font-size:1.4rem;">&times;</button>
            </div>
            <div style="padding:20px 24px;">
                <div style="display:flex; gap:16px;">
                    <div style="flex:1;">
                        <label style="font-size:0.72rem; font-weight:700; color:#64748b; text-transform:uppercase; display:block; margin-bottom:8px;">Driver</label>
                        <div class="search-box"><input type="text" id="am-driver-search" placeholder="Search drivers..." oninput="filterAssignList('driver', this.value)" style="width:100%; padding:10px; border-radius:8px; border:1.5px solid #e2e8f0; box-sizing:border-box;"></div>
                        <div id="am-driver-loading" class="empty-msg">Loading drivers...</div>
                        <div id="am-driver-list" class="dropdown-list" style="display:none;"></div>
                    </div>
                    <div style="flex:1;">
                        <label style="font-size:0.72rem; font-weight:700; color:#64748b; text-transform:uppercase; display:block; margin-bottom:8px;">Vehicle</label>
                        <div class="search-box"><input type="text" id="am-vehicle-search" placeholder="Search vehicles..." oninput="filterAssignList('vehicle', this.value)" style="width:100%; padding:10px; border-radius:8px; border:1.5px solid #e2e8f0; box-sizing:border-box;"></div>
                        <div id="am-vehicle-loading" class="empty-msg">Loading vehicles...</div>
                        <div id="am-vehicle-list" class="dropdown-list" style="display:none;"></div>
                    </div>
                </div>
                <div id="am-preview" class="assign-preview" style="display:none;">
                    <div class="preview-box"><div class="preview-label">Driver</div><div id="am-preview-driver" class="preview-name">--</div></div>
                    <div style="font-size:1.4rem; color:#6366f1;">&#8594;</div>
                    <div class="preview-box"><div class="preview-label">Vehicle</div><div id="am-preview-vehicle" class="preview-name">--</div></div>
                </div>
            </div>
            <div style="padding:14px 24px 18px; border-top:1px solid #f1f5f9; display:flex; gap:10px; justify-content:flex-end;">
                <button onclick="this.closest('.modal-overlay').remove()" style="padding:10px 20px; border-radius:10px; border:1.5px solid #e2e8f0; background:#fff; color:#64748b; cursor:pointer; font-weight:600;">Cancel</button>
                <button id="am-submit" onclick="submitAssignVehicle()" disabled style="padding:10px 24px; border-radius:10px; border:none; background:#6366f1; color:#fff; cursor:pointer; font-weight:600; opacity:0.5;">Assign Vehicle</button>
            </div>
        </div>`;
    document.body.appendChild(modal);

    window._assignState = { allDrivers: [], drivers: [], vehicles: [], selectedDriver: driverId, selectedVehicle: null };

    // Load Drivers
    fetch(`/api/v1/drivers?page=1&page_size=500`, { headers: authHeaders() })
        .then(r => r.json())
        .then(data => {
            const allItems = data.items || data.drivers || [];
            window._assignState.allDrivers = allItems;
            window._assignState.drivers = allItems;
            document.getElementById('am-driver-loading').style.display = 'none';
            renderAssignList('driver', allItems, driverId);
        });

    // Load Vehicles
    fetch('/api/v1/drivers/vehicles/available', { headers: authHeaders() })
        .then(r => r.json())
        .then(data => {
            const allVehicles = data.items || [];
            window._assignState.vehicles = allVehicles;
            document.getElementById('am-vehicle-loading').style.display = 'none';
            renderAssignList('vehicle', allVehicles, null);
        });
}

function renderAssignList(type, items, preselectId) {
    const listEl = document.getElementById(`am-${type}-list`);
    if (!listEl) return;
    listEl.style.display = 'block';
    window._assignVisible = window._assignVisible || {};
    window._assignVisible[type] = items;

    if (!items.length) {
        listEl.innerHTML = `<div class="empty-msg">No ${type}s found</div>`;
        return;
    }

    listEl.innerHTML = items.slice(0, 100).map((item, index) => {
        if (type === 'driver') {
            const bg = ['#6366f1','#8b5cf6','#ec4899'][item.id % 3];
            const initials = (item.name || 'D').substring(0, 2).toUpperCase();
            const selected = window._assignState.selectedDriver === item.id ? ' selected' : '';
            return `<div class="dropdown-item${selected}" onclick="selectAssignItem('driver', ${item.id}, '${escHtml(item.name).replace(/'/g,"\\'")}')" data-id="${item.id}">
                <div class="item-avatar" style="background:${bg}20; color:${bg};">${initials}</div>
                <div class="item-info"><div class="item-name">${escHtml(item.name)}</div></div>
            </div>`;
        } else {
            const key = item.vehicle_id != null ? 'v' + item.vehicle_id : 'd' + item.device_id;
            const selected = window._assignState.selectedVehicle && (window._assignState.selectedVehicle.vehicle_id === item.vehicle_id) ? ' selected' : '';
            return `<div class="dropdown-item${selected}" onclick="selectAssignVehicle(${index})" data-key="${key}">
                <div class="item-avatar" style="background:#dbeafe; color:#2563eb;"><i data-lucide="truck" style="width:16px;"></i></div>
                <div class="item-info"><div class="item-name">${escHtml(item.name)}</div></div>
            </div>`;
        }
    }).join('');
    if (typeof lucide !== 'undefined') lucide.createIcons({ el: listEl });
}

function selectAssignItem(type, id, name) {
    window._assignState[type === 'driver' ? 'selectedDriver' : 'selectedVehicle'] = id;
    const listEl = document.getElementById(`am-${type}-list`);
    listEl.querySelectorAll('.dropdown-item').forEach(el => el.classList.toggle('selected', el.dataset.id == id));
    document.getElementById('am-preview-driver').textContent = name;
    checkAssignReady();
}

function selectAssignVehicle(index) {
    const item = (window._assignVisible && window._assignVisible.vehicle || [])[index];
    if (!item) return;
    window._assignState.selectedVehicle = item;
    const listEl = document.getElementById('am-vehicle-list');
    const key = item.vehicle_id != null ? 'v' + item.vehicle_id : 'd' + item.device_id;
    listEl.querySelectorAll('.dropdown-item').forEach(el => el.classList.toggle('selected', el.dataset.key === key));
    document.getElementById('am-preview-vehicle').textContent = item.name;
    checkAssignReady();
}

function checkAssignReady() {
    if (window._assignState.selectedDriver && window._assignState.selectedVehicle) {
        document.getElementById('am-preview').style.display = 'flex';
        const submit = document.getElementById('am-submit');
        submit.disabled = false;
        submit.style.opacity = '1';
    }
}

function filterAssignList(type, query) {
    const q = query.toLowerCase();
    const all = window._assignState[type === 'driver' ? 'allDrivers' : 'vehicles'] || [];
    const filtered = q ? all.filter(i => (i.name||'').toLowerCase().includes(q)) : all;
    renderAssignList(type, filtered, null);
}

function submitAssignVehicle() {
    const { selectedDriver: driverId, selectedVehicle: vehicle } = window._assignState;
    const submit = document.getElementById('am-submit');
    submit.disabled = true; submit.textContent = 'Assigning...';

    const target = vehicle.device_id != null ? { device_id: vehicle.device_id } : { vehicle_id: vehicle.vehicle_id };

    fetch(`/api/v1/drivers/${driverId}/assign`, {
        method: 'POST',
        headers: { ...authHeaders(), 'Content-Type': 'application/json' },
        body: JSON.stringify(target)
    }).then(async r => {
        if (r.ok) {
            document.getElementById('assign-vehicle-modal')?.remove();
            if (typeof showNotification === 'function') showNotification('Vehicle assigned successfully!', 'success');
            loadDriversPage(_driversMgmtState.page);
        } else {
            const data = await r.json().catch(() => ({}));
            if (typeof showNotification === 'function') showNotification(data.detail || 'Assignment failed', 'error');
            submit.disabled = false; submit.textContent = 'Assign Vehicle';
        }
    });
}

function unassignDriverVehicle(driverId) {
    if (!confirm('Remove the vehicle assignment from this driver?')) return;
    fetch(`/api/v1/drivers/${driverId}/unassign`, {
        method: 'POST',
        headers: authHeaders()
    }).then(r => {
        if (r.ok) {
            if (typeof showNotification === 'function') showNotification('Vehicle unassigned', 'success');
            loadDriversPage(_driversMgmtState.page);
        }
    });
}

// Exports
window.initDriversView = initDriversView;
window.refreshDrivers = refreshDrivers;
window.searchDrivers = searchDrivers;
window.loadDriversPage = loadDriversPage;
window.openAssignVehicleModal = openAssignVehicleModal;
window.unassignDriverVehicle = unassignDriverVehicle;
window.selectAssignItem = selectAssignItem;
window.selectAssignVehicle = selectAssignVehicle;
window.filterAssignList = filterAssignList;
window.submitAssignVehicle = submitAssignVehicle;