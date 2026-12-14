let _geMap = null, _geDidInitialFit = false, _geRouteCache = {}, _geDrawMode = false, _geDraftPts = [], _geDraftLayer = null, _gePolys = [], _geTrips = [], _geTimer = null;
const _geLayers = { polys: null, vehicles: null, draft: null };
function _geHdr() { return { "Content-Type": "application/json", "Authorization": "Bearer " + (localStorage.getItem("fleet_token") || "") }; }
async function _geApi(url, opts = {}) {
  const r = await fetch(url, { ...opts, headers: { ..._geHdr(), ...(opts.headers || {}) } });
  if (!r.ok) throw new Error((await r.text()) || r.statusText);
  return r.json();
}
window.initGeofenceEta = async function () {
  const root = document.getElementById("geofence-eta-root"); if (!root) return;
  if (!root.dataset.ready) { root.innerHTML = _geShellHtml(); root.dataset.ready = "1"; _geInitMap(); _geRenderKpis({}); }
  await _geRefreshAll();
  if (!_geTimer) _geTimer = setInterval(() => { if (!document.getElementById("view-geofence-eta")?.classList.contains("hidden-view")) _geRefreshAll(); }, 15000);
};
function _geShellHtml() {
  return `<div style="display:flex;justify-content:space-between;align-items:center;flex-wrap:wrap;gap:12px;margin-bottom:18px;">
    <div><h2 style="margin:0;font-size:1.35rem;color:#0f172a;">Live ETA & Polygon Geofence Studio</h2>
    <p style="margin:4px 0 0;color:#64748b;font-size:0.84rem;">Draw custom fleet polygons, monitor live entry/exit dwell, and track real-time vehicle ETAs across 103,301+ vehicles.</p></div>
    <div style="display:flex;gap:8px;flex-wrap:wrap;">
      <button id="ge-draw-btn" onclick="_geToggleDraw()" style="padding:8px 14px;border-radius:8px;border:none;background:#2563eb;color:#fff;font-weight:600;cursor:pointer;">+ Draw Polygon</button>
      <button onclick="_geImportTraccar()" style="padding:8px 14px;border-radius:8px;border:1px solid #cbd5e1;background:#fff;color:#1e293b;font-weight:600;cursor:pointer;">Import Traccar Zones</button>
      <button onclick="_geDidInitialFit=false;_geRefreshAll()" style="padding:8px 14px;border-radius:8px;border:1px solid #cbd5e1;background:#fff;color:#1e293b;font-weight:600;cursor:pointer;">Fit Map</button><button onclick="_geRefreshAll()" style="padding:8px 14px;border-radius:8px;border:1px solid #cbd5e1;background:#fff;color:#1e293b;font-weight:600;cursor:pointer;">Refresh Live</button>
    </div></div>
  <div id="ge-kpis" style="display:grid;grid-template-columns:repeat(auto-fit,minmax(190px,1fr));gap:12px;margin-bottom:18px;"></div>
  <div style="display:grid;grid-template-columns:1.35fr 1fr;gap:16px;margin-bottom:18px;">
    <div style="background:#fff;border:1px solid #e2e8f0;border-radius:12px;overflow:hidden;">
      <div id="ge-draw-bar" style="display:none;padding:10px 14px;background:#eff6ff;border-bottom:1px solid #bfdbfe;align-items:center;justify-content:space-between;gap:8px;flex-wrap:wrap;">
        <span id="ge-draw-hint" style="font-size:0.82rem;color:#1d4ed8;font-weight:600;">Click map to add polygon vertices (min 3 points)...</span>
        <div style="display:flex;gap:6px;"><button onclick="_geUndoPoint()" style="padding:4px 10px;border-radius:6px;border:1px solid #93c5fd;background:#fff;cursor:pointer;font-size:0.78rem;">Undo Point</button>
        <button onclick="_geCancelDraw()" style="padding:4px 10px;border-radius:6px;border:1px solid #fca5a5;background:#fff;color:#b91c1c;cursor:pointer;font-size:0.78rem;">Cancel</button></div></div>
      <div id="ge-map" style="height:430px;width:100%;"></div></div>
    <div style="display:flex;flex-direction:column;gap:14px;">
      <div style="background:#fff;border:1px solid #e2e8f0;border-radius:12px;padding:14px;">
        <h3 style="margin:0 0 10px;font-size:0.95rem;color:#0f172a;">1. Save Drawn Polygon Zone</h3>
        <div style="display:grid;grid-template-columns:1fr 1fr;gap:8px;">
          <input id="ge-p-name" placeholder="Zone Name (e.g. Port Qasim Hub)" style="padding:7px 10px;border:1px solid #cbd5e1;border-radius:7px;font-size:0.82rem;" />
          <select id="ge-p-type" style="padding:7px 10px;border:1px solid #cbd5e1;border-radius:7px;font-size:0.82rem;"><option>Hub</option><option>Customer Site</option><option>Restricted Zone</option><option>Toll / Border</option></select>
          <input id="ge-p-color" type="color" value="#2563eb" style="height:34px;width:100%;border:1px solid #cbd5e1;border-radius:7px;" />
          <input id="ge-p-dwell" type="number" value="60" placeholder="Max Dwell (mins)" style="padding:7px 10px;border:1px solid #cbd5e1;border-radius:7px;font-size:0.82rem;" />
        </div>
        <button onclick="_geSavePolygon()" style="margin-top:9px;width:100%;padding:8px;border:none;border-radius:8px;background:#0f172a;color:#fff;font-weight:600;cursor:pointer;font-size:0.82rem;">Save Polygon (<span id="ge-pt-count">0</span> vertices)</button>
      </div>
      <div style="background:#fff;border:1px solid #e2e8f0;border-radius:12px;padding:14px;">
        <h3 style="margin:0 0 10px;font-size:0.95rem;color:#0f172a;">2. Assign Vehicle Live ETA to Polygon</h3>
        <input id="ge-v-search" oninput="_geSearchVehicles(this.value)" placeholder="Search plate / device name (103,301+ live)..." style="width:100%;box-sizing:border-box;padding:7px 10px;border:1px solid #cbd5e1;border-radius:7px;font-size:0.82rem;margin-bottom:7px;" />
        <select id="ge-v-select" style="width:100%;padding:7px 10px;border:1px solid #cbd5e1;border-radius:7px;font-size:0.82rem;margin-bottom:7px;"><option value="">Select live vehicle...</option></select>
        <div style="display:grid;grid-template-columns:1fr 1fr;gap:8px;margin-bottom:8px;">
          <select id="ge-t-wp" style="padding:7px 10px;border:1px solid #cbd5e1;border-radius:7px;font-size:0.82rem;"><option value="">Stop 1 Checkpoint (Optional)</option></select><select id="ge-t-dest" style="padding:7px 10px;border:1px solid #cbd5e1;border-radius:7px;font-size:0.82rem;"><option value="">Final Polygon...</option></select>
          <input id="ge-t-speed" type="number" value="55" placeholder="Fallback Speed km/h" style="padding:7px 10px;border:1px solid #cbd5e1;border-radius:7px;font-size:0.82rem;" />
        </div>
        <button onclick="_geCreateTrip()" style="width:100%;padding:8px;border:none;border-radius:8px;background:#16a34a;color:#fff;font-weight:600;cursor:pointer;font-size:0.82rem;">Start Live ETA Tracking</button>
      </div></div></div>
  <div style="background:#fff;border:1px solid #e2e8f0;border-radius:12px;padding:16px;margin-bottom:16px;">
    <h3 style="margin:0 0 10px;font-size:0.98rem;color:#0f172a;">Live Vehicle ETAs & Polygon Geofence Status</h3>
    <div id="ge-trips-table" style="overflow-x:auto;"></div></div>
  <div style="display:grid;grid-template-columns:1fr 1fr;gap:16px;">
    <div style="background:#fff;border:1px solid #e2e8f0;border-radius:12px;padding:16px;"><h3 style="margin:0 0 10px;font-size:0.95rem;">Saved Polygons</h3><div id="ge-polys-list"></div></div>
    <div style="background:#fff;border:1px solid #e2e8f0;border-radius:12px;padding:16px;"><h3 style="margin:0 0 10px;font-size:0.95rem;">Polygon Entry / Exit Events</h3><div id="ge-events-list"></div><hr style="margin:14px 0;border:none;border-top:1px solid #e2e8f0;"><h3 style="margin:0 0 8px;font-size:0.95rem;">Customer Live Tracking Links</h3><div id="ge-share-list"></div></div>
  </div>`;
}
function _geInitMap() {
  if (_geMap) return;
  _geMap = L.map("ge-map").setView([24.8607, 67.0011], 11);
  L.tileLayer("https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png", { maxZoom: 19, attribution: "&copy; OpenStreetMap" }).addTo(_geMap);
  _geLayers.polys = L.layerGroup().addTo(_geMap);
  _geLayers.vehicles = L.layerGroup().addTo(_geMap);
  _geLayers.draft = L.layerGroup().addTo(_geMap);
  _geMap.on("click", (e) => {
    if (!_geDrawMode) return;
    _geDraftPts.push([Number(e.latlng.lat.toFixed(6)), Number(e.latlng.lng.toFixed(6))]);
    _geRenderDraft();
  });
}
window._geToggleDraw = function () {
  _geDrawMode = !_geDrawMode;
  const bar = document.getElementById("ge-draw-bar");
  if (bar) bar.style.display = _geDrawMode ? "flex" : "none";
  const btn = document.getElementById("ge-draw-btn");
  if (btn) btn.textContent = _geDrawMode ? "Drawing Active (Click Map)" : "+ Draw Polygon";
};
window._geUndoPoint = function () { _geDraftPts.pop(); _geRenderDraft(); };
window._geCancelDraw = function () { _geDraftPts = []; _geRenderDraft(); if (_geDrawMode) _geToggleDraw(); };
function _geRenderDraft() {
  _geLayers.draft.clearLayers();
  const el = document.getElementById("ge-pt-count"); if (el) el.textContent = _geDraftPts.length;
  _geDraftPts.forEach((pt, idx) => L.circleMarker(pt, { radius: 5, color: "#1d4ed8", fillColor: "#3b82f6", fillOpacity: 1 }).bindTooltip("P" + (idx + 1)).addTo(_geLayers.draft));
  if (_geDraftPts.length >= 2) L.polygon(_geDraftPts, { color: "#2563eb", dashArray: "5,5", fillOpacity: 0.18 }).addTo(_geLayers.draft);
}
window._geSavePolygon = async function () {
  const name = document.getElementById("ge-p-name")?.value.trim();
  if (!name) return alert("Enter a polygon zone name.");
  if (_geDraftPts.length < 3) return alert("Click at least 3 points on the map first.");
  const body = { name, zone_type: document.getElementById("ge-p-type").value, color: document.getElementById("ge-p-color").value, max_dwell_mins: Number(document.getElementById("ge-p-dwell").value || 60), coordinates: _geDraftPts };
  try { await _geApi("/api/geofence-eta/polygons", { method: "POST", body: JSON.stringify(body) });
  document.getElementById("ge-p-name").value = ""; _geCancelDraw(); await _geRefreshAll(); } catch (e) { alert("Save failed: " + e.message); }
};
window._geSearchVehicles = async function (q) {
  const list = await _geApi("/api/geofence-eta/vehicles?q=" + encodeURIComponent(q || ""));
  const sel = document.getElementById("ge-v-select"); if (!sel) return;
  sel.innerHTML = "<option value=\"\">Select live vehicle (" + list.length + " matches)...</option>" + list.map(v => `<option value="${v.id}">${v.name} (${v.status || "n/a"} | ${v.speed_kmh || 0} km/h)</option>`).join("");
};
window._geCreateTrip = async function () {
  const device_id = Number(document.getElementById("ge-v-select")?.value);
  const dest_polygon_id = Number(document.getElementById("ge-t-dest")?.value); const wpVal = document.getElementById("ge-t-wp")?.value; const waypoint_polygon_id = wpVal ? Number(wpVal) : null;
  if (!device_id || !dest_polygon_id) return alert("Select both a live vehicle and a target polygon.");
  await _geApi("/api/geofence-eta/trips", { method: "POST", body: JSON.stringify({ device_id, waypoint_polygon_id, dest_polygon_id, target_speed_kmh: Number(document.getElementById("ge-t-speed")?.value || 55) }) });
  await _geRefreshAll();
};
window._geDelPoly = async function (id) { await _geApi("/api/geofence-eta/polygons/" + id, { method: "DELETE" }); await _geRefreshAll(); };
window._geDelTrip = async function (id) { await _geApi("/api/geofence-eta/trips/" + id, { method: "DELETE" }); await _geRefreshAll(); };
window._geImportTraccar = async function () { const r = await _geApi("/api/geofence-eta/import-traccar", { method: "POST" }); alert("Imported " + r.imported + " Traccar polygons."); await _geRefreshAll(); };
window._geRefreshAll = async function () {
  if (_geMap) setTimeout(() => _geMap.invalidateSize(), 120);
  let polys=[], tripData={kpis:{},trips:[]}, events=[]; try { [polys, tripData, events] = await Promise.all([_geApi("/api/geofence-eta/polygons"), _geApi("/api/geofence-eta/trips"), _geApi("/api/geofence-eta/events")]); } catch(e) { console.error(e); }
  _gePolys = Array.isArray(polys) ? polys : []; _geTrips = (tripData && Array.isArray(tripData.trips)) ? tripData.trips : [];
  if (!document.getElementById("ge-v-select")?.options.length || document.getElementById("ge-v-select").options.length <= 1) _geSearchVehicles("");
  const destSel = document.getElementById("ge-t-dest");
  if (destSel) { const cur = destSel.value; destSel.innerHTML = "<option value=\"\">Target Polygon...</option>" + polys.map(p => `<option value="${p.id}">${p.name} (${p.zone_type})</option>`).join(""); destSel.value = cur; } const wpSel = document.getElementById("ge-t-wp"); if (wpSel) { const wcur = wpSel.value; wpSel.innerHTML = "<option value=\"\">Stop 1 Checkpoint (Optional)</option>" + polys.map(p => `<option value="${p.id}">${p.name}</option>`).join(""); wpSel.value = wcur; }
  _geRenderKpis((tripData && tripData.kpis) || {}); _geRenderMapOverlays(); _geRenderTables(events);
};
function _geRenderKpis(k) {
  const card = (lbl, val, col) => `<div style="background:#fff;border:1px solid #e2e8f0;border-left:4px solid ${col};border-radius:10px;padding:12px 14px;"><div style="font-size:0.75rem;color:#64748b;font-weight:600;">${lbl}</div><div style="font-size:1.45rem;font-weight:800;color:#0f172a;margin-top:2px;">${val}</div></div>`;
  document.getElementById("ge-kpis").innerHTML = card("ACTIVE ETA TRIPS", k.active_trips || 0, "#2563eb") + card("INSIDE POLYGON ZONE", k.inside_zone || 0, "#16a34a") + card("BREACH / DWELL ALERTS", k.alerts || 0, "#dc2626") + card("POLYGON ZONES", k.total_polygons || 0, "#7c3aed");
}
function _geRenderMapOverlays() {
  _geLayers.polys.clearLayers(); _geLayers.vehicles.clearLayers(); const bounds = [];
  _gePolys.forEach(p => { if (p.coordinates?.length >= 3) { L.polygon(p.coordinates, { color: p.color, fillColor: p.color, fillOpacity: 0.22, weight: 2 }).bindPopup(`<b>${p.name}</b><br>${p.zone_type} &bull; ${p.area_sq_km} km&sup2;`).addTo(_geLayers.polys); p.coordinates.forEach(c => bounds.push(c)); } });
  _geTrips.forEach(t => { if (t.lat && t.lng) { L.circleMarker([t.lat, t.lng], { radius: 7, color: "#0f172a", fillColor: t.inside_zone ? "#16a34a" : "#f59e0b", fillOpacity: 0.95, weight: 2 }).bindPopup(`<b>${t.vehicle_name}</b><br>Target: ${t.dest_name}<br>ETA: ${t.inside_zone ? "Inside Zone" : t.eta_mins + " min (" + t.eta_clock + ")"}`).addTo(_geLayers.vehicles); bounds.push([t.lat, t.lng]); const pts = [[t.lat, t.lng]]; if (t.wp_lat && !t.wp_cleared) pts.push([t.wp_lat, t.wp_lng]); if (t.dest_lat) pts.push([t.dest_lat, t.dest_lng]); if (pts.length >= 2) _geDrawRoadRoute(pts, t.dest_color || "#2563eb"); } });
  if (bounds.length && !_geDrawMode && !_geDidInitialFit) { _geMap.fitBounds(bounds, { padding: Array(24, 24), maxZoom: 13 }); _geDidInitialFit = true; }
}
function _geRenderTables(events) {
  const tt = document.getElementById("ge-trips-table");
  tt.innerHTML = !_geTrips.length ? "<p style=\"color:#64748b;font-size:0.84rem;\">No active ETA trips yet. Select a live vehicle and target polygon above.</p>" : `<table style="width:100%;border-collapse:collapse;font-size:0.82rem;"><thead><tr style="background:#f8fafc;text-align:left;border-bottom:1px solid #e2e8f0;"><th style="padding:8px;">Vehicle</th><th style="padding:8px;">Target Polygon</th><th style="padding:8px;">Zone State</th><th style="padding:8px;">Dist</th><th style="padding:8px;">Live Speed</th><th style="padding:8px;">ETA</th><th style="padding:8px;">Status</th><th style="padding:8px;"></th></tr></thead><tbody>${_geTrips.map(t => `<tr style="border-bottom:1px solid #f1f5f9;"><td style="padding:8px;font-weight:600;">${t.vehicle_name}</td><td style="padding:8px;"><span style="display:inline-block;width:9px;height:9px;border-radius:50%;background:${t.dest_color};margin-right:6px;"></span>${t.wp_name ? `<span style="color:#64748b;font-size:0.76rem;">${t.wp_name} ${t.wp_cleared ? "&#10003;" : "&rarr;"}</span> ` : ""}${t.dest_name}</td><td style="padding:8px;">${t.inside_zone ? `<span style="background:#dcfce7;color:#166534;padding:2px 8px;border-radius:99px;font-weight:600;">INSIDE (${t.dwell_mins}m)</span>` : `<span style="background:#f1f5f9;color:#475569;padding:2px 8px;border-radius:99px;">En Route</span>`}</td><td style="padding:8px;">${t.distance_km ?? "--"} km</td><td style="padding:8px;">${t.speed_kmh} km/h</td><td style="padding:8px;font-weight:700;color:#1d4ed8;">${t.inside_zone ? "Arrived" : (t.eta_mins != null ? t.eta_mins + "m (" + t.eta_clock + ")" : "--")}</td><td style="padding:8px;"><span style="padding:2px 8px;border-radius:99px;font-weight:700;font-size:0.76rem;background:${t.risk.includes("Breach")||t.risk.includes("Dwell")?"#fee2e2":"#eff6ff"};color:${t.risk.includes("Breach")||t.risk.includes("Dwell")?"#b91c1c":"#1d4ed8"};">${t.risk}</span></td><td style="padding:8px;"><button onclick="_geShareTrip(${t.id})" style="border:1px solid #93c5fd;background:#eff6ff;color:#1d4ed8;border-radius:6px;padding:2px 8px;font-size:0.74rem;font-weight:700;cursor:pointer;margin-right:6px;">Share</button><button onclick="_geDelTrip(${t.id})" style="border:none;background:none;color:#dc2626;cursor:pointer;font-weight:700;">&times;</button></td></tr>`).join("")}</tbody></table>`;
  document.getElementById("ge-polys-list").innerHTML = !_gePolys.length ? "<p style=\"color:#64748b;font-size:0.82rem;\">No polygons created yet.</p>" : _gePolys.map(p => `<div style="display:flex;justify-content:space-between;align-items:center;padding:7px 0;border-bottom:1px solid #f1f5f9;font-size:0.82rem;"><div><span style="display:inline-block;width:10px;height:10px;border-radius:3px;background:${p.color};margin-right:7px;"></span><b>${p.name}</b> <span style="color:#64748b;">(${p.zone_type} &bull; ${p.area_sq_km} km&sup2;)</span></div><button onclick="_geDelPoly(${p.id})" style="border:none;background:none;color:#dc2626;cursor:pointer;font-size:0.78rem;">Delete</button></div>`).join("");
  document.getElementById("ge-events-list").innerHTML = !events.length ? "<p style=\"color:#64748b;font-size:0.82rem;\">No entry/exit transitions logged yet.</p>" : events.slice(0, 15).map(e => `<div style="padding:6px 0;border-bottom:1px solid #f1f5f9;font-size:0.8rem;"><b>${e.vehicle_name}</b> <span style="color:${e.event_type === "ENTERED_POLYGON" ? "#16a34a" : "#d97706"};font-weight:600;">${e.event_type.replace("_", " ")}</span> <b>${e.polygon_name}</b> <span style="color:#94a3b8;">(${String(e.event_time).slice(0, 16)})</span></div>`).join("");
}

async function _geDrawRoadRoute(pts, col) {
  const key = pts.map(x => x.map(n => n.toFixed(3)).join(",")).join(";");
  if (!_geRouteCache[key]) {
    try {
      const coords = pts.map(x => x[1] + "," + x[0]).join(";");
      const r = await fetch("https://router.project-osrm.org/route/v1/driving/" + coords + "?overview=full&geometries=geojson");
      const d = await r.json();
      const raw = (d.routes && d.routes[0] && d.routes[0].geometry && d.routes[0].geometry.coordinates) || [];
      _geRouteCache[key] = raw.length >= 2 ? raw.map(c => [c[1], c[0]]) : pts;
    } catch (e) { console.warn("OSRM fallback:", e); _geRouteCache[key] = pts; }
  }
  L.polyline(_geRouteCache[key], { color: col, weight: 4, opacity: 0.92 }).addTo(_geLayers.vehicles);
}

window._geShareTrip = async function(tripId) {
  const t = _geTrips.find(x => x.id === tripId); if (!t) return;
  const customer_name = prompt("Customer / Receiver Name (optional):", "") || "";
  const shipment_ref = prompt("Shipment / Invoice Ref (optional):", "") || "";
  const hrs = Number(prompt("Link validity in hours (e.g. 24):", "24") || 24);
  const r = await _geApi("/api/share-links", { method: "POST", body: JSON.stringify({ trip_id: t.id, device_id: t.device_id, vehicle_name: t.vehicle_name, customer_name, shipment_ref, dest_name: t.dest_name, dest_lat: t.dest_lat, dest_lng: t.dest_lng, hours_valid: hrs }) });
  const url = location.origin + "/track/" + r.token;
  try { await navigator.clipboard.writeText(url); } catch(e) {}
  alert("Customer Live Tracking Link copied to clipboard:\n\n" + url);
  _geLoadShareLinks();
};
window._geRevokeShare = async function(id) { await _geApi("/api/share-links/" + id, { method: "DELETE" }); _geLoadShareLinks(); };
async function _geLoadShareLinks() {
  const box = document.getElementById("ge-share-list"); if (!box) return;
  const list = await _geApi("/api/share-links");
  box.innerHTML = !list.length ? "<p style=\"color:#64748b;font-size:0.8rem;\">No active customer tracking links yet. Click Share on any active trip.</p>" : list.map(l => { const u = location.origin + "/track/" + l.token; const wa = "https://wa.me" + encodeURIComponent("Track your shipment (" + l.vehicle_name + ") live: " + u); return `<div style="display:flex;justify-content:space-between;align-items:center;padding:6px 0;border-bottom:1px solid #f1f5f9;font-size:0.79rem;gap:6px;"><div><b>${l.vehicle_name}</b> &rarr; ${l.dest_name || "Zone"} <span style="color:#64748b;">(${l.view_count} views &bull; exp ${String(l.expires_at).slice(0,16)})</span></div><div style="display:flex;gap:6px;"><a href="${u}" target="_blank" style="color:#2563eb;font-weight:700;text-decoration:none;">Open</a><a href="${wa}" target="_blank" style="color:#16a34a;font-weight:700;text-decoration:none;">WhatsApp</a><button onclick="_geRevokeShare(${l.id})" style="border:none;background:none;color:#dc2626;cursor:pointer;font-weight:700;">Revoke</button></div></div>`; }).join("");
}
const _origGeRef = window._geRefreshAll; window._geRefreshAll = async function() { await _origGeRef(); await _geLoadShareLinks(); };
