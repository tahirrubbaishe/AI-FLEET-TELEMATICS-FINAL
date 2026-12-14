let _fiData = { kpis: {}, thefts: [], idlers: [], cost_per_km: [], receipts: [] }, _fiTab = "cpk";
function _fiHdr() { return { "Content-Type": "application/json", "Authorization": "Bearer " + (window.authToken || localStorage.getItem("fleet_token") || "") }; }
window.initFuelIntel = async function () {
  const root = document.getElementById("fuel-intel-root"); if (!root) return; _fiRender();
  try {
    const price = Number(window.currentFuelPricePKR || 272.89);
    const r = await fetch("/api/fuel-intel/overview?fuel_price=" + price, { headers: _fiHdr() });
    if (r.ok) _fiData = await r.json();
  } catch (e) { console.error(e); }
  const tc = document.getElementById("fuel-theft-count"); if (tc && _fiData.kpis) tc.textContent = (_fiData.kpis.suspicious_thefts || 0) + " Alerts";
  _fiRender();
};
function _fiRender() {
  const root = document.getElementById("fuel-intel-root"); if (!root) return;
  const k = _fiData.kpis || {};
  const card = (lbl, val, col) => `<div class="premium-card" style="padding:14px 16px;border-left:4px solid ${col};"><div style="font-size:0.72rem;font-weight:700;color:#64748b;">${lbl}</div><div style="font-size:1.55rem;font-weight:800;margin-top:4px;">${val}</div></div>`;
  const kpis = `<div style="display:grid;grid-template-columns:repeat(auto-fit,minmax(190px,1fr));gap:14px;margin-bottom:16px;">${card("SUSPICIOUS FUEL THEFT DROPS", k.suspicious_thefts || 0, "#dc2626")}${card("24H EXCESSIVE IDLING BURN", (k.idle_wasted_l || 0) + " L", "#f59e0b")}${card("AVG ALL-IN COST / KM", "Rs. " + (k.avg_cost_per_km || 0), "#2563eb")}${card("LOGGED FUEL RECEIPTS", (_fiData.receipts || []).length, "#16a34a")}</div>`;
  const tabs = `<div style="display:flex;justify-content:space-between;align-items:center;flex-wrap:wrap;gap:10px;margin-bottom:14px;"><div style="display:flex;gap:8px;flex-wrap:wrap;"><button onclick="_fiTab='cpk';_fiRender()" class="glass-btn ${_fiTab==="cpk"?"primary":""}">All-In Cost / KM (${(_fiData.cost_per_km||[]).length})</button><button onclick="_fiTab='theft';_fiRender()" class="glass-btn ${_fiTab==="theft"?"primary":""}">Siphoning &amp; Theft Scan (${(_fiData.thefts||[]).length})</button><button onclick="_fiTab='idle';_fiRender()" class="glass-btn ${_fiTab==="idle"?"primary":""}">Excessive Idling (${(_fiData.idlers||[]).length})</button><button onclick="_fiTab='receipts';_fiRender()" class="glass-btn ${_fiTab==="receipts"?"primary":""}">Fuel Fill-Up Receipts (${(_fiData.receipts||[]).length})</button></div><button onclick="initFuelIntel()" class="glass-btn">Refresh Intelligence</button></div>`;
  let tbl = "";
  if (_fiTab === "cpk") {
    const rows = (_fiData.cost_per_km || []).map(x => `<tr style="border-bottom:1px solid #f1f5f9;"><td style="padding:10px;font-weight:700;">${x.vehicle_name}</td><td style="padding:10px;">${x.est_km} km</td><td style="padding:10px;">Rs. ${x.fuel_cost.toLocaleString()}</td><td style="padding:10px;">Rs. ${x.toll_cost.toLocaleString()}</td><td style="padding:10px;">Rs. ${x.maint_cost.toLocaleString()}</td><td style="padding:10px;">Rs. ${x.fine_cost.toLocaleString()}</td><td style="padding:10px;font-weight:800;">Rs. ${x.total_cost.toLocaleString()}</td><td style="padding:10px;"><span style="background:${x.cost_per_km>65?"#fee2e2":"#dcfce7"};color:${x.cost_per_km>65?"#b91c1c":"#166534"};padding:3px 9px;border-radius:99px;font-weight:800;">Rs. ${x.cost_per_km}/km</span></td></tr>`).join("");
    tbl = `<table class="premium-table" style="width:100%;"><thead><tr><th>Vehicle</th><th>Distance</th><th>Fuel</th><th>Tolls</th><th>Workshop</th><th>Fines</th><th>Total Spend</th><th>All-In Cost/KM</th></tr></thead><tbody>${rows || "<tr><td colspan=8 style=text-align:center;padding:24px>No active vehicle telemetry yet.</td></tr>"}</tbody></table>`;
  } else if (_fiTab === "theft") {
    const rows = (_fiData.thefts || []).map(t => `<tr style="border-bottom:1px solid #f1f5f9;"><td style="padding:10px;font-weight:700;">${t.vehicle_name}</td><td style="padding:10px;color:#dc2626;font-weight:800;">-${t.drop_val} (${t.before} &rarr; ${t.after})</td><td style="padding:10px;">${t.mins} min</td><td style="padding:10px;"><span style="padding:3px 9px;border-radius:99px;font-weight:700;font-size:0.75rem;background:${t.suspicious?"#fee2e2":"#dcfce7"};color:${t.suspicious?"#b91c1c":"#166534"};">${t.zone}</span></td><td style="padding:10px;">${t.time}</td></tr>`).join("");
    tbl = `<table class="premium-table" style="width:100%;"><thead><tr><th>Vehicle</th><th>Sudden Drop</th><th>Duration</th><th>Polygon Zone Check</th><th>Detected At</th></tr></thead><tbody>${rows || "<tr><td colspan=5 style=text-align:center;padding:24px>No sudden fuel level drops detected in the last 48 hours.</td></tr>"}</tbody></table>`;
  } else if (_fiTab === "idle") {
    const rows = (_fiData.idlers || []).map(x => `<tr style="border-bottom:1px solid #f1f5f9;"><td style="padding:10px;font-weight:700;">${x.vehicle_name}</td><td style="padding:10px;">${x.idle_mins} mins</td><td style="padding:10px;color:#d97706;font-weight:700;">${x.wasted_liters} L</td><td style="padding:10px;font-weight:700;">Rs. ${x.idle_cost.toLocaleString()}</td></tr>`).join("");
    tbl = `<table class="premium-table" style="width:100%;"><thead><tr><th>Vehicle</th><th>24h Ignition-On Idle Time</th><th>Est. Wasted Fuel</th><th>Wasted Cost</th></tr></thead><tbody>${rows || "<tr><td colspan=4 style=text-align:center;padding:24px>No excessive idling detected in the last 24 hours.</td></tr>"}</tbody></table>`;
  } else {
    const form = `<div style="display:flex;gap:8px;flex-wrap:wrap;padding:16px;border-bottom:1px solid #e2e8f0;"><input id="fi-r-veh" class="glass-input" placeholder="Vehicle Plate / Name" style="max-width:190px;"><input id="fi-r-lit" type="number" class="glass-input" placeholder="Liters" style="max-width:110px;"><input id="fi-r-prc" type="number" class="glass-input" value="272.89" placeholder="Price/L" style="max-width:110px;"><input id="fi-r-odo" type="number" class="glass-input" placeholder="Odometer KM" style="max-width:130px;"><input id="fi-r-st" class="glass-input" placeholder="Fuel Station" style="max-width:170px;"><button onclick="_fiAddReceipt()" class="glass-btn primary" style="font-weight:700;">+ Log Fill-Up</button></div>`;
    const rows = (_fiData.receipts || []).map(rc => `<tr style="border-bottom:1px solid #f1f5f9;"><td style="padding:10px;font-weight:700;">${rc.vehicle_name}</td><td style="padding:10px;">${rc.liters} L</td><td style="padding:10px;">Rs. ${rc.unit_price}</td><td style="padding:10px;font-weight:700;">Rs. ${rc.total_cost.toLocaleString()}</td><td style="padding:10px;">${rc.odometer_km} km</td><td style="padding:10px;">${rc.station || "-"}</td></tr>`).join("");
    tbl = form + `<table class="premium-table" style="width:100%;"><thead><tr><th>Vehicle</th><th>Liters</th><th>Rate</th><th>Total Cost</th><th>Odometer</th><th>Station</th></tr></thead><tbody>${rows || "<tr><td colspan=6 style=text-align:center;padding:24px>No fuel receipts logged yet.</td></tr>"}</tbody></table>`;
  }
  root.innerHTML = `<div class="premium-card" style="padding:20px 24px;"><h3 class="section-title" style="margin-bottom:14px;">Fuel Theft, Idling &amp; True All-In Cost-per-KM Intelligence</h3>${kpis}${tabs}<div style="overflow-x:auto;">${tbl}</div></div>`;
}
window._fiAddReceipt = async function () {
  const vehicle_name = document.getElementById("fi-r-veh")?.value.trim(); const liters = Number(document.getElementById("fi-r-lit")?.value || 0);
  if (!vehicle_name || liters <= 0) return alert("Enter vehicle name and liters.");
  await fetch("/api/fuel-intel/receipts", { method: "POST", headers: _fiHdr(), body: JSON.stringify({ vehicle_name, liters, unit_price: Number(document.getElementById("fi-r-prc")?.value || 272.89), odometer_km: Number(document.getElementById("fi-r-odo")?.value || 0), station: document.getElementById("fi-r-st")?.value || "" }) });
  await initFuelIntel();
};

document.addEventListener('click', (e) => { if (e.target.closest('[data-view="fuel"]')) setTimeout(() => { if (typeof initFuelIntel === 'function') initFuelIntel(); }, 250); });
setTimeout(() => { if (document.getElementById('fuel-intel-root') && typeof initFuelIntel === 'function') initFuelIntel(); }, 600);
