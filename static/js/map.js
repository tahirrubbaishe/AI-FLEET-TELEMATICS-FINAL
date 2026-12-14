// ==========================================
// LIVE MAP MODULE (map.js) - Final Professional
// ==========================================

let mapRefreshInterval = null;
let markerClusterGroup = null;
let osmLayer, satelliteLayer, terrainLayer, darkLayer, lightLayer;

// Trip Variables
let _tripPositions = [];
let _tripIndex = 0;
let _tripInterval = null;
let _tripPlaying = false;
let _tripVehicleId = null;
let _tripPolyline = null;
let _tripMarker = null;

const focState = {
    statusFilter: null,
    search: '',
    listFilter: null,
    searchQuery: '',
    followVehicleId: null,
    selectedId: null,
    mapMode: 'osm',
};

// 1. Initialize Map
function initMap() {
    if (map || !document.getElementById('live-map')) return;

    map = L.map('live-map', {
        zoomControl: false,
        attributionControl: false,
        fadeAnimation: true,
        markerZoomAnimation: true,
        worldCopyJump: true,
        maxZoom: 19
    }).setView([24.8607, 67.0011], 12);

    osmLayer = L.tileLayer('https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png', { attribution: '&copy; OpenStreetMap', maxZoom: 19 });
    satelliteLayer = L.tileLayer('https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tile/{z}/{y}/{x}', { attribution: '&copy; Esri' });
    terrainLayer = L.tileLayer('https://{s}.tile.opentopomap.org/{z}/{x}/{y}.png', { attribution: '&copy; OpenTopoMap' });
    darkLayer = L.tileLayer('https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png', { attribution: '&copy; OSM', maxZoom: 19, className: 'osm-dark-mode' });
    lightLayer = L.tileLayer('https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png', { attribution: '&copy; OSM', maxZoom: 19 });

    osmLayer.addTo(map);

    markerClusterGroup = L.markerClusterGroup({
        disableClusteringAtZoom: 15,
        spiderfyOnMaxZoom: true,
        showCoverageOnHover: false,
        maxClusterRadius: 80,
        iconCreateFunction: (cluster) => {
            const count = cluster.getChildCount();
            return L.divIcon({
                html: `<div class="foc-cluster-icon">${count}</div>`,
                className: '',
                iconSize: [42, 42],
                iconAnchor: [21, 21]
            });
        }
    });

    map.addLayer(markerClusterGroup);

    initLmControls();
    initLmSearch();
    initLmFilters();

    setTimeout(() => { map.invalidateSize(); }, 200);
    setTimeout(() => {
        map.invalidateSize();
        updateVehicleMarkers();
    }, 800);

    startMapUpdates(30000);
}

// 2. Smart Marker Update
async function updateVehicleMarkers() {
    if (!authToken || !map || !document.getElementById('view-map')?.classList.contains('active-view')) return;
    
    try {
        const resp = await fetch('/api/v1/vehicles/live?limit=5000', { headers: authHeaders() });
        if (handlePortalSessionExpired(resp)) return;
        if (!resp.ok) return;
        
        const vehicles = await resp.json();
        window.latestVehicles = vehicles;

        updateLmKPIs(vehicles);
        renderLmVehicleList(vehicles);

        const prevSelectedId = focState.selectedId;
        const newMarkers = {};

        vehicles.forEach(v => {
            if (!v.latitude || !v.longitude) return;
            if (!vehiclePassesFilter(v)) return;

            const status = getVehicleStatus(v);
            const name = formatVehicleDisplayName(v);
            const isSelected = prevSelectedId === v.id;

            if (markers[v.id]) {
                markers[v.id].setLatLng([v.latitude, v.longitude]);
                newMarkers[v.id] = markers[v.id];
            } else {
                const iconHtml = `
                    <div class="foc-marker-wrap" id="marker-${v.id}">
                        <div class="foc-marker-modern ${status.class} ${isSelected ? 'selected' : ''}">
                            <img src="https://cdn-icons-png.flaticon.com/512/3204/3204121.png" alt="car" style="width: 24px; height: 24px;">
                        </div>
                        <div class="foc-marker-label">${name}</div>
                    </div>`;

                const icon = L.divIcon({ html: iconHtml, className: '', iconSize: [44, 44], iconAnchor: [22, 22] });
                const marker = L.marker([v.latitude, v.longitude], { icon, title: name, zIndexOffset: status.class === 'moving' ? 1000 : 0 });

                marker.on('click', () => {
                    focState.selectedId = v.id;
                    showLmPopup(v);
                    map.flyTo([v.latitude, v.longitude], Math.max(map.getZoom(), 15), { duration: 0.8 });
                    renderLmVehicleList(window.latestVehicles);
                    highlightMarker(v.id);
                });

                markerClusterGroup.addLayer(marker);
                newMarkers[v.id] = marker;
            }
        });

        Object.keys(markers).forEach(id => {
            if (!newMarkers[id]) {
                markerClusterGroup.removeLayer(markers[id]);
            }
        });
        markers = newMarkers;

        if (focState.followVehicleId) {
            const fv = vehicles.find(v => v.id === focState.followVehicleId);
            if (fv && fv.latitude && fv.longitude) map.panTo([fv.latitude, fv.longitude], { animate: true });
        }

        if (typeof lucide !== 'undefined') lucide.createIcons();
    } catch (e) {
        console.error("Map Data Error:", e);
    }
}

// 3. Controls & Layers
function switchMapLayer(mode) {
    if (!map) return;
    const layers = { osm: osmLayer, satellite: satelliteLayer, terrain: terrainLayer, dark: darkLayer, light: lightLayer };
    Object.values(layers).forEach(l => { if (l && map.hasLayer(l)) map.removeLayer(l); });
    
    if (layers[mode]) {
        map.addLayer(layers[mode]);
        focState.mapMode = mode;
        document.querySelectorAll('.lm-layer-opt').forEach(opt => {
            opt.classList.toggle('active', opt.dataset.layer === mode);
        });
    }
    document.getElementById('lm-layer-menu')?.classList.remove('open');
}

function initLmControls() {
    const toggle = document.getElementById('fleet-panel-toggle');
    const panel = document.getElementById('fleet-panel');
    if (toggle && panel) {
        toggle.addEventListener('click', () => {
            panel.classList.toggle('collapsed');
            const icon = panel.classList.contains('collapsed') ? 'panel-left-open' : 'panel-left-close';
            toggle.querySelector('i')?.setAttribute('data-lucide', icon);
            if (typeof lucide !== 'undefined') lucide.createIcons({ el: toggle });
            setTimeout(() => map && map.invalidateSize(), 400);
        });
    }

    const layerToggle = document.getElementById('lm-layer-toggle');
    const layerMenu = document.getElementById('lm-layer-menu');
    if (layerToggle && layerMenu) {
        layerToggle.addEventListener('click', (e) => {
            e.stopPropagation();
            layerMenu.classList.toggle('open');
        });
        document.addEventListener('click', () => layerMenu.classList.remove('open'));
    }
}

function locateMe() { if (map) map.locate({setView: true, maxZoom: 16}); }
function fitFleet() {
    if (!map || !Object.keys(markers).length) return;
    const group = new L.featureGroup(Object.values(markers));
    map.fitBounds(group.getBounds(), { padding: [50, 50], duration: 1 });
}

function toggleFollowMode() {
    if (!map || !focState.selectedId) return showNotification('Select a vehicle first.', 'warning');
    const wasFollowing = !!focState.followVehicleId;
    focState.followVehicleId = wasFollowing ? null : focState.selectedId;
    
    const btn = document.getElementById('lm-follow-btn');
    const popupBtn = document.querySelector('.lm-popup-btn.follow');

    if (focState.followVehicleId) {
        if (btn) btn.innerHTML = `<i data-lucide="navigation" style="color:yellow;"></i> <span>Following...</span>`;
        if (popupBtn) {
            popupBtn.innerHTML = `<i data-lucide="navigation" style="color:#f59e0b;"></i> Following`;
            popupBtn.style.background = 'rgba(245, 158, 11, 0.1)';
            popupBtn.style.color = '#f59e0b';
        }
        if (markers[focState.followVehicleId]) {
            const ll = markers[focState.followVehicleId].getLatLng();
            map.flyTo(ll, 16, { duration: 0.5 });
        }
        startMapUpdates(5000);
    } else {
        if (btn) btn.innerHTML = `<i data-lucide="navigation"></i> <span>Follow vehicle</span>`;
        if (popupBtn) {
            popupBtn.innerHTML = `<i data-lucide="video" style="width:13px;"></i> Follow`;
            popupBtn.style.background = '';
            popupBtn.style.color = '';
        }
        startMapUpdates(30000);
    }
    if (typeof lucide !== 'undefined') {
        if (btn) lucide.createIcons({ el: btn });
        if (popupBtn) lucide.createIcons({ el: popupBtn });
    }
}

function toggleMapFullscreen() {
    const layout = document.querySelector('.lm-layout');
    if (!document.fullscreenElement) layout.requestFullscreen().catch(err => console.error(err));
    else document.exitFullscreen();
}

function initLmSearch() {
    const input = document.getElementById('fleet-search');
    const mapInput = document.getElementById('map-area-search');
    
    const applySearch = (e) => {
        focState.searchQuery = e.target.value;
        renderLmVehicleList(window.latestVehicles);
        updateVehicleMarkers();
    };
    if (input) input.addEventListener('input', applySearch);
    if (mapInput) mapInput.addEventListener('input', applySearch);
}

function initLmFilters() {
    const filters = document.querySelectorAll('.lm-kpi');
    filters.forEach(btn => {
        btn.addEventListener('click', (e) => {
            const target = e.currentTarget;
            if (!target.dataset.filter) return;
            filters.forEach(b => b.classList.remove('active'));
            target.classList.add('active');
            focState.listFilter = target.dataset.filter;
            renderLmVehicleList(window.latestVehicles);
            updateVehicleMarkers();
        });
    });
}

function vehiclePassesFilter(v) {
    if (!v) return false;
    if (focState.listFilter && focState.listFilter !== 'all') {
        const s = getVehicleStatus(v).class;
        if (focState.listFilter === 'online' && s === 'offline') return false;
        if (focState.listFilter === 'moving' && s !== 'moving') return false;
        if (focState.listFilter === 'idle' && s !== 'idle') return false;
        if (focState.listFilter === 'offline' && s !== 'offline' && s !== 'alert') return false;
    }
    if (focState.searchQuery && focState.searchQuery !== '') {
        const q = focState.searchQuery.toLowerCase();
        const name = formatVehicleDisplayName(v).toLowerCase();
        const driver = typeof formatDriverDisplayName === 'function' ? formatDriverDisplayName(v).toLowerCase() : '';
        const id = String(v.uniqueId || '').toLowerCase();
        if (!name.includes(q) && !driver.includes(q) && !id.includes(q)) return false;
    }
    return true;
}

function renderLmVehicleList(vehicles) {
    const list = document.getElementById('fleet-vehicle-list');
    if (!list || !vehicles) return;

    const filtered = vehicles.filter(v => vehiclePassesFilter(v));
    if (filtered.length === 0) {
        list.innerHTML = '<div style="text-align:center; padding:40px 16px; color:var(--fleet-text-muted); font-size:0.78rem;">No vehicles found.</div>';
        return;
    }

    list.innerHTML = filtered.map(v => {
        const status = getVehicleStatus(v);
        const name = formatVehicleDisplayName(v);
        const isSelected = focState.selectedId === v.id;
        const speed = v.speed ? v.speed.toFixed(0) : '0';
        const address = v.address || 'Locating...';
        const rssi = v.attributes?.rssi || v.attributes?.signal || 0;
        
        let sigClass1 = rssi > 0 ? 'active' : '';
        let sigClass2 = rssi > 10 ? 'active' : '';
        let sigClass3 = rssi > 15 ? 'active' : '';
        let sigClass4 = rssi > 20 ? 'active' : '';
        let badgeClass = status.class === 'alert' ? 'offline' : status.class;

        return `
        <div class="lm-v-item ${isSelected ? 'active' : ''}" onclick="selectVehicleOnMap(${v.id})">
            <div class="lm-v-thumb"><i data-lucide="truck"></i></div>
            <div class="lm-v-main">
                <div class="lm-v-top">
                    <div class="lm-v-name">${name}</div>
                    <div class="lm-v-status-badge ${badgeClass}">${status.label}</div>
                </div>
                <div class="lm-v-details">
                    <div class="lm-v-detail">Speed: ${speed} km/h</div>
                    <div class="lm-v-detail">${address}</div>
                </div>
                <div class="lm-v-meta">
                    <div class="lm-v-signal" title="Signal Strength">
                        <span class="${sigClass1}"></span><span class="${sigClass2}"></span><span class="${sigClass3}"></span><span class="${sigClass4}"></span>
                    </div>
                </div>
            </div>
        </div>`;
    }).join('');

    setTimeout(() => { if (typeof lucide !== 'undefined') lucide.createIcons({ root: list }); }, 10);
}

function selectVehicleOnMap(id) {
    const v = window.latestVehicles?.find(veh => String(veh.id) === String(id));
    if (!v || !v.latitude || !v.longitude) return showNotification('Vehicle coordinates missing.', 'warning');

    focState.selectedId = id;
    map.flyTo([v.latitude, v.longitude], 16, { duration: 0.8 });
    showLmPopup(v);
    highlightMarker(id);
    renderLmVehicleList(window.latestVehicles);
}

function showLmPopup(vehicle) {
    const popup = document.getElementById('vehicle-popup-card');
    if (!popup || !vehicle) return;

    const status = getVehicleStatus(vehicle);
    const name = formatVehicleDisplayName(vehicle);
    
    const setText = (id, val, color) => {
        const el = document.getElementById(id);
        if (el) { el.textContent = val; if (color) el.style.color = color; }
    };

    setText('popup-vehicle-name', name);
    setText('popup-vehicle-plate', vehicle.uniqueId || '');
    setText('popup-status-text', status.label);
    setText('popup-speed', vehicle.speed ? `${vehicle.speed.toFixed(1)} km/h` : 'N/A');
    setText('popup-ignition', vehicle.attributes?.ignition ? 'ON' : 'OFF', vehicle.attributes?.ignition ? '#22c55e' : '#ef4444');
    setText('popup-fuel', vehicle.attributes?.fuelLevel != null ? `${vehicle.attributes.fuelLevel}%` : 'N/A');
    setText('popup-battery', vehicle.attributes?.batteryLevel != null ? `${vehicle.attributes.batteryLevel}%` : (vehicle.attributes?.power ? `${vehicle.attributes.power}V` : 'N/A'));
    setText('popup-gsm', (vehicle.attributes?.rssi || vehicle.attributes?.signal) ? `${vehicle.attributes.rssi} dBm` : 'N/A');
    setText('popup-gps', vehicle.valid ? 'Active' : 'Lost', vehicle.valid ? '#22c55e' : '#ef4444');
    setText('popup-vin', vehicle.attributes?.vin || 'N/A');
    setText('popup-manufacturer', vehicle.attributes?.manufacturer || 'N/A');
    setText('popup-model', vehicle.model || 'N/A');
    
    const lat = vehicle.latitude ? vehicle.latitude.toFixed(6) : '--';
    const lon = vehicle.longitude ? vehicle.longitude.toFixed(6) : '--';
    setText('popup-coords', `${lat}, ${lon}`);
    setText('popup-last-update', vehicle.lastUpdate ? new Date(vehicle.lastUpdate).toLocaleTimeString() : '--');

    const addressEl = document.getElementById('popup-address');
    if (vehicle.address) {
        setText('popup-address', vehicle.address);
    } else if (vehicle.latitude && vehicle.longitude) {
        setText('popup-address', 'Resolving...');
        fetch(`https://nominatim.openstreetmap.org/reverse?format=json&lat=${vehicle.latitude}&lon=${vehicle.longitude}&zoom=18&addressdetails=1`)
            .then(res => res.json())
            .then(data => {
                const address = data.display_name || 'Address not found';
                if (addressEl) addressEl.textContent = address;
            })
            .catch(() => {
                if (addressEl) addressEl.textContent = 'Location unavailable';
            });
    } else {
        setText('popup-address', 'No GPS Data');
    }

    const popupBtn = popup.querySelector('.lm-popup-btn.follow');
    if (popupBtn) {
        if (focState.followVehicleId === vehicle.id) {
            popupBtn.innerHTML = `<i data-lucide="navigation" style="color:#f59e0b;"></i> Following`;
            popupBtn.style.background = 'rgba(245, 158, 11, 0.1)';
            popupBtn.style.color = '#f59e0b';
        } else {
            popupBtn.innerHTML = `<i data-lucide="video" style="width:13px;"></i> Follow`;
            popupBtn.style.background = '';
            popupBtn.style.color = '';
        }
    }

    popup.style.display = 'flex';
    if (typeof lucide !== 'undefined') lucide.createIcons({ el: popup });
}

function closeVehiclePopup() {
    const popup = document.getElementById('vehicle-popup-card');
    if (popup) popup.style.display = 'none';
    focState.selectedId = null;
    highlightMarker(null);
    renderLmVehicleList(window.latestVehicles);
}

function openDetailsModalFromPopup() {
    if (focState.selectedId && typeof openVehicleIntel === 'function') {
        openVehicleIntel(focState.selectedId);
    }
}

function followVehicleFromPopup() { toggleFollowMode(); }

function highlightMarker(id) {
    Object.keys(markers).forEach(mid => {
        const el = markers[mid].getElement();
        if (!el) return;
        const dot = el.querySelector('.foc-marker-dot');
        if (dot) {
            if (parseInt(mid) === id) dot.classList.add('selected');
            else dot.classList.remove('selected');
        }
    });
}

function updateLmKPIs(vehicles) {
    let moving = 0, idle = 0, offline = 0;
    vehicles.forEach(v => {
        const s = getVehicleStatus(v);
        if (s.class === 'moving') moving++;
        else if (s.class === 'idle') idle++;
        else offline++;
    });
    const set = (id, val) => { const el = document.getElementById(id); if (el) el.textContent = val; };
    set('fleet-kpi-all', vehicles.length);
    set('fleet-kpi-online', vehicles.length - offline);
    set('fleet-kpi-moving', moving);
    set('fleet-kpi-idle', idle);
    set('fleet-kpi-offline', offline);
}

// 6. Trip Logic (Clean & Professional)
function openReplayModal() {
    if (!focState.selectedId) return showNotification('Please select a vehicle first.', 'warning');
    const vehicle = window.latestVehicles.find(v => v.id === focState.selectedId);
    if (!vehicle) return;

    closeVehiclePopup();
    _tripVehicleId = vehicle.id;
    document.getElementById('replay-vehicle-name').textContent = formatVehicleDisplayName(vehicle);
    document.getElementById('trip-replay-modal').style.display = 'flex';
    
    const now = new Date();
    const start = new Date(now);
    start.setHours(0,0,0,0);
    const toLocalISO = (date) => {
        const offset = date.getTimezoneOffset() * 60000;
        return new Date(date.getTime() - offset).toISOString().slice(0, 16);
    };
    document.getElementById('replay-start').value = toLocalISO(start);
    document.getElementById('replay-end').value = toLocalISO(now);
}

async function loadTripReplay() {
    const start = document.getElementById('replay-start').value;
    const end = document.getElementById('replay-end').value;
    if (!start || !end) return showNotification('Please select both dates.', 'warning');

    const btn = event.target;
    const originalText = btn.innerHTML;
    btn.innerHTML = 'Loading...';
    
    try {
        const from = new Date(start).toISOString();
        const to = new Date(end).toISOString();
        const url = `/api/v1/vehicles/positions?deviceId=${_tripVehicleId}&from=${encodeURIComponent(from)}&to=${encodeURIComponent(to)}`;
        
        const res = await fetch(url, { headers: authHeaders() });
        if (!res.ok) throw new Error('No route data found for this period');
        
        const positions = await res.json();
        if (!positions || positions.length < 2) throw new Error('Not enough GPS data to draw route');

        _tripPositions = positions;
        _tripIndex = 0;

        if (map.hasLayer(markerClusterGroup)) {
            map.removeLayer(markerClusterGroup);
        }
        if (_tripPolyline && map.hasLayer(_tripPolyline)) map.removeLayer(_tripPolyline);
        if (_tripMarker && map.hasLayer(_tripMarker)) map.removeLayer(_tripMarker);

        const latLngs = positions.map(p => [p.latitude, p.longitude]);
        
        _tripPolyline = L.polyline(latLngs, { 
            color: '#2563eb',
            weight: 5, 
            opacity: 0.9,
            lineCap: 'round',
            lineJoin: 'round'
        }).addTo(map);
        
        L.circleMarker(latLngs[0], { radius: 6, color: '#10b981', fillColor: '#10b981', fillOpacity: 1 }).addTo(map).bindTooltip("Start");
        L.circleMarker(latLngs[latLngs.length-1], { radius: 6, color: '#ef4444', fillColor: '#ef4444', fillOpacity: 1 }).addTo(map).bindTooltip("End");

        _tripMarker = L.marker(latLngs[0], { 
            icon: L.divIcon({ html: '<div style="background:#3b82f6;width:16px;height:16px;border-radius:50%;border:3px solid white;box-shadow:0 2px 8px rgba(0,0,0,0.5);"></div>', className: '', iconSize: [16, 16], iconAnchor: [8, 8] }) 
        }).addTo(map);

        _tripMarker.bindPopup(getTripPopupContent(positions[0]), {
            autoPan: false,
            closeButton: false,
            className: 'traccar-style-popup',
            offset: [0, -10]
        }).openPopup();

        map.fitBounds(_tripPolyline.getBounds(), { padding: [50, 50], maxZoom: 16 });
        
        calculateTripSummary(positions);

        document.getElementById('trip-replay-modal').style.display = 'none';
        document.getElementById('replay-overlay').style.display = 'block';
        
        const slider = document.getElementById('replay-slider');
        slider.max = positions.length - 1;
        slider.value = 0;
        
        const playBtn = document.getElementById('replay-play-btn');
        if (playBtn) {
            playBtn.innerHTML = `<i data-lucide="play" id="replay-play-icon" style="width:16px;"></i>`;
            if (typeof lucide !== 'undefined') lucide.createIcons({ el: playBtn });
        }
        _tripPlaying = false;

        updateTripTime(0);
        btn.innerHTML = originalText;
        
        if (typeof lucide !== 'undefined') lucide.createIcons();

    } catch (e) {
        showNotification(e.message, 'error');
        btn.innerHTML = originalText;
    }
}

function calculateTripSummary(positions) {
    let totalDistance = 0;
    let maxSpeed = 0;
    let stops = 0;
    
    for (let i = 0; i < positions.length; i++) {
        if (i > 0) {
            const p1 = L.latLng(positions[i-1].latitude, positions[i-1].longitude);
            const p2 = L.latLng(positions[i].latitude, positions[i].longitude);
            totalDistance += p1.distanceTo(p2);
        }
        
        const speedKmh = positions[i].speed ? (positions[i].speed * 1.852) : 0;
        if (speedKmh > maxSpeed) maxSpeed = speedKmh;
        
        if (i > 0 && speedKmh === 0 && (positions[i-1].speed * 1.852) > 0) {
            stops++;
        }
    }

    const startTime = new Date(positions[0].fixTime || positions[0].deviceTime);
    const endTime = new Date(positions[positions.length-1].fixTime || positions[positions.length-1].deviceTime);
    const diffMs = endTime - startTime;
    const diffHrs = Math.floor(diffMs / 3600000);
    const diffMins = Math.floor((diffMs % 3600000) / 60000);

    document.getElementById('trip-stat-distance').textContent = (totalDistance / 1000).toFixed(2) + ' km';
    document.getElementById('trip-stat-duration').textContent = `${diffHrs}h ${diffMins}m`;
    document.getElementById('trip-stat-max-speed').textContent = maxSpeed.toFixed(1) + ' km/h';
    document.getElementById('trip-stat-stops').textContent = stops;
}

function toggleReplayPlayback() {
    if (!_tripPositions || _tripPositions.length < 2) return;
    _tripPlaying = !_tripPlaying;
    
    const playBtn = document.getElementById('replay-play-btn');
    
    if (_tripPlaying) {
        if (playBtn) {
            playBtn.innerHTML = `<i data-lucide="pause" id="replay-play-icon" style="width:16px;"></i>`;
            if (typeof lucide !== 'undefined') lucide.createIcons({ el: playBtn });
        }
        
        _tripInterval = setInterval(() => {
            _tripIndex++;
            if (_tripIndex >= _tripPositions.length) {
                _tripIndex = _tripPositions.length - 1;
                _tripPlaying = false;
                clearInterval(_tripInterval);
                if (playBtn) {
                    playBtn.innerHTML = `<i data-lucide="play" id="replay-play-icon" style="width:16px;"></i>`;
                    if (typeof lucide !== 'undefined') lucide.createIcons({ el: playBtn });
                }
                return;
            }
            updateTripTime(_tripIndex);
            const slider = document.getElementById('replay-slider');
            if (slider) slider.value = _tripIndex;
        }, 300);
    } else {
        if (playBtn) {
            playBtn.innerHTML = `<i data-lucide="play" id="replay-play-icon" style="width:16px;"></i>`;
            if (typeof lucide !== 'undefined') lucide.createIcons({ el: playBtn });
        }
        clearInterval(_tripInterval);
    }
}

function updateTripTime(idx) {
    if (!_tripPositions || !_tripPositions[idx]) return;
    const pos = _tripPositions[idx];
    
    if (_tripMarker) {
        _tripMarker.setLatLng([pos.latitude, pos.longitude]);
        _tripMarker.setPopupContent(getTripPopupContent(pos));
        if (map) map.panTo([pos.latitude, pos.longitude], { animate: true, duration: 0.2 });
    }
    
    if (pos.fixTime) {
        let d = new Date(pos.fixTime);
        if (isNaN(d.getTime())) d = new Date(pos.fixTime.replace(' ', 'T'));
        let timeStr = '--';
        if (!isNaN(d.getTime())) {
            timeStr = d.toLocaleTimeString('en-US', { hour: '2-digit', minute: '2-digit', second: '2-digit' });
        } else {
            timeStr = pos.fixTime.split('T')[1]?.substring(0, 8) || pos.fixTime;
        }
        const timeLabel = document.getElementById('replay-time-label');
        if (timeLabel) timeLabel.textContent = timeStr;
    }
    
    const progressLabel = document.getElementById('replay-progress-text');
    if (progressLabel) progressLabel.textContent = `${idx + 1} / ${_tripPositions.length}`;
}

function getTripPopupContent(pos) {
    let timeStr = '--';
    if (pos.fixTime) {
        let d = new Date(pos.fixTime);
        if (isNaN(d.getTime())) d = new Date(pos.fixTime.replace(' ', 'T'));
        timeStr = isNaN(d.getTime()) ? pos.fixTime : d.toLocaleString();
    }
    const speed = pos.speed ? (pos.speed * 1.852).toFixed(2) : '0.00';
    
    const addrId = `addr-${pos.latitude}-${pos.longitude}`;
    if (!window[addrId] && pos.latitude && pos.longitude) {
        fetch(`https://nominatim.openstreetmap.org/reverse?format=json&lat=${pos.latitude}&lon=${pos.longitude}&zoom=18`)
            .then(res => res.json())
            .then(data => {
                window[addrId] = data.display_name || 'Address not found';
                const el = document.getElementById(addrId);
                if (el) el.textContent = String(window[addrId] || '').substring(0, 40) + '...';
            }).catch(() => {});
    }
    const addrText = window[addrId] ? (String(window[addrId] || '').substring(0, 40) + '...') : 'Resolving...';

    return `
        <div style="font-family: 'Inter', sans-serif; font-size: 12px; min-width: 220px; padding: 4px;">
            <div style="font-weight: 800; border-bottom: 1px solid rgba(255,255,255,0.1); padding-bottom: 4px; margin-bottom: 6px; color: #fff;">Trip Details</div>
            <div style="display:flex; justify-content:space-between; margin-bottom:4px; color: #94a3b8;"><span>Time:</span> <strong style="color:#fff;">${timeStr}</strong></div>
            <div style="display:flex; justify-content:space-between; margin-bottom:4px; color: #94a3b8;"><span>Speed:</span> <strong style="color:#fff;">${speed} km/h</strong></div>
            <div style="display:flex; justify-content:space-between; margin-bottom:4px; color: #94a3b8;"><span>Coords:</span> <strong style="color:#fff;">${pos.latitude.toFixed(4)}, ${pos.longitude.toFixed(4)}</strong></div>
            <div style="margin-top:6px; border-top:1px solid rgba(255,255,255,0.1); padding-top:6px; color: #cbd5e1; font-size: 11px;" id="${addrId}">${addrText}</div>
        </div>
    `;
}

function onReplaySliderChange() {
    const val = document.getElementById('replay-slider').value;
    _tripIndex = parseInt(val);
    updateTripTime(_tripIndex);
}

function replayGoToStart() {
    _tripIndex = 0;
    document.getElementById('replay-slider').value = 0;
    updateTripTime(0);
}

function replayGoToEnd() {
    _tripIndex = _tripPositions.length - 1;
    document.getElementById('replay-slider').value = _tripIndex;
    updateTripTime(_tripIndex);
}

function closeReplayOverlay() {
    document.getElementById('replay-overlay').style.display = 'none';
    if (_tripPolyline && map.hasLayer(_tripPolyline)) map.removeLayer(_tripPolyline);
    if (_tripMarker && map.hasLayer(_tripMarker)) map.removeLayer(_tripMarker);
    if (_tripInterval) clearInterval(_tripInterval);
    _tripPlaying = false;

    if (!map.hasLayer(markerClusterGroup)) {
        map.addLayer(markerClusterGroup);
        updateVehicleMarkers();
    }
}

function startMapUpdates(speed = 30000) {
    if (mapRefreshInterval) clearInterval(mapRefreshInterval);
    mapRefreshInterval = setInterval(() => {
        if (document.getElementById('view-map')?.classList.contains('active-view')) {
            updateVehicleMarkers();
        }
    }, speed);
}
function stopMapUpdates() { if (mapRefreshInterval) { clearInterval(mapRefreshInterval); mapRefreshInterval = null; } }

// Function to automatically load trip when coming from Trips History page
function autoLoadTripFromHistory() {
    const pending = localStorage.getItem('_pendingTripPlayback');
    if (!pending) return;

    try {
        const tripData = JSON.parse(pending);
        
        // Set global variables
        _tripVehicleId = tripData.deviceId;
        
        // Open the Replay Modal and fill in the dates
        document.getElementById('replay-vehicle-name').textContent = tripData.name || 'Vehicle';
        document.getElementById('trip-replay-modal').style.display = 'flex';
        
        // Convert UTC to Local ISO for datetime-local inputs
        const toLocalISO = (dateStr) => {
            const d = new Date(dateStr);
            const offset = d.getTimezoneOffset() * 60000;
            return new Date(d.getTime() - offset).toISOString().slice(0, 16);
        };
        
        document.getElementById('replay-start').value = toLocalISO(tripData.start);
        document.getElementById('replay-end').value = toLocalISO(tripData.end);
        
        // Click the Load button automatically
        const btn = document.querySelector('#trip-replay-modal button.glass-btn.primary');
        if (btn) {
            btn.click(); // Simulate click to load the trip
        }

        // Clear storage
        localStorage.removeItem('_pendingTripPlayback');
    } catch(e) {
        console.error("Error auto-loading trip:", e);
    }
}

window.initMap = initMap;
window.switchMapLayer = switchMapLayer;
window.locateMe = locateMe;
window.fitFleet = fitFleet;
window.toggleFollowMode = toggleFollowMode;
window.toggleMapFullscreen = toggleMapFullscreen;
window.selectVehicleOnMap = selectVehicleOnMap;
window.closeVehiclePopup = closeVehiclePopup;
window.openDetailsModalFromPopup = openDetailsModalFromPopup;
window.followVehicleFromPopup = followVehicleFromPopup;
window.startMapUpdates = startMapUpdates;
window.stopMapUpdates = stopMapUpdates;
window.openReplayModal = openReplayModal;
window.loadTripReplay = loadTripReplay;
window.toggleReplayPlayback = toggleReplayPlayback;
window.onReplaySliderChange = onReplaySliderChange;
window.replayGoToStart = replayGoToStart;
window.replayGoToEnd = replayGoToEnd;
window.closeReplayOverlay = closeReplayOverlay;
window.autoLoadTripFromHistory = autoLoadTripFromHistory;
