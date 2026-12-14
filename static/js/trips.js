// ==========================================
// TRIPS HISTORY MODULE (trips.js)
// ==========================================

let _tripsCache = [];

function initTripsView() {
    const now = new Date();
    const lastWeek = new Date();
    lastWeek.setDate(now.getDate() - 1); // Default 1 day for speed
    
    const toLocalISO = (date) => {
        const offset = date.getTimezoneOffset() * 60000;
        return new Date(date.getTime() - offset).toISOString().slice(0, 16);
    };
    
    const fromInput = document.getElementById('trip-filter-from');
    const toInput = document.getElementById('trip-filter-to');
    
    if (fromInput && !fromInput.value) fromInput.value = toLocalISO(lastWeek);
    if (toInput && !toInput.value) toInput.value = toLocalISO(now);

    loadTripsVehicleDropdown();
}

async function loadTripsVehicleDropdown() {
    const select = document.getElementById('trip-filter-vehicle');
    if (!select) return;
    
    select.innerHTML = '<option value="">Loading vehicles...</option>';

    try {
        const res = await fetch('/api/v1/vehicles/live?limit=5000', { headers: authHeaders() });
        if (res.ok) {
            const data = await res.json();
            // Ensure data is an array (live endpoint returns list directly)
            const vehicles = Array.isArray(data) ? data : (data.vehicles || []);
            
            if (vehicles.length === 0) {
                select.innerHTML = '<option value="">No vehicles found</option>';
                return;
            }

            // Fallback for missing function
            const getVehName = (v) => {
                if (typeof formatVehicleDisplayName === 'function') return formatVehicleDisplayName(v);
                return v.name || v.plate_number || `Device ${v.uniqueId || v.id}`;
            };

            select.innerHTML = '<option value="">Select a Vehicle...</option>' + 
                vehicles.map(v => `<option value="${v.id}">${getVehName(v)}</option>`).join('');
        } else {
            select.innerHTML = '<option value="">Error loading vehicles</option>';
        }
    } catch(e) { 
        console.error('Error loading vehicles for dropdown', e);
        select.innerHTML = '<option value="">Error loading vehicles</option>';
    }
}

async function loadTripsHistory() {
    const tbody = document.getElementById('trips-table-body');
    if (!tbody) return;

    const from = document.getElementById('trip-filter-from').value;
    const to = document.getElementById('trip-filter-to').value;
    const vehicleId = document.getElementById('trip-filter-vehicle').value;

    // SAFETY CHECK: Do not allow "All Vehicles" to crash the server
    if (!vehicleId) {
        tbody.innerHTML = `
            <tr>
                <td colspan="8" style="text-align:center; padding:40px;">
                    <i data-lucide="info" style="width:32px; height:32px; color:var(--brand-primary); opacity:0.5; margin-bottom:12px;"></i>
                    <h4 style="font-weight:700; color:var(--text-primary); margin-bottom:4px;">Please select a specific vehicle</h4>
                    <p style="color:var(--text-dim); font-size:0.85rem;">Fetching trips for all vehicles at once is too heavy and may crash the server. <br> Please select a vehicle from the filter above.</p>
                </td>
            </tr>`;
        if(typeof lucide !== 'undefined') lucide.createIcons({root: tbody});
        return;
    }

    tbody.innerHTML = '<tr><td colspan="8" style="text-align:center; padding:40px; color:var(--text-dim);"><i data-lucide="loader" class="spin" style="margin-bottom:8px;"></i><br>Fetching trips for selected vehicle...</td></tr>';
    if(typeof lucide !== 'undefined') lucide.createIcons({root: tbody});

    try {
        let url = `/api/v1/vehicles/trips?from=${encodeURIComponent(new Date(from).toISOString())}&to=${encodeURIComponent(new Date(to).toISOString())}&deviceId=${vehicleId}`;
        const res = await fetch(url, { headers: authHeaders() });
        
        if (!res.ok) throw new Error('Backend returned an error');
        const data = await res.json();
        _tripsCache = data.trips || [];
        
        renderTripsTable(_tripsCache);
    } catch (e) {
        tbody.innerHTML = `
            <tr>
                <td colspan="8" style="text-align:center; padding:40px; color:var(--brand-danger);">
                    <i data-lucide="alert-triangle" style="width:32px; height:32px; margin-bottom:12px;"></i>
                    <h4 style="font-weight:700; margin-bottom:4px;">Error Loading Trips</h4>
                    <p style="font-size:0.85rem; color:var(--text-dim);">${e.message || 'Network error or Timeout'}</p>
                </td>
            </tr>`;
        if(typeof lucide !== 'undefined') lucide.createIcons({root: tbody});
    }
}

function applyTripFilters() {
    loadTripsHistory();
}

function renderTripsTable(trips) {
    const tbody = document.getElementById('trips-table-body');
    if (!tbody) return;

    if (!trips || trips.length === 0) {
        tbody.innerHTML = '<tr><td colspan="8" style="text-align:center; padding:40px; color:var(--text-dim);">No trips found for this vehicle in the selected period.</td></tr>';
        return;
    }

    tbody.innerHTML = trips.map((t, index) => {
        const startTime = t.startTime ? new Date(t.startTime).toLocaleString() : 'N/A';
        const vehicle = t.deviceName || t.vehicleName || 'Unknown';
        const driver = t.driverName || 'Unassigned';
        const startAddr = t.startAddress || 'N/A';
        const endAddr = t.endAddress || 'N/A';
        const distance = t.distance ? (t.distance / 1000).toFixed(2) + ' km' : '0 km';
        const duration = t.duration ? formatDuration(t.duration) : 'N/A';

        return `
            <tr style="border-bottom:1px solid var(--border-light);">
                <td style="padding:12px 8px; font-weight:600; color:var(--text-primary);">${startTime}</td>
                <td style="padding:12px 8px; font-weight:700; color:var(--brand-primary);">${vehicle}</td>
                <td style="padding:12px 8px;">${driver}</td>
                <td style="padding:12px 8px; max-width:200px; white-space:nowrap; overflow:hidden; text-overflow:ellipsis;" title="${startAddr}">${startAddr}</td>
                <td style="padding:12px 8px; max-width:200px; white-space:nowrap; overflow:hidden; text-overflow:ellipsis;" title="${endAddr}">${endAddr}</td>
                <td style="padding:12px 8px; font-weight:600;">${distance}</td>
                <td style="padding:12px 8px;">${duration}</td>
                <td style="padding:12px 8px;">
                    <button onclick="playbackTripFromHistory(${t.deviceId}, '${t.startTime}', '${t.endTime}', '${vehicle}')" class="glass-btn primary" style="padding:6px 12px; font-size:0.75rem; border-radius:6px; font-weight:700;">
                        <i data-lucide="play" style="width:12px; margin-right:4px;"></i> View Route
                    </button>
                </td>
            </tr>
        `;
    }).join('');
    if(typeof lucide !== 'undefined') lucide.createIcons({root: tbody});
}

function formatDuration(ms) {
    const totalMins = Math.floor(ms / 60000);
    const hrs = Math.floor(totalMins / 60);
    const mins = totalMins % 60;
    return `${hrs}h ${mins}m`;
}

function playbackTripFromHistory(deviceId, startTime, endTime, vehicleName) {
    localStorage.setItem('_pendingTripPlayback', JSON.stringify({
        deviceId: deviceId,
        start: startTime,
        end: endTime,
        name: vehicleName
    }));
    switchView('map');
    setTimeout(() => {
        if (typeof autoLoadTripFromHistory === 'function') {
            autoLoadTripFromHistory();
        }
    }, 500);
}


// NAYA FUNCTION: Search Bar ke liye
function filterTripsHistory() {
    const searchTerm = (document.getElementById('trip-search-input')?.value || '').toLowerCase();
    if (!searchTerm) {
        renderTripsTable(_tripsCache); // Agar search khali hai toh sab wapas dikhao
        return;
    }
    const filtered = _tripsCache.filter(t => {
        const veh = (t.deviceName || t.vehicleName || '').toLowerCase();
        const drv = (t.driverName || '').toLowerCase();
        const start = (t.startAddress || '').toLowerCase();
        const end = (t.endAddress || '').toLowerCase();
        return veh.includes(searchTerm) || drv.includes(searchTerm) || start.includes(searchTerm) || end.includes(searchTerm);
    });
    renderTripsTable(filtered);
}

 
window.initTripsView = initTripsView;
window.loadTripsHistory = loadTripsHistory;
window.applyTripFilters = applyTripFilters;
window.playbackTripFromHistory = playbackTripFromHistory;
window.filterTripsHistory = filterTripsHistory;