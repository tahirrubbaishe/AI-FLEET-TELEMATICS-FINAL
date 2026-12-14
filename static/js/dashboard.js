// ==========================================
// DASHBOARD MODULE (dashboard.js)
// ==========================================

let isDashboardLoading = false;
let fuelMaintChartInstance = null;
let fleetStatusDonutChart = null;
let kpiTripsChart = null;
let matrixSearchTerm = '';
let matrixStatusFilter = '';

// ==========================================
// 1. MAIN FETCH & INIT
// ==========================================
async function loadDashboardData() {
    if (!authToken) return;
    
    if (isDashboardLoading) return;
    isDashboardLoading = true;
    
    // Loading states initialize karein
    const totalLoadingEl = document.getElementById('kpi-total-v2-loading');
    const totalValueEl = document.getElementById('kpi-total-v2-value');
    const totalErrorEl = document.getElementById('kpi-total-v2-error');
    if (totalLoadingEl && totalValueEl && totalErrorEl) {
        totalLoadingEl.style.display = 'inline-block';
        totalValueEl.style.display = 'none';
        totalErrorEl.style.display = 'none';
    }
    
    try {
        const summaryResp = await fetch('/api/analytics/summary', { headers: authHeaders() });
        if (handlePortalSessionExpired(summaryResp)) return;
        if (!summaryResp.ok) throw new Error(`Analytics Fetch Failed: ${summaryResp.status}`);

        const summaryData = await summaryResp.json();
        const raw = summaryData.kpis || summaryData;

        // Vehicles fetch karein
        const vehiclesResp = await fetch('/api/v1/vehicles/live?limit=5000', { headers: authHeaders() });
        if (handlePortalSessionExpired(vehiclesResp)) return;
        if (!vehiclesResp.ok) throw new Error(`Vehicles Fetch Failed: ${vehiclesResp.status}`);

        const vehiclesData = await vehiclesResp.json();
        const vehicles = Array.isArray(vehiclesData) ? vehiclesData : [];
        window.latestVehicles = vehicles; // Global access for map/filters
        window._cachedFleetVehicles = vehicles;

        // Data process karein
        let moving = summaryData.kpis?.moving || 0;
        try {
            const statsResp = await fetch('/api/v1/stats/summary', { headers: authHeaders() });
            if (statsResp.ok) {
                const statsData = await statsResp.json();
                moving = statsData.moving || moving;
            }
        } catch (e) {}

        const k = {
            total: raw.total || raw.total_vehicles || vehicles.length || 0,
            online: raw.active || raw.online || 0,
            moving: moving,
            stationary: raw.idle || raw.stationary || 0,
            offline: raw.stale || raw.offline || 0,
            overspeed: raw.overspeed || 0
        };

        // KPI Cards Update
        animateCounter('kpi-total-v2', k.total);
        animateCounter('kpi-online-v2', k.online);
        animateCounter('kpi-moving-v2', k.moving);
        animateCounter('kpi-offline-v2', k.offline);

        const calcPct = (val) => k.total > 0 ? Math.round((val / k.total) * 100) : 0;
        const setPct = (id, val) => { const el = document.getElementById(id); if (el) el.innerText = `${calcPct(val)}%`; };
        setPct('kpi-online-pct', k.online);
        setPct('kpi-moving-pct', k.moving);
        setPct('kpi-offline-pct', k.offline);

        // Donut Chart
        updateStatusDonutV2(k);
        
        // Insights (Bars)
        updateFleetInsights(k, summaryData);

        // Sparkline
        updateTripsSparkline();

        // Asset Matrix
        renderDashV2Matrix(vehicles);

        // Naye Widgets Load Karein (Fuel vs Maint, Top Drivers)
        loadNewDashboardWidgets();

        isDashboardLoading = false;

    } catch (e) {
        console.error("Dashboard Engine Failure:", e);
        if (typeof showNotification === 'function') showNotification("Critical engine sync error.", "error");
        
        const totalLoadingEl = document.getElementById('kpi-total-v2-loading');
        const totalValueEl = document.getElementById('kpi-total-v2-value');
        const totalErrorEl = document.getElementById('kpi-total-v2-error');
        if (totalLoadingEl && totalValueEl && totalErrorEl) {
            totalLoadingEl.style.display = 'none';
            totalValueEl.style.display = 'none';
            totalErrorEl.style.display = 'inline-block';
            if (typeof lucide !== 'undefined') lucide.createIcons({ el: totalErrorEl });
        }
        isDashboardLoading = false;
    }
}

// ==========================================
// 2. NAYA WIDGETS LOGIC (Fuel vs Maint & Top Drivers)
// ==========================================
function loadNewDashboardWidgets() {
    loadTopDrivers();
    loadFuelVsMaintenanceChart();
}

async function loadTopDrivers() {
    const container = document.getElementById('topDriversList');
    if (!container) return;

    try {
        const res = await fetch('/api/analytics/driver/leaderboard?days=30', { headers: authHeaders() });
        
        // Agar API backend mein nahi hai (404), toh crash na ho
        if (!res.ok) {
            container.innerHTML = '<div style="text-align: center; color: var(--text-dim); font-size: 0.85rem; padding: 20px;">No driver data available (API Offline)</div>';
            return;
        }
        
        const drivers = await res.json();
        
        if (!drivers || drivers.length === 0) {
            container.innerHTML = '<div style="text-align: center; color: var(--text-dim); font-size: 0.85rem; padding: 20px;">No driver data found</div>';
            return;
        }

        container.innerHTML = drivers.slice(0, 5).map((d, index) => {
            const initials = (d.name || 'D').substring(0, 2).toUpperCase();
            const colors = ['#3b82f6', '#8b5cf6', '#ec4899', '#f43f5e', '#f97316'];
            const bgColor = colors[index % colors.length];
            
            return `
            <div style="display: flex; align-items: center; justify-content: space-between; border-bottom: 1px solid var(--border-light); padding-bottom: 8px;">
                <div style="display: flex; align-items: center; gap: 12px;">
                    <div style="width: 40px; height: 40px; border-radius: 50%; background: ${bgColor}20; color: ${bgColor}; display: flex; align-items: center; justify-content: center; font-weight: 700; font-size: 1.1rem;">
                        ${initials}
                    </div>
                    <div>
                        <div style="font-weight: 600; font-size: 0.9rem; color: var(--text-primary);">${d.name || 'Unknown'}</div>
                        <div style="font-size: 0.75rem; color: var(--brand-primary); cursor: pointer;" onclick="switchView('driver')">Visit Profile</div>
                    </div>
                </div>
                <div style="font-size: 1.2rem; font-weight: 800; color: var(--text-primary);">${d.score || 0}</div>
            </div>`;
        }).join('');
    } catch (e) {
        container.innerHTML = '<div style="text-align: center; color: var(--text-dim); font-size: 0.85rem; padding: 20px;">Failed to load drivers</div>';
    }
}

function loadFuelVsMaintenanceChart() {
    // 500ms delay taake DOM size le sake
    setTimeout(() => {
        const canvas = document.getElementById('fuelMaintenanceChart');
        if (!canvas || typeof Chart === 'undefined') return;

        const labels = ['Apr 7', 'Apr 8', 'Apr 9', 'Apr 10', 'Apr 11', 'Apr 12'];
        const maintenanceCost = [30000, 85000, 40000, 25000, 50000, 60000];
        const fuelCost = [50000, 45000, 55000, 60000, 40000, 90000];

        if (fuelMaintChartInstance) {
            fuelMaintChartInstance.destroy();
        }

        fuelMaintChartInstance = new Chart(canvas, {
            type: 'bar',
            data: {
                labels: labels,
                datasets: [
                    {
                        label: 'Maintenance',
                        data: maintenanceCost,
                        backgroundColor: '#14b8a6', 
                        borderRadius: 4,
                    },
                    {
                        label: 'Fuel Costs',
                        data: fuelCost,
                        backgroundColor: '#f43f5e', 
                        borderRadius: 4,
                    }
                ]
            },
            options: {
                responsive: true,
                maintainAspectRatio: false,
                plugins: {
                    legend: {
                        position: 'bottom',
                        labels: { usePointStyle: true, boxWidth: 8, padding: 20, color: 'var(--text-secondary)' }
                    }
                },
                scales: {
                    x: {
                        stacked: true,
                        grid: { display: false, drawBorder: false },
                        ticks: { color: 'var(--text-muted)' }
                    },
                    y: {
                        stacked: true,
                        grid: { color: 'var(--border-light)', drawBorder: false },
                        ticks: {
                            color: 'var(--text-muted)',
                            callback: function(value) {
                                return 'Rs. ' + (value / 1000) + 'k';
                            }
                        }
                    }
                }
            }
        });
    }, 500);
}

// ==========================================
// 3. UI UPDATES (Donut, Insights, Sparkline)
// ==========================================
function updateStatusDonutV2(stats) {
    const ctx = document.getElementById('fleetStatusDonutChart');
    if (!ctx) return;

    const colors = ['#059669', '#3b82f6', '#d97706', '#dc2626'];
    const dataPoints = [stats.online, stats.moving, stats.stationary, stats.offline];
    
    const setTxt = (id, val) => { const el = document.getElementById(id); if(el) el.innerText = val; };
    setTxt('donut-total-val', stats.total);
    setTxt('legend-online', stats.online);
    setTxt('legend-moving', stats.moving);
    setTxt('legend-idle', stats.stationary);
    setTxt('legend-offline', stats.offline);

    if (fleetStatusDonutChart) {
        fleetStatusDonutChart.data.datasets[0].data = dataPoints;
        fleetStatusDonutChart.update();
    } else {
        fleetStatusDonutChart = new Chart(ctx, {
            type: 'doughnut',
            data: {
                labels: ['Online', 'Moving', 'Idle', 'Offline'],
                datasets: [{
                    data: dataPoints,
                    backgroundColor: colors,
                    hoverOffset: 25,
                    borderWidth: 4,
                    borderColor: 'transparent',
                    borderRadius: 10,
                    spacing: 2
                }]
            },
            options: {
                responsive: true,
                maintainAspectRatio: false,
                cutout: '82%',
                plugins: { 
                    legend: { display: false }, 
                    tooltip: { 
                        backgroundColor: '#111827',
                        titleFont: { size: 14, weight: 'bold' },
                        bodyFont: { size: 13 },
                        padding: 12,
                        cornerRadius: 12,
                        displayColors: true
                    }
                }
            }
        });
    }
}

function updateFleetInsights(k, data) {
    const availability = k.total > 0 ? Math.round(((k.online + k.moving + k.stationary) / k.total) * 100) : 0;
    const utilization = k.total > 0 ? Math.round((k.moving / k.total) * 100) : 0;
    const completion = k.total > 0 ? Math.round((k.online / k.total) * 100) : 0;

    const updateInsight = (id, val, barId) => {
        const el = document.getElementById(id);
        const bar = document.getElementById(barId);
        if (el) el.innerText = `${val}%`;
        if (bar) bar.style.width = `${val}%`;
    };

    updateInsight('insight-availability', availability, 'bar-availability');
    updateInsight('insight-utilization', utilization, 'bar-utilization');
    updateInsight('insight-completion', completion, 'bar-completion');
}

function updateTripsSparkline() {
    const ctx = document.getElementById('kpiTripsSparkline');
    if (!ctx) return;
    if (kpiTripsChart) kpiTripsChart.destroy();

    kpiTripsChart = new Chart(ctx, {
        type: 'line',
        data: {
            labels: [1,2,3,4,5,6,7],
            datasets: [{
                data: [5, 15, 10, 25, 20, 35, 30],
                borderColor: '#3b82f6',
                borderWidth: 3,
                fill: true,
                backgroundColor: 'rgba(59, 130, 246, 0.1)',
                tension: 0.4,
                pointRadius: 0
            }]
        },
        options: {
            responsive: true,
            maintainAspectRatio: false,
            plugins: { legend: { display: false }, tooltip: { enabled: false } },
            scales: { x: { display: false }, y: { display: false } }
        }
    });
}

// ==========================================
// 4. ASSET MATRIX
// ==========================================
function filterMatrixByStatus(status) {
    matrixStatusFilter = status;
    document.querySelectorAll('.matrix-filter-pill').forEach(pill => {
        const txt = pill.innerText.toLowerCase();
        pill.classList.toggle('active', (status === '' && txt === 'all') || txt === status);
    });
    filterMatrixTable();
}

function filterMatrixTable() {
    const searchEl = document.getElementById('matrix-search-input');
    const q = (searchEl?.value || '').toLowerCase();
    const s = matrixStatusFilter;
    
    const vehicles = window.latestVehicles || [];
    const filtered = vehicles.filter(v => {
        const name = (v.name || '').toLowerCase();
        const uniqueId = (v.uniqueId || '').toLowerCase();
        const matchesQ = !q || name.includes(q) || uniqueId.includes(q);
        
        const statusClass = typeof getVehicleStatus === 'function' ? getVehicleStatus(v).class : 'offline';
        const matchesS = !s || statusClass === s;
        return matchesQ && matchesS;
    });

    renderDashV2Matrix(filtered);
}

function renderDashV2Matrix(vehicles) {
    const body = document.getElementById('dash-v2-matrix-body');
    if (!body) return;

    const countEl = document.getElementById('matrix-asset-count');
    if (countEl) countEl.innerText = `${vehicles.length} Assets`;

    if (vehicles.length === 0) {
        body.innerHTML = `<tr><td colspan="4" style="text-align:center; padding:60px; color:var(--text-dim); font-weight:700;">No assets match your search criteria.</td></tr>`;
        return;
    }

    body.innerHTML = vehicles.slice(0, 50).map(v => {
        const statusInfo = typeof getVehicleStatus === 'function' ? getVehicleStatus(v) : { class: 'offline', label: 'Unknown' };
        const status = statusInfo.class;
        const displayName = typeof formatVehicleDisplayName === 'function' ? formatVehicleDisplayName(v) : (v.name || 'Unknown');
        const driverName = typeof formatDriverDisplayName === 'function' ? formatDriverDisplayName(v) : 'No Driver';

        return `
            <tr class="matrix-row-refined" onclick="if(typeof navigateToMap === 'function') navigateToMap(${v.id})">
                <td>
                    <div class="asset-identity">
                        <div class="asset-avatar status-${status}"><i data-lucide="truck"></i></div>
                        <div class="asset-info">
                            <span class="name">${displayName}</span>
                            <span class="imei">ID: ${v.uniqueId || 'N/A'}</span>
                        </div>
                    </div>
                </td>
                <td>
                    <div class="driver-cell">
                        <span class="driver-name">${driverName}</span>
                        <span class="driver-meta">${v.model || 'TELEMETRY'}</span>
                    </div>
                </td>
                <td>
                    <span class="status-pill-v2 ${status}">${statusInfo.label}</span>
                </td>
                <td class="td-actions">
                    <button class="view-btn-eye" onclick="event.stopPropagation(); if(typeof navigateToMap === 'function') navigateToMap(${v.id})" title="Focus on Map">
                        <i data-lucide="eye"></i>
                    </button>
                </td>
            </tr>
        `;
    }).join('');

    if (typeof lucide !== 'undefined') lucide.createIcons({ el: body });
}

// ==========================================
// 5. UTILITIES
// ==========================================
function animateCounter(id, target, duration = 1500) {
    const el = document.getElementById(id);
    if (!el) return;
    
    const loadingEl = document.getElementById(`${id}-loading`);
    const valueEl = document.getElementById(`${id}-value`);
    const errorEl = document.getElementById(`${id}-error`);
    
    if (id === 'kpi-total-v2' && loadingEl && valueEl && errorEl) {
        loadingEl.style.display = 'none';
        errorEl.style.display = 'none';
        valueEl.style.display = 'inline-block';
        valueEl.textContent = target;
        return;
    }
    
    const start = parseInt(el.innerText) || 0;
    const range = target - start;
    let startTime = null;

    function step(timestamp) {
        if (!startTime) startTime = timestamp;
        const progress = Math.min((timestamp - startTime) / duration, 1);
        el.innerText = Math.floor(progress * range + start);
        if (progress < 1) window.requestAnimationFrame(step);
    }
    window.requestAnimationFrame(step);
}

function toggleKpiExpansion(type) {
    const cards = document.querySelectorAll('.dash-v2-kpi-card');
    cards.forEach(c => {
        if (c.id === `kpi-card-${type}`) {
            c.classList.toggle('expanded');
        } else {
            c.classList.remove('expanded');
        }
    });
}

// Export functions to window
window.loadDashboardData = loadDashboardData;
window.toggleKpiExpansion = toggleKpiExpansion;
window.filterMatrixByStatus = filterMatrixByStatus;
window.filterMatrixTable = filterMatrixTable;