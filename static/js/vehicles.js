// ==========================================
// VEHICLE MANAGEMENT MODULE (vehicles.js)
// ==========================================

let vehicleData = [];

// 1. Load Vehicle List (Merges Live Traccar Data + Database Registry)
async function loadVehicleList() {
    const tbody = document.getElementById('vehicle-list-tbody');
    if (!tbody) return;
    
    tbody.innerHTML = '<tr><td colspan="6" style="text-align:center; padding:40px;">Loading vehicles...</td></tr>';

    try {
        // Dono API's ek sath call karein
        const [liveResp, regResp] = await Promise.all([
            fetch('/api/v1/vehicles/live?limit=5000', { headers: authHeaders() }),
            fetch('/api/v1/vehicles?limit=5000', { headers: authHeaders() })
        ]);
        
        if (!liveResp.ok) throw new Error('Failed to load live vehicles');
        let liveData = await liveResp.json();
        
        let regData = { items: [] };
        if (regResp.ok) {
            regData = await regResp.json();
        }
        
        // Database data ko ek Map mein convert karein (Traccar Device ID ke hisaab se)
        const regMap = {};
        const regItems = regData.items || regData || [];
        if (Array.isArray(regItems)) {
            regItems.forEach(r => {
                if (r.traccar_device_id) {
                    regMap[String(r.traccar_device_id)] = r;
                }
            });
        }

        // Live Data mein Database ka VIN, Make, Model merge karein
        vehicleData = liveData.map(v => {
            const reg = regMap[String(v.id)];
            if (reg) {
                v.vin = reg.vin;
                v.make = reg.make;
                v.model = reg.model;
                v.registration = reg.registration;
            }
            return v;
        });
        
        updateVehicleKPIs(vehicleData);
        filterVehicleList();
        
    } catch (error) {
        console.error(error);
        tbody.innerHTML = '<tr><td colspan="6" style="text-align:center; padding:40px; color:var(--brand-danger);">Error loading vehicles.</td></tr>';
    }
}

// 2. Update KPIs
function updateVehicleKPIs(vehicles) {
    let moving = 0, offline = 0;
    vehicles.forEach(v => {
        const status = getVehicleStatus(v);
        if (status.class === 'moving') moving++;
        if (status.class === 'offline') offline++;
    });

    const setText = (id, val) => { const el = document.getElementById(id); if(el) el.textContent = val; };
    setText('veh-kpi-total', vehicles.length);
    setText('veh-kpi-active', moving);
    setText('veh-kpi-offline', offline);
}

// 3. Filter and Render Table
function filterVehicleList() {
    const tbody = document.getElementById('vehicle-list-tbody');
    if (!tbody || !vehicleData) return;

    const searchQ = (document.getElementById('veh-search-input')?.value || '').toLowerCase();
    const statusQ = document.getElementById('veh-status-filter')?.value || '';

    const filtered = vehicleData.filter(v => {
        const name = formatVehicleDisplayName(v).toLowerCase();
        const vin = (v.vin || v.attributes?.vin || '').toLowerCase();
        const imei = String(v.uniqueId || '').toLowerCase();
        const matchesSearch = !searchQ || name.includes(searchQ) || vin.includes(searchQ) || imei.includes(searchQ);
        
        const status = getVehicleStatus(v).class;
        const matchesStatus = !statusQ || status === statusQ;
        return matchesSearch && matchesStatus;
    });

    if (filtered.length === 0) {
        tbody.innerHTML = '<tr><td colspan="6" style="text-align:center; padding:40px; color:var(--text-dim);">No vehicles found.</td></tr>';
        return;
    }

    tbody.innerHTML = filtered.map(v => {
        const status = getVehicleStatus(v);
        const name = formatVehicleDisplayName(v);
        const driver = typeof formatDriverDisplayName === 'function' ? formatDriverDisplayName(v) : 'Unassigned';
        const lastSync = v.lastUpdate ? new Date(v.lastUpdate).toLocaleString() : 'Never';
        let badgeClass = status.class === 'alert' ? 'offline' : status.class;

        return `
            <tr style="cursor:pointer;" onclick="openVehicleProfile(${v.id})">
                <td>
                    <div style="font-weight:700; color:var(--text-primary);">${name}</div>
                    <div style="font-size:0.75rem; color:var(--text-dim);">VIN: ${v.vin || v.attributes?.vin || 'N/A'}</div>
                </td>
                <td>${driver}</td>
                <td><span class="lm-v-status-badge ${badgeClass}">${status.label}</span></td>
                <td style="font-size:0.8rem; color:var(--text-dim);">${lastSync}</td>
                <td style="font-family:monospace; font-size:0.8rem;">${v.uniqueId}</td>
                <td><button class="glass-btn" style="padding:4px 8px; font-size:0.75rem;" onclick="event.stopPropagation(); openVehicleProfile(${v.id})">View</button></td>
            </tr>
        `;
    }).join('');
}

// 4. Open Vehicle Detail Profile
function openVehicleProfile(id) {
    const vehicle = vehicleData.find(v => String(v.id) === String(id));
    if (!vehicle) return showNotification('Vehicle not found', 'error');

    window.currentDetailVehicleId = id;
    window.currentDetailVehicleData = vehicle;

    const name = formatVehicleDisplayName(vehicle);
    const status = getVehicleStatus(vehicle);
    
    document.getElementById('det-view-name').textContent = name;
    document.getElementById('det-view-vin').textContent = vehicle.vin || vehicle.attributes?.vin || 'N/A';
    document.getElementById('det-view-imei').textContent = vehicle.uniqueId;
    document.getElementById('det-view-speed').textContent = vehicle.speed ? vehicle.speed.toFixed(1) : '0';

    const badge = document.getElementById('det-view-status-badge');
    badge.textContent = status.label;
    badge.className = `lm-v-status-badge ${status.class === 'alert' ? 'offline' : status.class}`;

    document.getElementById('det-view-overview-status').textContent = status.label;
    document.getElementById('det-view-last-update').textContent = vehicle.lastUpdate ? new Date(vehicle.lastUpdate).toLocaleString() : 'Never';
    document.getElementById('det-view-ignition').textContent = vehicle.attributes?.ignition ? 'ON' : 'OFF';
    document.getElementById('det-view-location').textContent = `${vehicle.latitude?.toFixed(4)}, ${vehicle.longitude?.toFixed(4)}`;
    
    document.getElementById('det-view-tele-speed').textContent = `${vehicle.speed ? vehicle.speed.toFixed(1) : 0} km/h`;
    document.getElementById('det-view-battery').textContent = vehicle.attributes?.power ? `${vehicle.attributes.power}V` : 'N/A';
    document.getElementById('det-view-gps').textContent = vehicle.valid ? 'Active' : 'Lost';
    document.getElementById('det-view-gsm').textContent = vehicle.attributes?.rssi ? `${vehicle.attributes.rssi} dBm` : 'N/A';

    switchView('vehicle-detail');
}

function switchDetailTab(tab) {
    document.querySelectorAll('.detail-tab-btn').forEach(btn => {
        btn.classList.remove('active');
        btn.style.background = 'transparent';
        btn.style.color = 'var(--text-secondary)';
    });
    const activeBtn = document.querySelector(`.detail-tab-btn[onclick="switchDetailTab('${tab}')"]`);
    if (activeBtn) {
        activeBtn.classList.add('active');
        activeBtn.style.background = 'var(--brand-primary)';
        activeBtn.style.color = '#fff';
    }
    document.querySelectorAll('.detail-tab-pane').forEach(pane => pane.style.display = 'none');
    const activePane = document.getElementById(`tab-${tab}`);
    if (activePane) activePane.style.display = (tab === 'overview') ? 'grid' : 'block';

    // The Trips tab is loaded on demand, from the same endpoint the Trips History page uses.
    if (tab === 'trips') {
        initVehicleDetailTripFilters();
        loadVehicleDetailTrips();
    }
}

function initVehicleDetailTripFilters() {
    const fromEl = document.getElementById('det-trip-from');
    const toEl = document.getElementById('det-trip-to');
    if (!fromEl || !toEl) return;
    // Keep user-picked values if they already exist; otherwise default to the last 7 days.
    const toLocal = (d) => {
        const off = d.getTimezoneOffset() * 60000;
        return new Date(d.getTime() - off).toISOString().slice(0, 16);
    };
    if (!fromEl.value) {
        const from = new Date(Date.now() - 7 * 24 * 60 * 60 * 1000);
        fromEl.value = toLocal(from);
    }
    if (!toEl.value) {
        toEl.value = toLocal(new Date());
    }
}

// 4b. Trips & Route tab for the open vehicle
async function loadVehicleDetailTrips() {
    const tbody = document.getElementById('det-trips-body');
    if (!tbody) return;

    const deviceId = window.currentDetailVehicleId;
    if (!deviceId) {
        tbody.innerHTML = '<tr><td colspan="7" style="text-align:center; padding:32px; color:var(--text-dim);">No vehicle selected.</td></tr>';
        return;
    }

    // Range from the user's chosen From/To pickers (default to last 7 days).
    const from = new Date(document.getElementById('det-trip-from')?.value);
    const to = new Date(document.getElementById('det-trip-to')?.value);
    if (isNaN(from.getTime()) || isNaN(to.getTime())) {
        tbody.innerHTML = '<tr><td colspan="7" style="text-align:center; padding:32px; color:var(--brand-danger);">Please choose a valid From and To date.</td></tr>';
        return;
    }
    if (from > to) {
        tbody.innerHTML = '<tr><td colspan="7" style="text-align:center; padding:32px; color:var(--brand-danger);">"From" must be before "To".</td></tr>';
        return;
    }

    tbody.innerHTML = '<tr><td colspan="7" style="text-align:center; padding:32px; color:var(--text-dim);"><i data-lucide="loader" style="margin-bottom:8px;"></i><br>Loading trips...</td></tr>';
    if (typeof lucide !== 'undefined') lucide.createIcons({ root: tbody });

    const params = new URLSearchParams({
        from: from.toISOString(),
        to: to.toISOString(),
        deviceId: String(deviceId)
    });

    try {
        const res = await fetch(`/api/v1/vehicles/trips?${params.toString()}`, { headers: authHeaders() });
        if (!res.ok) throw new Error(`Server error (${res.status})`);
        const data = await res.json();
        const trips = Array.isArray(data.trips) ? data.trips : [];

        if (trips.length === 0) {
            tbody.innerHTML = '<tr><td colspan="7" style="text-align:center; padding:32px; color:var(--text-dim);">No trips found for this vehicle in the selected range.</td></tr>';
            return;
        }

        tbody.innerHTML = trips.map(t => {
            const startTime = t.startTime ? new Date(t.startTime).toLocaleString() : 'N/A';
            const endTime = t.endTime ? new Date(t.endTime).toLocaleString() : 'N/A';
            const distance = t.distance ? (t.distance / 1000).toFixed(2) + ' km' : '0 km';
            const duration = (t.duration && typeof formatDuration === 'function') ? formatDuration(t.duration) : 'N/A';
            const startAddr = t.startAddress || 'N/A';
            const endAddr = t.endAddress || 'N/A';
            const safeName = String(t.deviceName || t.vehicleName || 'Vehicle').replace(/'/g, '');

            return `
                <tr style="border-bottom:1px solid var(--border-light);">
                    <td style="padding:10px 8px; font-weight:600; color:var(--text-primary);">${startTime}</td>
                    <td style="padding:10px 8px;">${endTime}</td>
                    <td style="padding:10px 8px; font-weight:700; color:var(--brand-primary);">${distance}</td>
                    <td style="padding:10px 8px;">${duration}</td>
                    <td style="padding:10px 8px; max-width:180px; white-space:nowrap; overflow:hidden; text-overflow:ellipsis;" title="${startAddr}">${startAddr}</td>
                    <td style="padding:10px 8px; max-width:180px; white-space:nowrap; overflow:hidden; text-overflow:ellipsis;" title="${endAddr}">${endAddr}</td>
                    <td style="padding:10px 8px;">
                        <button onclick="playbackTripFromHistory(${t.deviceId}, '${t.startTime}', '${t.endTime}', '${safeName}')" class="glass-btn primary" style="padding:6px 12px; font-size:0.75rem; border-radius:6px; font-weight:700;">
                            <i data-lucide="play" style="width:12px; margin-right:4px;"></i> View Route
                        </button>
                    </td>
                </tr>`;
        }).join('');

        if (typeof lucide !== 'undefined') lucide.createIcons({ root: tbody });
    } catch (e) {
        console.error('Error loading vehicle trips:', e);
        tbody.innerHTML = `<tr><td colspan="7" style="text-align:center; padding:32px; color:var(--brand-danger);">Failed to load trips: ${e.message || 'network error'}</td></tr>`;
    }
}

function openReplayModalFromDetail() {
    if (!window.currentDetailVehicleId) return;
    if (typeof focState !== 'undefined') focState.selectedId = window.currentDetailVehicleId;
    switchView('map');
    setTimeout(() => {
        const v = window.latestVehicles?.find(veh => String(veh.id) === String(window.currentDetailVehicleId));
        if (v && map && typeof showLmPopup === 'function') {
            map.flyTo([v.latitude, v.longitude], 16, { duration: 1 });
            showLmPopup(v);
        }
    }, 600);
}

// ==========================================
// 5. ADD VEHICLE MODAL (With VIN Decode)
// ==========================================
function openAddVehicleModal() {
    if (document.getElementById('add-vehicle-modal-new')) return;

    const modal = document.createElement('div');
    modal.className = 'modal-overlay active';
    modal.id = 'add-vehicle-modal-new';
    modal.style.cssText = 'position:fixed;inset:0;background:rgba(0,0,0,0.55);z-index:10001;display:flex;align-items:center;justify-content:center;backdrop-filter:blur(4px);';
    
    modal.innerHTML = `
        <div class="modal-content" style="max-width:480px; border-radius:16px; overflow:hidden; background:var(--ds-bg-card, #1e293b); border:1px solid var(--border-light);">
            <div style="padding:20px 24px 16px; border-bottom:1px solid var(--border-light); display:flex; justify-content:space-between; align-items:center;">
                <div><h3 style="margin:0; font-size:1.1rem; font-weight:700; color:var(--text-primary);">Add New Vehicle</h3></div>
                <button onclick="closeAddVehicleModal()" style="background:none; border:none; color:var(--text-dim); cursor:pointer; font-size:1.4rem;">&times;</button>
            </div>
            <div style="padding:20px 24px;">
                
                <!-- VIN Decode Section -->
                <div style="background:rgba(37,99,235,0.05); border:1px dashed rgba(37,99,235,0.3); padding:12px; border-radius:8px; margin-bottom:16px;">
                    <label style="display:block; font-size:0.75rem; font-weight:700; color:var(--brand-primary); margin-bottom:6px;">Auto-fill with VIN (Optional)</label>
                    <div style="display:flex; gap:8px;">
                        <input id="new-veh-vin" type="text" placeholder="17-char VIN" maxlength="17" style="flex:1; padding:8px 12px; border-radius:6px; border:1px solid var(--border-strong); background:var(--fleet-bg); color:var(--text-primary); font-size:0.85rem;">
                        <button onclick="decodeVinFromInput()" class="glass-btn" style="padding:0 14px; font-size:0.8rem; background:var(--brand-primary); color:#fff; border:none;">Decode</button>
                    </div>
                </div>

                <div style="margin-bottom:14px;">
                    <label style="display:block; font-size:0.75rem; font-weight:700; color:var(--text-secondary); margin-bottom:6px;">Registration / Name *</label>
                    <input id="new-veh-reg" type="text" placeholder="e.g. LEA-1234" style="width:100%; padding:10px 12px; border-radius:8px; border:1px solid var(--border-strong); background:var(--fleet-bg); color:var(--text-primary); font-size:0.85rem;">
                </div>
                <div style="display:grid; grid-template-columns:1fr 1fr; gap:12px; margin-bottom:14px;">
                    <div>
                        <label style="display:block; font-size:0.75rem; font-weight:700; color:var(--text-secondary); margin-bottom:6px;">Make</label>
                        <input id="new-veh-make" type="text" placeholder="e.g. Toyota" style="width:100%; padding:10px 12px; border-radius:8px; border:1px solid var(--border-strong); background:var(--fleet-bg); color:var(--text-primary); font-size:0.85rem;">
                    </div>
                    <div>
                        <label style="display:block; font-size:0.75rem; font-weight:700; color:var(--text-secondary); margin-bottom:6px;">Model</label>
                        <input id="new-veh-model" type="text" placeholder="e.g. Hilux" style="width:100%; padding:10px 12px; border-radius:8px; border:1px solid var(--border-strong); background:var(--fleet-bg); color:var(--text-primary); font-size:0.85rem;">
                    </div>
                </div>
                <div id="add-veh-error" style="display:none; margin-bottom:14px; padding:10px; border-radius:8px; background:rgba(239,68,68,0.1); color:#ef4444; font-size:0.8rem;"></div>
            </div>
            <div style="padding:0 24px 20px; display:flex; justify-content:flex-end; gap:10px;">
                <button onclick="closeAddVehicleModal()" class="glass-btn" style="padding:10px 16px; font-size:0.85rem;">Cancel</button>
                <button id="add-veh-submit-btn" onclick="submitNewVehicle()" class="glass-btn primary" style="padding:10px 20px; font-size:0.85rem;">Save Vehicle</button>
            </div>
        </div>
    `;
    document.body.appendChild(modal);
    setTimeout(() => document.getElementById('new-veh-reg')?.focus(), 100);
}

function closeAddVehicleModal() {
    const modal = document.getElementById('add-vehicle-modal-new');
    if (modal) modal.remove();
}

async function decodeVinFromInput() {
    const vinInput = document.getElementById('new-veh-vin');
    const vin = vinInput?.value.trim().toUpperCase();
    
    if (!vin || vin.length !== 17) {
        return showNotification('Please enter a valid 17-character VIN.', 'warning');
    }

    const btn = event.target;
    const origText = btn.textContent;
    btn.textContent = 'Decoding...';
    btn.disabled = true;

    try {
        const resp = await fetch(`/api/v1/vin/decode/${vin}`, { headers: authHeaders() });
        if (!resp.ok) throw new Error('Decode failed');
        
        const data = await resp.json();
        
        // Auto-fill form
        if (data.make) document.getElementById('new-veh-make').value = data.make;
        if (data.model) document.getElementById('new-veh-model').value = data.model;
        
        showNotification(`Decoded: ${data.make} ${data.model} (${data.year})`, 'success');
    } catch (e) {
        showNotification('VIN decode failed. Please check the VIN.', 'error');
    } finally {
        btn.textContent = origText;
        btn.disabled = false;
    }
}

async function submitNewVehicle() {
    const reg = document.getElementById('new-veh-reg').value.trim();
    const vin = document.getElementById('new-veh-vin').value.trim();
    const make = document.getElementById('new-veh-make').value.trim();
    const model = document.getElementById('new-veh-model').value.trim();
    const errEl = document.getElementById('add-veh-error');
    const btn = document.getElementById('add-veh-submit-btn');

    if (!reg) {
        if(errEl) { errEl.textContent = 'Registration is required.'; errEl.style.display = 'block'; }
        return;
    }

    if(btn) { btn.disabled = true; btn.textContent = 'Saving...'; }
    if(errEl) errEl.style.display = 'none';

    try {
        const payload = { registration: reg };
        if (vin) payload.vin = vin;
        if (make) payload.make = make;
        if (model) payload.model = model;

        const resp = await fetch('/api/v1/vehicles', {
            method: 'POST',
            headers: authHeaders(),
            body: JSON.stringify(payload)
        });

        const data = await resp.json().catch(() => ({}));

        if (resp.ok) {
            closeAddVehicleModal();
            showNotification(`Vehicle ${reg} added successfully!`, 'success');
            loadVehicleList();
        } else {
            if(errEl) { errEl.textContent = data.detail || 'Failed to add vehicle.'; errEl.style.display = 'block'; }
        }
    } catch (err) {
        if(errEl) { errEl.textContent = 'Server connection error.'; errEl.style.display = 'block'; }
    } finally {
        if(btn) { btn.disabled = false; btn.textContent = 'Save Vehicle'; }
    }
}

// ==========================================
// 6. EDIT VEHICLE MODAL
// ==========================================
function openEditVehicleModal() {
    const vehicle = window.currentDetailVehicleData;
    if (!vehicle) return;

    const modal = document.createElement('div');
    modal.className = 'modal-overlay active';
    modal.id = 'edit-vehicle-modal-new';
    modal.style.cssText = 'position:fixed;inset:0;background:rgba(0,0,0,0.55);z-index:10001;display:flex;align-items:center;justify-content:center;backdrop-filter:blur(4px);';
    
    modal.innerHTML = `
        <div class="modal-content" style="max-width:480px; border-radius:16px; overflow:hidden; background:var(--ds-bg-card, #1e293b); border:1px solid var(--border-light);">
            <div style="padding:20px 24px 16px; border-bottom:1px solid var(--border-light); display:flex; justify-content:space-between; align-items:center;">
                <div><h3 style="margin:0; font-size:1.1rem; font-weight:700; color:var(--text-primary);">Edit Vehicle</h3></div>
                <button onclick="closeEditVehicleModal()" style="background:none; border:none; color:var(--text-dim); cursor:pointer; font-size:1.4rem;">&times;</button>
            </div>
            <div style="padding:20px 24px;">
                <div style="margin-bottom:14px;">
                    <label style="display:block; font-size:0.75rem; font-weight:700; color:var(--text-secondary); margin-bottom:6px;">Registration / Name *</label>
                    <input id="edit-veh-reg" type="text" value="${vehicle.name || ''}" style="width:100%; padding:10px 12px; border-radius:8px; border:1px solid var(--border-strong); background:var(--fleet-bg); color:var(--text-primary); font-size:0.85rem;">
                </div>
                <div style="margin-bottom:14px;">
                    <label style="display:block; font-size:0.75rem; font-weight:700; color:var(--text-secondary); margin-bottom:6px;">VIN</label>
                    <input id="edit-veh-vin" type="text" value="${vehicle.vin || vehicle.attributes?.vin || ''}" style="width:100%; padding:10px 12px; border-radius:8px; border:1px solid var(--border-strong); background:var(--fleet-bg); color:var(--text-primary); font-size:0.85rem;">
                </div>
                <div style="display:grid; grid-template-columns:1fr 1fr; gap:12px; margin-bottom:14px;">
                    <div>
                        <label style="display:block; font-size:0.75rem; font-weight:700; color:var(--text-secondary); margin-bottom:6px;">Make</label>
                        <input id="edit-veh-make" type="text" value="${vehicle.make || vehicle.attributes?.make || ''}" style="width:100%; padding:10px 12px; border-radius:8px; border:1px solid var(--border-strong); background:var(--fleet-bg); color:var(--text-primary); font-size:0.85rem;">
                    </div>
                    <div>
                        <label style="display:block; font-size:0.75rem; font-weight:700; color:var(--text-secondary); margin-bottom:6px;">Model</label>
                        <input id="edit-veh-model" type="text" value="${vehicle.model || vehicle.attributes?.model || ''}" style="width:100%; padding:10px 12px; border-radius:8px; border:1px solid var(--border-strong); background:var(--fleet-bg); color:var(--text-primary); font-size:0.85rem;">
                    </div>
                </div>
                <div id="edit-veh-error" style="display:none; margin-bottom:14px; padding:10px; border-radius:8px; background:rgba(239,68,68,0.1); color:#ef4444; font-size:0.8rem;"></div>
            </div>
            <div style="padding:0 24px 20px; display:flex; justify-content:flex-end; gap:10px;">
                <button onclick="closeEditVehicleModal()" class="glass-btn" style="padding:10px 16px; font-size:0.85rem;">Cancel</button>
                <button id="edit-veh-submit-btn" onclick="submitEditVehicle()" class="glass-btn primary" style="padding:10px 20px; font-size:0.85rem;">Save Changes</button>
            </div>
        </div>
    `;
    document.body.appendChild(modal);
}

function closeEditVehicleModal() {
    const modal = document.getElementById('edit-vehicle-modal-new');
    if (modal) modal.remove();
}

async function submitEditVehicle() {
    const vehicleId = window.currentDetailVehicleId;
    if (!vehicleId) return;

    const reg = document.getElementById('edit-veh-reg').value.trim();
    const vin = document.getElementById('edit-veh-vin').value.trim();
    const make = document.getElementById('edit-veh-make').value.trim();
    const model = document.getElementById('edit-veh-model').value.trim();
    const errEl = document.getElementById('edit-veh-error');
    const btn = document.getElementById('edit-veh-submit-btn');

    if (!reg) {
        if(errEl) { errEl.textContent = 'Registration is required.'; errEl.style.display = 'block'; }
        return;
    }

    if(btn) { btn.disabled = true; btn.textContent = 'Saving...'; }
    if(errEl) errEl.style.display = 'none';

    try {
        const payload = { registration: reg, vin: vin || null, make: make || null, model: model || null };

        const resp = await fetch(`/api/v1/vehicles/${vehicleId}`, {
            method: 'PATCH',
            headers: authHeaders(),
            body: JSON.stringify(payload)
        });

        const data = await resp.json().catch(() => ({}));

        if (resp.ok) {
            closeEditVehicleModal();
            showNotification(`Vehicle updated successfully!`, 'success');
            
            // --- FIX: Load list fresh taake naya VIN nazar aaye ---
            await loadVehicleList(); 
            
            // Detail page ko naye data ke sath wapas update karein
            if (window.currentDetailVehicleId) {
                const updatedVehicle = vehicleData.find(x => String(x.id) === String(window.currentDetailVehicleId));
                if (updatedVehicle) openVehicleProfile(updatedVehicle.id);
            }
            
        } else {
            if(errEl) { errEl.textContent = data.detail || 'Failed to update vehicle.'; errEl.style.display = 'block'; }
        }
    } catch (err) {
        if(errEl) { errEl.textContent = 'Server connection error.'; errEl.style.display = 'block'; }
    } finally {
        if(btn) { btn.disabled = false; btn.textContent = 'Save Changes'; }
    }
}

// ==========================================
// EXPORTS
// ==========================================
window.loadVehicleList = loadVehicleList;
window.filterVehicleList = filterVehicleList;
window.openVehicleProfile = openVehicleProfile;
window.switchDetailTab = switchDetailTab;
window.loadVehicleDetailTrips = loadVehicleDetailTrips;
window.openReplayModalFromDetail = openReplayModalFromDetail;
window.openEditVehicleModal = openEditVehicleModal;
window.closeEditVehicleModal = closeEditVehicleModal;
window.submitEditVehicle = submitEditVehicle;
window.openAddVehicleModal = openAddVehicleModal;
window.closeAddVehicleModal = closeAddVehicleModal;
window.submitNewVehicle = submitNewVehicle;
window.decodeVinFromInput = decodeVinFromInput;