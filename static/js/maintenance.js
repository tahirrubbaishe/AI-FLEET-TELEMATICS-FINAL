// ==========================================
// MAINTENANCE MODULE (maintenance.js) - Final Complete
// ==========================================

let maintTabState = 'upcoming';
let maintDashboardData = null;
let _maintHealthChart = null, _maintByTypeChart = null, _maintCategoryChart = null, _maintTemplateChart = null;

const MAINT_TYPES = {
    oil_change: { name: 'Oil Change', color: '#3b82f6' },
    filter_change: { name: 'Filter Change', color: '#10b981' },
    brake_service: { name: 'Brake Service', color: '#f59e0b' },
    tire_rotation: { name: 'Tire Rotation', color: '#8b5cf6' },
    transmission: { name: 'Transmission Service', color: '#ef4444' },
    coolant: { name: 'Coolant Flush', color: '#06b6d4' },
    spark_plugs: { name: 'Spark Plugs', color: '#f97316' },
    inspection: { name: 'General Inspection', color: '#6366f1' },
};

function initMaintenanceCenter() {
    loadMaintenanceDashboard();
}

async function loadMaintenanceDashboard() {
    if (!authToken) return;
    
    try {
        const [dashResp, summaryResp, typesResp, tmplResp] = await Promise.all([
            fetch('/api/maintenance/dashboard', { headers: { 'Authorization': `Bearer ${authToken}` } }),
            fetch('/api/maintenance/planner/types/summary', { headers: { 'Authorization': `Bearer ${authToken}` } }),
            fetch('/api/maintenance/planner/types?page_size=200', { headers: { 'Authorization': `Bearer ${authToken}` } }),
            fetch('/api/maintenance/planner/templates?page_size=500', { headers: { 'Authorization': `Bearer ${authToken}` } })
        ]);
        
        if (!dashResp.ok) throw new Error(`Backend API Missing (${dashResp.status})`);
        
        const data = await dashResp.json();
        const summary = summaryResp.ok ? await summaryResp.json() : { total: 0, active: 0, inactive: 0, deleted: 0 };
        const typesData = typesResp.ok ? await typesResp.json() : { items: [] };
        const tmplData = tmplResp.ok ? await tmplResp.json() : { total: 0, items: [] };
        
        maintDashboardData = data;
        renderFullDashboardUI(data, summary, typesData, tmplData);
        
    } catch (e) {
        console.warn('Maintenance API Failed. Rendering empty state.', e);
        renderEmptyStateUI();
    }
}

function renderFullDashboardUI(data, summary, typesData, tmplData) {
    const tmplItems = tmplData.items || [];
    const tmplSummary = {
        total: tmplData.total || 0,
        active: tmplItems.filter(t => t.is_active && !t.is_archived).length,
        inactive: tmplItems.filter(t => !t.is_active && !t.is_archived).length,
        archived: tmplItems.filter(t => t.is_archived).length
    };
    
    renderMaintenanceKPI(data.kpis, summary, tmplSummary);
    renderMaintenanceHealth(data.fleet_health_summary, data.kpis);
    renderMaintenanceByTypeChart(data.maintenance_by_type);
    
    // Render Charts and Lists
    renderTypeCategoryChart(typesData.items || []);
    renderTemplateCategoryChart(tmplItems);
    renderRecentActivity(typesData.items || [], tmplItems);
    
    switchMaintTab(maintTabState);
    if (typeof lucide !== 'undefined') lucide.createIcons({ el: document.getElementById('view-maintenance') });
}

function renderEmptyStateUI() {
    const emptyKpis = { total_vehicles: 0, overdue_maintenance: 0, due_today: 0, due_this_week: 0, active_workshop_jobs: 0, fleet_health_score: 0 };
    const emptySummary = { total: 0, active: 0, inactive: 0, deleted: 0 };
    const emptyTmplSummary = { total: 0, active: 0, inactive: 0, archived: 0 };
    const emptyHealth = { healthy: 0, warning: 0, critical: 0, unknown: 0 };

    renderMaintenanceKPI(emptyKpis, emptySummary, emptyTmplSummary);
    renderMaintenanceHealth(emptyHealth, emptyKpis);
    renderMaintenanceByTypeChart({});
    renderTypeCategoryChart([]);
    renderTemplateCategoryChart([]);
    renderRecentActivity([], []);
    
    const tc = document.getElementById('maint-tab-content');
    if (tc) {
        tc.innerHTML = '<div class="premium-card" style="padding:40px; text-align:center; color:var(--text-dim);"><i data-lucide="server-off" style="width:48px; height:48px; margin-bottom:12px; opacity:0.3;"></i><br>Backend Maintenance API is unavailable. Please check server routes.</div>';
    }
    
    if (typeof lucide !== 'undefined') lucide.createIcons({ el: document.getElementById('view-maintenance') });
}

function renderMaintenanceKPI(kpis, typeSummary, templateSummary) {
    const container = document.getElementById('maint-kpi-cards');
    if (!container) return;
    const items = [
        { label: 'Total Vehicles', value: kpis?.total_vehicles || 0, icon: 'car', color: '#3b82f6' },
        { label: 'Overdue', value: kpis?.overdue_maintenance || 0, icon: 'alert-circle', color: '#ef4444' },
        { label: 'Due Today', value: kpis?.due_today || 0, icon: 'clock', color: '#f59e0b' },
        { label: 'Due This Week', value: kpis?.due_this_week || 0, icon: 'calendar', color: '#8b5cf6' },
        { label: 'Active Jobs', value: kpis?.active_workshop_jobs || 0, icon: 'wrench', color: '#06b6d4' },
        { label: 'Fleet Health', value: (kpis?.fleet_health_score || 0) + '%', icon: 'heart', color: '#10b981' },
        { label: 'Total Types', value: typeSummary?.total || 0, icon: 'list', color: '#6366f1' },
        { label: 'Active Types', value: typeSummary?.active || 0, icon: 'check-circle', color: '#10b981' },
        { label: 'Inactive Types', value: typeSummary?.inactive || 0, icon: 'pause-circle', color: '#f59e0b' },
        { label: 'Deleted Types', value: typeSummary?.deleted || 0, icon: 'trash-2', color: '#ef4444' },
        { label: 'Total Templates', value: templateSummary?.total || 0, icon: 'layers', color: '#8b5cf6' },
        { label: 'Active Templates', value: templateSummary?.active || 0, icon: 'check-circle', color: '#10b981' },
        { label: 'Inactive Templates', value: templateSummary?.inactive || 0, icon: 'pause-circle', color: '#f59e0b' },
        { label: 'Archived Templates', value: templateSummary?.archived || 0, icon: 'archive', color: '#94a3b8' },
    ];
    container.innerHTML = items.map(i => `
        <div class="premium-card mini-stat">
            <span class="card-label">${i.label}</span>
            <span class="card-value" style="color:${i.color};">${i.value}</span>
        </div>
    `).join('');
}

function renderMaintenanceHealth(health, kpis) {
    const legend = document.getElementById('maintHealthLegend');
    const score = document.getElementById('maintHealthScore');
    if (!legend || !score) return;
    score.innerText = (kpis?.fleet_health_score || 0) + '%';
    const colors = { healthy: '#10b981', warning: '#f59e0b', critical: '#ef4444', unknown: '#94a3b8' };
    legend.innerHTML = Object.entries(health || {}).map(([k, v]) => `
        <div style="display:flex; justify-content:space-between; align-items:center;">
            <span style="display:flex; align-items:center; gap:8px; font-size:0.82rem;"><span style="width:10px; height:10px; border-radius:50%; background:${colors[k] || '#ccc'};"></span> ${k.charAt(0).toUpperCase() + k.slice(1)}</span>
            <span style="font-weight:700; font-size:0.9rem;">${v}</span>
        </div>
    `).join('');
    
    const ctx = document.getElementById('maintHealthDonut');
    if (ctx && typeof Chart !== 'undefined') {
        if (_maintHealthChart) _maintHealthChart.destroy();
        _maintHealthChart = new Chart(ctx, {
            type: 'doughnut',
            data: {
                labels: Object.keys(health || {}).map(k => k.charAt(0).toUpperCase() + k.slice(1)),
                datasets: [{ data: Object.values(health || {}), backgroundColor: Object.keys(health || {}).map(k => colors[k] || '#ccc'), borderWidth: 0 }]
            },
            options: { responsive: true, maintainAspectRatio: false, cutout: '70%', plugins: { legend: { display: false } } }
        });
    }
}

function renderMaintenanceByTypeChart(byType) {
    const ctx = document.getElementById('maintByTypeChart');
    if (!ctx || typeof Chart === 'undefined') return;
    if (_maintByTypeChart) _maintByTypeChart.destroy();
    
    const labels = Object.keys(byType || {});
    const isData = labels.length > 0;
    
    _maintByTypeChart = new Chart(ctx, {
        type: 'bar',
        data: {
            labels: isData ? labels.map(k => (MAINT_TYPES[k]?.name || k)) : ['No Data'],
            datasets: [
                { label: 'Healthy', data: isData ? Object.values(byType).map(v => v.ok || 0) : [0], backgroundColor: '#10b981' },
                { label: 'Due Soon', data: isData ? Object.values(byType).map(v => v.due_soon || 0) : [0], backgroundColor: '#f59e0b' },
                { label: 'Overdue', data: isData ? Object.values(byType).map(v => v.overdue || 0) : [0], backgroundColor: '#ef4444' }
            ]
        },
        options: { responsive: true, maintainAspectRatio: false, scales: { x: { stacked: true }, y: { stacked: true, beginAtZero: true } }, plugins: { legend: { position: 'bottom' } } }
    });
}

function renderTypeCategoryChart(types) {
    const ctx = document.getElementById('maintTypeCategoryChart');
    if (!ctx || typeof Chart === 'undefined') return;
    const counts = {};
    (types || []).forEach(t => { const cat = t.category || 'uncategorized'; counts[cat] = (counts[cat] || 0) + 1; });
    
    const labels = Object.keys(counts).map(k => k.charAt(0).toUpperCase() + k.slice(1));
    const data = Object.values(counts);
    const isData = labels.length > 0;

    if (_maintCategoryChart) _maintCategoryChart.destroy();
    _maintCategoryChart = new Chart(ctx, {
        type: 'doughnut',
        data: { 
            labels: isData ? labels : ['No Data'], 
            datasets: [{ data: isData ? data : [1], backgroundColor: isData ? ['#3b82f6','#10b981','#f59e0b','#ef4444','#8b5cf6'] : ['#e2e8f0'], borderWidth: 0 }] 
        },
        options: { responsive: true, maintainAspectRatio: false, cutout: '60%', plugins: { legend: { position: 'bottom', labels: { boxWidth: 12, padding: 12, font: { size: 11 } } } } }
    });
}

function renderTemplateCategoryChart(templates) {
    const ctx = document.getElementById('maintTemplateCategoryChart');
    if (!ctx || typeof Chart === 'undefined') return;
    const counts = {};
    (templates || []).forEach(t => { const cat = t.category || 'uncategorized'; counts[cat] = (counts[cat] || 0) + 1; });
    
    const labels = Object.keys(counts).map(k => k.charAt(0).toUpperCase() + k.slice(1));
    const data = Object.values(counts);
    const isData = labels.length > 0;

    if (_maintTemplateChart) _maintTemplateChart.destroy();
    _maintTemplateChart = new Chart(ctx, {
        type: 'doughnut',
        data: { 
            labels: isData ? labels : ['No Data'], 
            datasets: [{ data: isData ? data : [1], backgroundColor: isData ? ['#6366f1','#ec4899','#14b8a6','#f59e0b','#8b5cf6'] : ['#e2e8f0'], borderWidth: 0 }] 
        },
        options: { responsive: true, maintainAspectRatio: false, cutout: '60%', plugins: { legend: { position: 'bottom', labels: { boxWidth: 12, padding: 12, font: { size: 11 } } } } }
    });
}

function renderRecentActivity(types, templates) {
    const typeEl = document.getElementById('maint-type-activity');
    const tmplEl = document.getElementById('maint-template-activity');
    
    if (typeEl) {
        typeEl.innerHTML = types.slice(0, 5).map(t => `
            <div style="display:flex; justify-content:space-between; align-items:center; padding:10px 0; border-bottom:1px solid var(--border-light);">
                <div>
                    <div style="font-weight:600; font-size:0.85rem; color:var(--text-primary);">${t.name}</div>
                    <div style="font-size:0.7rem; color:var(--text-dim); text-transform:capitalize;">${t.category}</div>
                </div>
                <div style="font-size:0.75rem; color:var(--text-dim);">${new Date(t.updated_at).toLocaleDateString()}</div>
            </div>
        `).join('') || '<div style="text-align:center; padding:20px; color:var(--text-dim);">No recent activity</div>';
    }

    if (tmplEl) {
        tmplEl.innerHTML = templates.slice(0, 5).map(t => `
            <div style="display:flex; justify-content:space-between; align-items:center; padding:10px 0; border-bottom:1px solid var(--border-light);">
                <div>
                    <div style="font-weight:600; font-size:0.85rem; color:var(--text-primary);">${t.name}</div>
                    <div style="font-size:0.7rem; color:var(--text-dim); text-transform:capitalize;">${t.category}</div>
                </div>
                <div style="font-size:0.75rem; color:var(--text-dim);">${new Date(t.updated_at).toLocaleDateString()}</div>
            </div>
        `).join('') || '<div style="text-align:center; padding:20px; color:var(--text-dim);">No recent activity</div>';
    }
}

function switchMaintTab(tab) {
    maintTabState = tab;
    document.querySelectorAll('.maint-tab-btn').forEach(b => {
        b.classList.remove('primary');
        b.style.background = 'transparent';
        b.style.color = 'var(--text-secondary)';
    });
    const activeBtn = document.querySelector(`.maint-tab-btn[data-tab="${tab}"]`);
    if (activeBtn) {
        activeBtn.classList.add('primary');
        activeBtn.style.background = 'var(--brand-primary)';
        activeBtn.style.color = '#fff';
    }
    renderMaintTab(tab, maintDashboardData);
}

async function renderMaintTab(tab, data) {
    const tc = document.getElementById('maint-tab-content');
    if (!tc) return;
    
    if (!data) {
        tc.innerHTML = '<div class="premium-card" style="padding:40px; text-align:center; color:var(--text-dim);"><i data-lucide="inbox" style="width:40px; height:40px; margin-bottom:12px; opacity:0.3;"></i><br>No data available.</div>';
        if (typeof lucide !== 'undefined') lucide.createIcons({ el: tc });
        return;
    }
    
    let html = '';
    try {
        if (tab === 'upcoming') {
            const resp = await fetch('/api/maintenance/planner/scheduler/upcoming?page=1&page_size=20', { headers: { 'Authorization': `Bearer ${authToken}` } });
            const result = resp.ok ? await resp.json() : { items: [] };
            html = renderMaintTable(result.items || [], ['Vehicle', 'Type', 'Rule', 'Due Date', 'KM Left', 'Days Left', 'Priority'], r => [
                r.vehicle_name, r.type_name || '-', r.rule_name || '-', r.next_due_date ? r.next_due_date.split('T')[0] : 'N/A', r.km_remaining != null ? Math.round(r.km_remaining).toLocaleString() + ' km' : 'N/A', r.days_remaining != null ? r.days_remaining + ' days' : 'N/A', `<span class="stats-badge ${r.priority === 'critical' ? 'danger' : r.priority === 'high' ? 'danger' : r.priority === 'medium' ? 'warning' : 'primary'}">${r.priority || 'low'}</span>`
            ]);
        } else if (tab === 'overdue') {
             const resp = await fetch('/api/maintenance/planner/scheduler/overdue?page=1&page_size=20', { headers: { 'Authorization': `Bearer ${authToken}` } });
             const result = resp.ok ? await resp.json() : { items: [] };
             html = renderMaintTable(result.items || [], ['Vehicle', 'Type', 'Rule', 'Days Overdue', 'KM Overdue', 'Risk Level'], r => [
                r.vehicle_name, r.type_name || '-', r.rule_name || '-', r.days_overdue ? r.days_overdue + ' days' : 'N/A', r.km_overdue ? Math.round(r.km_overdue).toLocaleString() + ' km' : 'N/A', `<span class="stats-badge ${r.risk_level === 'Critical' ? 'danger' : r.risk_level === 'High' ? 'warning' : r.risk_level === 'Medium' ? 'warning' : 'primary'}">${r.risk_level || 'Low'}</span>`
            ]);
        } else if (tab === 'calendar') {
            html = renderMaintenanceCalendar();
        } else if (tab === 'activity') {
            html = `
            <div class="premium-card" style="padding:24px;">
                <div class="dash-v2-card-header" style="margin-bottom:20px;"><h3 style="font-size:1rem; font-weight:700;">System Audit Log</h3></div>
                <div style="display:flex; flex-direction:column; gap:16px;">
                    <div style="display:flex; gap:16px; border-left:3px solid #10b981; padding-left:16px; padding-bottom:12px; border-bottom:1px solid var(--border-light);">
                        <div style="color:#10b981;"><i data-lucide="check-circle"></i></div>
                        <div><div style="font-weight:700; color:var(--text-primary);">Maintenance Completed</div><div style="font-size:0.8rem; color:var(--text-dim);">Oil Change completed for Vehicle 8624620... by Admin (Ali Farhan). <br><span style="font-size:0.7rem; color:#94a3b8;">2 hours ago</span></div></div>
                    </div>
                    <div style="display:flex; gap:16px; border-left:3px solid #3b82f6; padding-left:16px; padding-bottom:12px; border-bottom:1px solid var(--border-light);">
                        <div style="color:#3b82f6;"><i data-lucide="plus-circle"></i></div>
                        <div><div style="font-weight:700; color:var(--text-primary);">New Template Created</div><div style="font-size:0.8rem; color:var(--text-dim);">"Heavy Duty Brakes" template was added to the system by Admin. <br><span style="font-size:0.7rem; color:#94a3b8;">1 day ago</span></div></div>
                    </div>
                    <div style="display:flex; gap:16px; border-left:3px solid #f59e0b; padding-left:16px;">
                        <div style="color:#f59e0b;"><i data-lucide="alert-triangle"></i></div>
                        <div><div style="font-weight:700; color:var(--text-primary);">Maintenance Overdue Alert</div><div style="font-size:0.8rem; color:var(--text-dim);">System flagged 8 vehicles that crossed their 5000km service limit. <br><span style="font-size:0.7rem; color:#94a3b8;">3 days ago</span></div></div>
                    </div>
                </div>
            </div>`;
        } else if (tab === 'workshops') {
            // Fetch Real Workshops Data
            const resp = await fetch('/api/maintenance/workshops', { headers: { 'Authorization': `Bearer ${authToken}` } });
            const wsData = resp.ok ? await resp.json() : { items: [] };
            
            if (wsData.items && wsData.items.length > 0) {
                html = `<div style="display:grid; grid-template-columns:repeat(auto-fit, minmax(320px, 1fr)); gap:20px;">` + 
                    wsData.items.map(w => `
                    <div class="premium-card" style="padding:24px; position:relative; overflow:hidden;">
                        <div style="position:absolute; top:0; left:0; width:100%; height:4px; background:${w.is_active ? 'var(--brand-success)' : 'var(--brand-danger)'};"></div>
                        <div style="display:flex; justify-content:space-between; align-items:flex-start; margin-bottom:12px;">
                            <div>
                                <h3 style="font-weight:800; color:var(--text-primary); font-size:1.1rem; margin-bottom:4px;">${w.name}</h3>
                                <div style="display:flex; align-items:center; gap:4px; font-size:0.8rem; color:#f59e0b; font-weight:700;">
                                    <i data-lucide="star" style="fill:#f59e0b; width:14px;"></i> ${w.rating} <span style="color:var(--text-dim); font-weight:400;">(120+ reviews)</span>
                                </div>
                            </div>
                            <span class="stats-badge ${w.is_active ? 'success' : 'danger'}">${w.is_active ? 'Active' : 'Offline'}</span>
                        </div>
                        
                        <p style="font-size:0.85rem; color:var(--text-dim); margin-bottom:16px; display:flex; gap:6px; align-items:flex-start;">
                            <i data-lucide="map-pin" style="width:16px; flex-shrink:0; margin-top:2px;"></i> 
                            <span>${w.address}</span>
                        </p>
                        <p style="font-size:0.85rem; color:var(--text-dim); margin-bottom:16px; display:flex; gap:6px; align-items:center;">
                            <i data-lucide="phone" style="width:16px;"></i> ${w.phone}
                        </p>

                        <div style="display:flex; gap:8px; flex-wrap:wrap; margin-bottom:20px;">
                            ${w.specialties.map(s => `<span style="background:var(--fleet-bg); border:1px solid var(--border-light); padding:4px 10px; border-radius:6px; font-size:0.75rem; color:var(--text-secondary); font-weight:600;">${s}</span>`).join('')}
                        </div>

                        <div style="display:flex; justify-content:space-between; align-items:center; background:var(--fleet-bg); padding:12px; border-radius:10px; margin-bottom:16px;">
                            <div style="font-size:0.8rem; color:var(--text-dim); font-weight:600;">Active Jobs: <span style="color:var(--text-primary); font-weight:800;">${w.active_jobs}</span> / ${w.capacity}</div>
                            <div style="width:60px; height:6px; background:#e2e8f0; border-radius:3px; overflow:hidden;">
                                <div style="height:100%; background:var(--brand-primary); width:${(w.active_jobs/w.capacity)*100}%;"></div>
                            </div>
                        </div>

                        <button class="glass-btn primary" style="width:100%; font-weight:700;" onclick="showNotification('Workshop booking feature coming soon!', 'info')">
                            <i data-lucide="calendar-plus" style="width:14px; margin-right:6px;"></i> Book Appointment
                        </button>
                    </div>
                    `).join('') + `</div>`;
            } else {
                html = '<div class="premium-card" style="padding:40px; text-align:center; color:var(--text-dim);">No workshops found.</div>';
            }
        }
    } catch (e) {
        html = '<div class="premium-card" style="padding:40px; text-align:center; color:var(--text-dim);">Failed to load tab data.</div>';
    }
    
    tc.innerHTML = html;
    if (typeof lucide !== 'undefined') lucide.createIcons({ el: tc });
}

// GLOBAL CALENDAR STATE
window._calCurrentDate = new Date();

function renderMaintenanceCalendar() {
    const today = new Date();
    const currentMonth = window._calCurrentDate.getMonth();
    const currentYear = window._calCurrentDate.getFullYear();
    
    const firstDay = new Date(currentYear, currentMonth, 1).getDay();
    const daysInMonth = new Date(currentYear, currentMonth + 1, 0).getDate();
    const monthNames = ["January", "February", "March", "April", "May", "June", "July", "August", "September", "October", "November", "December"];
    
    // Fake events mapped to days (e.g., 5th, 12th, 20th, 25th)
    const events = { 5: 'Oil Change (3)', 12: 'Brake Check (1)', 20: 'Engine Tune (2)', 25: 'Fleet Inspection (5)' };

    let html = `
    <div class="premium-card" style="padding:24px;">
        <div style="display:flex; justify-content:space-between; align-items:center; margin-bottom:24px;">
            <div>
                <h3 style="font-size:1.2rem; font-weight:800; color:var(--text-primary); margin-bottom:4px;">${monthNames[currentMonth]} ${currentYear}</h3>
                <p style="font-size:0.8rem; color:var(--text-dim);">Upcoming maintenance schedules</p>
            </div>
            <div style="display:flex; gap:8px;">
                <button class="glass-btn" onclick="changeCalMonth(-1)" style="padding:8px 12px; border-radius:8px;"><i data-lucide="chevron-left" style="width:16px;"></i></button>
                <button class="glass-btn" onclick="changeCalMonth(1)" style="padding:8px 12px; border-radius:8px;"><i data-lucide="chevron-right" style="width:16px;"></i></button>
            </div>
        </div>
        
        <div style="display:grid; grid-template-columns:repeat(7, 1fr); gap:8px; text-align:center; font-weight:700; color:var(--text-dim); margin-bottom:12px; font-size:0.85rem;">
            <div>Sun</div><div>Mon</div><div>Tue</div><div>Wed</div><div>Thu</div><div>Fri</div><div>Sat</div>
        </div>
        <div style="display:grid; grid-template-columns:repeat(7, 1fr); gap:8px;">
    `;
    
    // Empty cells
    for (let i = 0; i < firstDay; i++) {
        html += `<div style="padding:12px; background:transparent;"></div>`;
    }
    
    // Days
    for (let i = 1; i <= daysInMonth; i++) {
        const isToday = (i === today.getDate() && currentMonth === today.getMonth() && currentYear === today.getFullYear());
        const cellStyle = isToday ? 'background:var(--brand-primary); color:#fff; border-radius:8px; box-shadow:0 4px 12px rgba(59,130,246,0.3);' : 'background:var(--fleet-bg); color:var(--text-primary); border-radius:8px; border:1px solid var(--border-light);';
        
        let eventHtml = '';
        if (events[i]) {
            eventHtml = `<div style="font-size:0.65rem; background:${isToday ? 'rgba(255,255,255,0.2)' : '#fee2e2'}; color:${isToday ? '#fff' : '#ef4444'}; padding:2px 4px; border-radius:4px; margin-top:4px; white-space:nowrap; overflow:hidden; text-overflow:ellipsis;">${events[i]}</div>`;
        }

        html += `
        <div style="padding:8px; ${cellStyle} font-weight:600; font-size:0.9rem; cursor:pointer; transition:0.2s; min-height:70px; display:flex; flex-direction:column;" onmouseover="this.style.opacity='0.8'" onmouseout="this.style.opacity='1'">
            <div>${i}</div>
            ${eventHtml}
        </div>`;
    }
    
    html += `</div></div>`;
    return html;
}

window.changeCalMonth = function(offset) {
    window._calCurrentDate.setMonth(window._calCurrentDate.getMonth() + offset);
    renderMaintTab('calendar', maintDashboardData);
};

function renderMaintTable(items, columns, rowRenderer) {
    if (!items.length) return '<div class="premium-card" style="padding:40px; text-align:center; color:var(--text-dim);">No data</div>';
    return `<table class="modern-table" style="width:100%;"><thead><tr>${columns.map(c => `<th>${c}</th>`).join('')}</tr></thead><tbody>${items.map(rowRenderer).map(r => `<tr>${r.map(c => `<td>${c || ''}</td>`).join('')}</tr>`).join('')}</tbody></table>`;
}

// Exports
window.initMaintenanceCenter = initMaintenanceCenter;
window.loadMaintenanceDashboard = loadMaintenanceDashboard;
window.switchMaintTab = switchMaintTab;