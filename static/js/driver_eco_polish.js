(function () {
  let latestRows = [], currentSel = null;
  const hdrs = () => ({ Authorization: "Bearer " + (localStorage.getItem("fleet_token") || "") });
  const setTxt = (id, v) => { const el = document.getElementById(id); if (el) el.textContent = v; };

  function cleanMedals() {
    document.querySelectorAll("#driver-leaderboard-body td:first-child").forEach((td, i) => {
      const bg = i === 0 ? "linear-gradient(135deg,#fef3c7,#fde68a);color:#92400e" : i === 1 ? "linear-gradient(135deg,#f1f5f9,#cbd5e1);color:#334155" : i === 2 ? "linear-gradient(135deg,#ffedd5,#fed7aa);color:#9a3412" : "rgba(99,102,241,0.1);color:#4f46e5";
      td.innerHTML = `<span style="display:inline-block;min-width:30px;text-align:center;padding:3px 8px;border-radius:999px;font-weight:800;font-size:0.74rem;background:${bg};">#${i + 1}</span>`;
    });
  }
  function syncProfileAndBoxes(sel) {
    if (!sel) return;
    setTxt("intel-driver-name", sel.name || "Driver");
    setTxt("intel-vehicle-name", sel.vehicle || "Unassigned");
    setTxt("intel-eco-score", sel.score ?? 100);
    const bar = document.getElementById("intel-score-bar");
    if (bar) bar.style.width = `${sel.score ?? 100}%`;
    const brk = Number(sel.brake || 0), idleM = Math.round(Number(sel.idle_minutes || 0));
    setTxt("stat-braking-total", brk);
    setTxt("stat-braking-penalized", Math.max(0, brk - 2));
    setTxt("stat-braking-grace", Math.min(2, brk));
    setTxt("stat-acceleration", Number(sel.accel || 0));
    setTxt("stat-cornering", Number(sel.corner || 0));
    setTxt("stat-idle-penalty", Math.min(20, Math.floor(idleM / 30)));
    setTxt("stat-idle-mins", `${idleM} min`);
  }
  function suggestCoachingTip(sel) {
    if (!sel) return "Maintain steady speed (50-80 km/h) and minimize prolonged idling.";
    if (Number(sel.idle_minutes || 0) > 60) return `Hi ${sel.name}, ${Math.round(sel.idle_minutes)} mins of idling was recorded on ${sel.vehicle} (~${sel.idle_cost_pkr} PKR). Please switch off the engine during stops longer than 3 minutes.`;
    if (Number(sel.brake || 0) > 2) return `Hi ${sel.name}, ${sel.brake} harsh braking events were detected on ${sel.vehicle}. Keep a 3-second following distance and brake smoothly.`;
    if (Number(sel.hos_hours || 0) >= 8) return `Hi ${sel.name}, you have driven ${sel.hos_hours}h today (10h limit). Please schedule a mandatory rest break soon.`;
    return `Great job ${sel.name}! Your Eco-Score on ${sel.vehicle} is ${sel.score}/100. Keep up the smooth driving.`;
  }

  async function openCoachingModal(sel) {
    if (!sel) { alert("Click any vehicle or driver row in the Leaderboard first."); return; }
    let m = document.getElementById("drv-coaching-modal");
    if (!m) { m = document.createElement("div"); m.id = "drv-coaching-modal"; m.style.cssText = "display:none;position:fixed;inset:0;z-index:99999;background:rgba(15,23,42,0.68);backdrop-filter:blur(4px);align-items:center;justify-content:center;padding:16px;"; document.body.appendChild(m); }
    m.style.display = "flex";
    const hr = await fetch(`/api/analytics/driver/coaching/history?device_id=${sel.device_id || ""}`, { headers: hdrs() }).catch(() => null);
    const logs = hr && hr.ok ? ((await hr.json()).logs || []) : [];
    m.innerHTML = `<div class="ds-card" style="max-width:520px;width:100%;padding:24px;border-radius:16px;box-shadow:0 24px 48px rgba(0,0,0,0.28);">
      <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:10px;"><h3 style="margin:0;font-size:1.1rem;">Send Driver Coaching Alert</h3><button id="dc-x" class="ds-btn ds-btn-ghost ds-btn-sm">✕</button></div>
      <div style="padding:10px 12px;border-radius:10px;background:rgba(37,99,235,0.08);font-size:0.82rem;margin-bottom:12px;">Recipient: <strong>${sel.name}</strong> • Vehicle: <strong>${sel.vehicle}</strong> • Eco-Score: <strong>${sel.score}/100</strong></div>
      <label style="font-size:0.78rem;font-weight:700;">Coaching Category</label>
      <select id="dc-cat" class="ds-select" style="margin:4px 0 10px;"><option value="idling_fuel">Idling &amp; Fuel Saving</option><option value="harsh_driving">Harsh Braking / Speeding</option><option value="hos_fatigue">HOS Shift &amp; Fatigue</option><option value="recognition">Positive Eco Recognition</option></select>
      <label style="font-size:0.78rem;font-weight:700;">Message (Delivered to Driver App Inbox &amp; Alerts)</label>
      <textarea id="dc-msg" class="ds-input" rows="3" style="margin:4px 0 12px;width:100%;">${suggestCoachingTip(sel)}</textarea>
      <div style="display:flex;gap:8px;justify-content:flex-end;margin-bottom:14px;"><button id="dc-cancel" class="ds-btn ds-btn-secondary ds-btn-sm">Cancel</button><button id="dc-send" class="ds-btn ds-btn-primary ds-btn-sm">Send Coaching Alert</button></div>
      <div style="border-top:1px solid var(--ds-border);padding-top:10px;"><strong style="font-size:0.78rem;">Recent Coaching History</strong>${logs.length ? logs.slice(0,4).map(l => `<div style="font-size:0.75rem;color:var(--ds-text-muted);margin-top:6px;padding:6px 8px;border-radius:8px;background:rgba(148,163,184,0.08);"><strong>[${String(l.created_at||"").slice(0,16)}]</strong> ${l.message}</div>`).join("") : '<div style="font-size:0.75rem;color:var(--ds-text-muted);margin-top:4px;">No coaching messages sent yet.</div>'}</div>
    </div>`;
    document.getElementById("dc-x").onclick = () => (m.style.display = "none");
    document.getElementById("dc-cancel").onclick = () => (m.style.display = "none");
    document.getElementById("dc-send").onclick = async () => { const btn = document.getElementById("dc-send"), msg = (document.getElementById("dc-msg")?.value || "").trim(); if (!msg || !btn) return; btn.disabled = true; btn.textContent = "Sending..."; const res = await fetch("/api/analytics/driver/coaching/send", { method: "POST", headers: { ...hdrs(), "Content-Type": "application/json" }, body: JSON.stringify({ driver_id: sel.driver_id, device_id: sel.device_id, driver_name: sel.name, vehicle_name: sel.vehicle, category: document.getElementById("dc-cat")?.value || "eco_driving", message: msg, channels: ["driver_app", "alert_log"] }) }); if (res.ok) { if (typeof showToast === "function") showToast(`Coaching alert sent to ${sel.name}`); openCoachingModal(sel); } else { btn.disabled = false; btn.textContent = "Retry Send"; } };
  }
  function renderEcoFuelHosCards(sel) {
    currentSel = sel;
    const host = document.getElementById("driver-profile-card")?.parentElement;
    if (!host || !latestRows.length) return;
    let panel = document.getElementById("eco-fuel-hos-strip");
    if (!panel) { panel = document.createElement("div"); panel.id = "eco-fuel-hos-strip"; panel.style.cssText = "display:grid;grid-template-columns:repeat(auto-fit,minmax(340px,1fr));gap:16px;margin-bottom:18px;"; host.parentElement.insertBefore(panel, host); }
    const n = latestRows.length, avgSc = document.getElementById("drv-avg-score")?.textContent || (latestRows.reduce((s, r) => s + Number(r.score || 100), 0) / n).toFixed(1);
    const totDist = latestRows.reduce((s, r) => s + Number(r.distance_km || 0), 0).toFixed(1), totFuel = latestRows.reduce((s, r) => s + Number(r.fuel_liters || 0), 0).toFixed(1);
    const totWaste = latestRows.reduce((s, r) => s + Number(r.idle_cost_pkr || 0), 0), hosOk = latestRows.filter((r) => r.hos_status === "Compliant").length;
    const hosPct = sel ? Math.min(100, Math.round((Number(sel.hos_hours || 0) / 10) * 100)) : 0;
    const hosClr = sel && sel.hos_status === "HOS Exceeded" ? "#dc2626" : sel && sel.hos_status === "Near Limit" ? "#d97706" : "#16a34a";
    panel.innerHTML = `<div class="premium-card" style="padding:18px;border-radius:14px;border-top:3px solid #16a34a;"><div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:12px;"><div><div style="font-size:0.7rem;font-weight:700;text-transform:uppercase;color:#16a34a;letter-spacing:.5px;">Fleet-Wide Telemetry</div><strong style="font-size:0.96rem;">Organization Eco, Fuel &amp; HOS (${n} Vehicles)</strong></div><span style="padding:4px 11px;border-radius:999px;background:#dcfce7;color:#166534;font-weight:800;font-size:0.78rem;">Score: ${avgSc}/100</span></div><div style="display:grid;grid-template-columns:repeat(3,1fr);gap:10px;padding-top:10px;border-top:1px solid var(--ds-border,#e2e8f0);font-size:0.82rem;"><div><div style="color:var(--ds-text-muted);font-size:0.74rem;">Distance &amp; Fuel</div><strong style="font-size:0.9rem;">${Number(totDist).toLocaleString()} km • ${Number(totFuel).toLocaleString()} L</strong></div><div><div style="color:var(--ds-text-muted);font-size:0.74rem;">Idling Fuel Waste</div><strong style="font-size:0.9rem;color:#dc2626;">${Number(totWaste).toLocaleString()} PKR</strong></div><div><div style="color:var(--ds-text-muted);font-size:0.74rem;">HOS Compliant</div><strong style="font-size:0.9rem;color:#16a34a;">${hosOk} / ${n} Active</strong></div></div></div><div class="premium-card" style="padding:18px;border-radius:14px;border-top:3px solid #2563eb;"><div style="display:flex;justify-content:space-between;align-items:center;gap:8px;margin-bottom:12px;"><div><div style="font-size:0.7rem;font-weight:700;text-transform:uppercase;color:#2563eb;letter-spacing:.5px;">Individual Vehicle Focus</div><strong style="font-size:0.96rem;">${sel ? `${sel.vehicle} (${sel.name})` : "Click any row below to inspect"}</strong></div><div style="display:flex;gap:6px;align-items:center;"><span style="padding:3px 9px;border-radius:999px;background:rgba(37,99,235,0.12);color:#2563eb;font-weight:700;font-size:0.74rem;">${sel ? (sel.hos_status || "Compliant") : "Ready"}</span><button id="btn-open-coaching" class="ds-btn ds-btn-primary ds-btn-sm" style="padding:5px 11px;font-size:0.76rem;">Send Coaching Alert</button></div></div><div style="display:grid;grid-template-columns:repeat(3,1fr);gap:10px;padding-top:10px;border-top:1px solid var(--ds-border,#e2e8f0);font-size:0.82rem;margin-bottom:10px;"><div><div style="color:var(--ds-text-muted);font-size:0.74rem;">Fuel Efficiency</div><strong>${sel ? `${sel.fuel_liters || 0} L (${sel.km_per_liter || 0} km/L)` : "—"}</strong></div><div><div style="color:var(--ds-text-muted);font-size:0.74rem;">Idle Waste</div><strong style="color:#d97706;">${sel ? `${sel.idle_minutes || 0}m (${sel.idle_cost_pkr || 0} PKR)` : "—"}</strong></div><div><div style="color:var(--ds-text-muted);font-size:0.74rem;">HOS Shift (10h)</div><strong>${sel ? `${sel.hos_hours || 0}h used • ${sel.hos_remaining ?? 10}h left` : "—"}</strong></div></div><div style="height:6px;background:rgba(148,163,184,0.2);border-radius:999px;overflow:hidden;"><div style="width:${hosPct}%;height:100%;background:${hosClr};transition:width .3s;"></div></div></div>`;
    const cbtn = document.getElementById("btn-open-coaching");
    if (cbtn) cbtn.onclick = () => openCoachingModal(currentSel);
  }
  async function syncDriverEcoFuelHos() {
    if (!localStorage.getItem("fleet_token")) return;
    cleanMedals();
    const days = window.driverCurrentPeriod || 30;
    const res = await fetch(`/api/analytics/driver/leaderboard?days=${days}`, { headers: hdrs() }).catch(() => null);
    if (!res || !res.ok) return;
    latestRows = await res.json();
    renderEcoFuelHosCards(currentSel);
    const tbody = document.getElementById("driver-leaderboard-body");
    if (!tbody) return;
    tbody.querySelectorAll("tr").forEach((tr, i) => {
      const dTxt = (tr.children[1]?.textContent || "").trim();
      const vTxt = (tr.children[2]?.textContent || "").split("\n")[0].trim();
      const row = latestRows.find(r => (vTxt && String(r.vehicle||"").trim() === vTxt) || (dTxt && String(r.name||"").trim() === dTxt)) || latestRows[i];
      if (!row) return;
      tr.addEventListener("click", () => { currentSel = row; renderEcoFuelHosCards(row); });
      if (!tr.dataset.enriched) {
        tr.dataset.enriched = "1";
        const vehTd = tr.children[2];
        if (vehTd) vehTd.innerHTML += `<div style="font-size:0.72rem;color:#2563eb;margin-top:3px;font-weight:500;">${row.distance_km} km • ${row.fuel_liters} L (${row.km_per_liter} km/L) • HOS: ${row.hos_hours}h/10h (${row.hos_status})</div>`;
      }
    });
    cleanMedals();
  }
  var _origSel = window.selectDriverVehicle;
  window.selectDriverVehicle = function(deviceId, name, source) {
    if (typeof _origSel === "function") _origSel(deviceId, name, source);
    var q = String(name || "").toLowerCase().trim();
    var m = latestRows.find(function(r){ return (deviceId && Number(r.device_id)===Number(deviceId)) || (q && (String(r.vehicle||"").toLowerCase()===q || String(r.name||"").toLowerCase()===q)); });
    if (m) { currentSel = m; renderEcoFuelHosCards(m); }
  };
  document.addEventListener("click", (e) => { if (e.target.closest('.nav-item[data-view="driver"], [onclick*="changeDriverPeriod"]')) setTimeout(syncDriverEcoFuelHos, 500); });
  document.addEventListener("DOMContentLoaded", () => { setTimeout(syncDriverEcoFuelHos, 1400); });
})();
