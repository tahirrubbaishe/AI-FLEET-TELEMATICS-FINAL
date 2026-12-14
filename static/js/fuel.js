// ==========================================
// FUEL ANALYTICS MODULE (fuel.js)
// ==========================================

let fuelTrendChart = null;
let fuelTimelineChart = null;
let currentFuelScope = 'org';
let currentFuelPricePKR = 272.89;
let _fuelSearchDebounce = null;

// 1. Initialize Fuel View
function initFuelAnalytics() {
    const trendCtx = document.getElementById('fuelConsumptionChart');
    const timelineCtx = document.getElementById('fuelTimelineChart');
    
    if (trendCtx && !fuelTrendChart) {
        fuelTrendChart = new Chart(trendCtx, {
            type: 'line',
            data: {
                labels: ['Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat', 'Sun'],
                datasets: [
                    { label: 'Consumption (L)', data: [], borderColor: '#0ea5e9', backgroundColor: 'rgba(14, 165, 233, 0.1)', fill: true, tension: 0.4 },
                    { label: 'Distance (KM)', data: [], borderColor: '#8b5cf6', backgroundColor: 'rgba(139, 92, 246, 0.1)', fill: true, tension: 0.4 }
                ]
            },
            options: { responsive: true, maintainAspectRatio: false, plugins: { title: { display: true, text: 'Loading...', color: '#64748b' } } }
        });
    }

    if (timelineCtx && !fuelTimelineChart) {
        fuelTimelineChart = new Chart(timelineCtx, {
            type: 'line',
            data: {
                labels: [],
                datasets: [{ label: 'Fuel Level %', data: [], borderColor: '#10b981', fill: false, stepped: false }]
            },
            options: { responsive: true, maintainAspectRatio: false, plugins: { title: { display: true, text: 'Loading...', color: '#64748b' } } }
        });
    }

    fetchLiveFuelPrices();
    if (typeof initFuelIntel === 'function') initFuelIntel();
    if (currentFuelScope === 'vehicle' && selectedVehicle) {
        updateFuelForSelected();
    } else {
        switchFuelScope('org');
    }
}

// 2. Fuel Scope Switcher (Org vs Vehicle)
function switchFuelScope(scope) {
    currentFuelScope = scope;
    const orgBtn = document.getElementById('fuel-scope-org');
    const vehicleBtn = document.getElementById('fuel-scope-vehicle');
    const selectorWrap = document.getElementById('fuel-vehicle-selector-wrap');
    const contextBadge = document.getElementById('fuel-asset-context');

    if (orgBtn) orgBtn.classList.toggle('active', scope === 'org');
    if (vehicleBtn) vehicleBtn.classList.toggle('active', scope === 'vehicle');

    if (scope === 'org') {
        if (selectorWrap) selectorWrap.style.display = 'none';
        if (contextBadge) contextBadge.innerText = 'Global Fleet Summary';
        loadOrgFuelAnalytics();
    } else {
        if (selectorWrap) selectorWrap.style.display = 'block';
        if (contextBadge) contextBadge.innerText = 'Vehicle Level';
        const searchInput = document.getElementById('fuel-vehicle-search');
        if (searchInput) { searchInput.value = ''; searchInput.focus(); }
    }
}

// 3. Search & Select Vehicle for Fuel
function searchFuelVehicle(query) {
    const container = document.getElementById('fuel-search-results');
    if (!container) return;
    clearTimeout(_fuelSearchDebounce);
    _fuelSearchDebounce = setTimeout(() => {
        fetch(`/api/analytics/driver/search?q=${encodeURIComponent(query || '')}`, { headers: { 'Authorization': `Bearer ${authToken}` } })
            .then(r => r.ok ? r.json() : [])
            .then(devices => {
                if (!devices || !devices.length) {
                    container.innerHTML = '<div style="padding:12px; color:#94a3b8; font-size:0.8rem;">No vehicles found</div>';
                    container.style.display = 'block';
                    return;
                }
                container.innerHTML = devices.map(d => {
                    const statusColor = d.status === 'online' ? '#10b981' : d.status === 'offline' ? '#ef4444' : '#94a3b8';
                    const onclick = d.id ? `selectFuelVehicle(${d.id}, '${(d.name||'').replace(/'/g,"\\'")}', 'traccar')` : `selectFuelVehicle(null, '${(d.name||'').replace(/'/g,"\\'")}', 'fleet_alerts')`;
                    return `<div class="fuel-search-item" onclick="${onclick}" style="padding:8px 12px; cursor:pointer; border-bottom:1px solid #f1f5f9; display:flex; align-items:center; gap:8px;" onmouseover="this.style.background='#f0f4ff'" onmouseout="this.style.background=''">
                        <span style="width:8px; height:8px; border-radius:50%; background:${statusColor}; flex-shrink:0;"></span>
                        <div style="flex:1; min-width:0;"><div style="font-weight:600; font-size:0.82rem; color:#1e293b; white-space:nowrap; overflow:hidden; text-overflow:ellipsis;">${d.name || d.id}</div></div>
                    </div>`;
                }).join('');
                container.style.display = 'block';
            });
    }, 200);
}

function selectFuelVehicle(deviceId, name, source) {
    const input = document.getElementById('fuel-vehicle-search');
    const container = document.getElementById('fuel-search-results');
    if (input) input.value = name || '';
    if (container) container.style.display = 'none';
    const badge = document.getElementById('fuel-asset-context');
    if (badge) badge.innerText = name || deviceId;
    
    if (deviceId) {
        window._selectedFuelDeviceId = deviceId;
        updateFuelForSelected();
    }
}

document.addEventListener('click', function(e) {
    if (!e.target.closest('#fuel-vehicle-selector-wrap')) {
        const c = document.getElementById('fuel-search-results');
        if (c) c.style.display = 'none';
    }
});

// 4. API Calls & UI Updates
async function fetchLiveFuelPrices() {
    try {
        const resp = await fetch('/api/analytics/fuel-prices', { headers: { 'Authorization': `Bearer ${authToken}` } });
        if (!resp.ok) return;
        const data = await resp.json();
        if (data.prices && data.prices.Petrol) {
            currentFuelPricePKR = data.prices.Petrol;
            const priceEl = document.getElementById('fuel-live-price');
            if (priceEl) priceEl.innerText = `Rs. ${currentFuelPricePKR.toFixed(2)}`;
            const syncBadge = document.getElementById('fuel-sync-badge');
            if (syncBadge) { syncBadge.innerText = 'Last Synced: Just Now'; syncBadge.className = 'stats-badge success'; }
        }
    } catch (e) { console.error("Fuel Price Sync Error:", e); }
}

async function loadOrgFuelAnalytics() {
    try {
        const resp = await fetch('/api/analytics/fuel/organization/summary', { headers: { 'Authorization': `Bearer ${authToken}` } });
        if (!resp.ok) throw new Error('Org fuel fetch failed');
        const data = await resp.json();
        applyFuelDataToUI(data, true);
    } catch (e) { console.warn('Org fuel analytics error:', e); }
}

function applyFuelDataToUI(data, isOrgMode) {
    const setTxt = (id, txt) => { const el = document.getElementById(id); if (el) el.innerText = txt; };
    
    setTxt('fuel-total-cost', `Rs. ${(data.total_cost_pkr || 0).toLocaleString()}`);
    setTxt('fuel-live-level', isOrgMode ? `${data.device_count || 0} Vehicles` : `${(data.fuel_level_percent ?? 0).toFixed(1)}%`);
    setTxt('fuel-idle-cost', `Rs. ${(data.idle_breakdown?.idle_cost || 0).toLocaleString()}`);

    if (fuelTrendChart) {
        const history = data.history || [];
        fuelTrendChart.data.labels = history.map(h => h.time);
        fuelTrendChart.data.datasets[0].data = history.map(h => h.consumption);
        fuelTrendChart.data.datasets[1].data = history.map(h => h.distance);
        fuelTrendChart.options.plugins.title.text = isOrgMode ? 'Fleet Fuel Consumption (7d)' : 'Vehicle Consumption';
        fuelTrendChart.update();
    }

    const stationBody = document.getElementById('fuel-station-body');
    const logs = data.station_logs || [];
    if (stationBody) {
        stationBody.innerHTML = logs.length === 0
            ? '<tr><td colspan="5" style="text-align:center;color:var(--text-dim);padding:24px;">No fuel station visits recorded</td></tr>'
            : logs.map(log => `<tr><td>${log.time}</td><td>${log.station || 'Unknown'}</td><td>${log.duration || '--'}</td><td>${(log.liters || 0).toFixed(1)} L</td><td>Rs. ${(log.cost || 0).toLocaleString()}</td></tr>`).join('');
    }
}

async function updateFuelForSelected() {
    const deviceId = window._selectedFuelDeviceId || (selectedVehicle && selectedVehicle.id);
    if (!deviceId || !fuelTrendChart) return;

    try {
        const resp = await fetch(`/api/analytics/fuel/${deviceId}`, { headers: { 'Authorization': `Bearer ${authToken}` } });
        if (!resp.ok) throw new Error("Fuel Analytics Fetch Failed");
        const data = await resp.json();
        applyFuelDataToUI(data, false);
        
        const setTxt = (id, txt) => { const el = document.getElementById(id); if (el) el.innerText = txt; };
        setTxt('fuel-live-level', `${(data.fuel_level_percent ?? 0).toFixed(1)}%`);

        const tableBody = document.getElementById('fuel-station-body');
        if (tableBody && data.station_logs && data.station_logs.length > 0) {
            tableBody.innerHTML = data.station_logs.map(l => `<tr><td>${l.time}</td><td>${l.brand} <small>${l.branch}</small></td><td>${l.duration}</td><td style="color:#10b981;">+${l.liters} L</td><td>Rs. ${l.cost.toLocaleString()}</td></tr>`).join('');
        }
    } catch (e) { console.error("Fuel Update Error:", e); }
}

// Exports
window.initFuelAnalytics = initFuelAnalytics;
window.switchFuelScope = switchFuelScope;
window.searchFuelVehicle = searchFuelVehicle;
window.selectFuelVehicle = selectFuelVehicle;