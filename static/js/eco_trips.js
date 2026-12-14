(function () {
  let ecoData = { organization: {}, vehicles: [] };
  let rangeDays = 7, searchFilter = "", selectedDeviceId = null;
  const hdrs = () => ({ Authorization: "Bearer " + (localStorage.getItem("fleet_token") || "") });

  async function loadEcoFleet() {
    const root = document.getElementById("eco-trips-root");
    if (!root || !localStorage.getItem("fleet_token")) return;
    root.innerHTML = '<div class="ds-card" style="padding:24px;text-align:center;">Loading Organization &amp; Individual Eco-Driving Analytics...</div>';
    const to = new Date();
    const from = new Date(to.getTime() - rangeDays * 86400000);
    const url = `/api/v1/vehicles/trips/eco/fleet?from=${encodeURIComponent(from.toISOString())}&to=${encodeURIComponent(to.toISOString())}&limit_vehicles=50`;
    const res = await fetch(url, { headers: hdrs() }).catch(() => null);
    if (res && res.ok) ecoData = await res.json();
    renderEcoView();
  }
  function renderEcoView() {
    const root = document.getElementById("eco-trips-root");
    if (!root) return;
    const org = ecoData.organization || {};
    const list = (ecoData.vehicles || []).filter((v) => !searchFilter || `${v.vehicleName} ${v.driverName}`.toLowerCase().includes(searchFilter));
    const selVeh = (ecoData.vehicles || []).find((v) => v.deviceId === selectedDeviceId);

    const kpis = `
      <div style="display:grid;grid-template-columns:repeat(auto-fit,minmax(170px,1fr));gap:12px;margin-bottom:16px;">
        <div class="ds-card" style="padding:16px;"><div style="font-size:0.75rem;color:var(--ds-text-muted);">Organization Eco-Score</div><div style="font-size:1.6rem;font-weight:800;color:#16a34a;">${org.fleetEcoScore ?? 100} <small style="font-size:0.85rem;">(Grade ${org.fleetGrade || "A"})</small></div></div>
        <div class="ds-card" style="padding:16px;"><div style="font-size:0.75rem;color:var(--ds-text-muted);">Vehicles / Distance</div><div style="font-size:1.3rem;font-weight:800;">${org.vehicleCount ?? 0} Veh • ${Number(org.totalDistanceKm || 0).toLocaleString()} km</div></div>
        <div class="ds-card" style="padding:16px;"><div style="font-size:0.75rem;color:var(--ds-text-muted);">Est. Fuel / Idling Waste</div><div style="font-size:1.25rem;font-weight:800;color:#2563eb;">${Number(org.totalFuelLiters || 0).toLocaleString()} L <small style="color:#dc2626;">(${Number(org.estimatedWastePkr || 0).toLocaleString()} PKR idle)</small></div></div>
        <div class="ds-card" style="padding:16px;"><div style="font-size:0.75rem;color:var(--ds-text-muted);">Safety Violations</div><div style="font-size:1.25rem;font-weight:800;color:#d97706;">${org.totalOverspeed ?? 0} Speed • ${org.totalHarsh ?? 0} Harsh</div></div>
      </div>`;

    const rows = list.length ? list.map((v, idx) => `
      <tr style="border-bottom:1px solid var(--ds-border,#e2e8f0);">
        <td style="padding:10px;font-weight:700;">#${idx + 1}</td>
        <td style="padding:10px;"><strong>${v.vehicleName}</strong><div style="font-size:0.75rem;color:var(--ds-text-muted);">${v.driverName}</div></td>
        <td style="padding:10px;"><span style="padding:3px 9px;border-radius:999px;font-weight:800;font-size:0.78rem;background:${v.ecoScore >= 85 ? "#dcfce7" : v.ecoScore >= 70 ? "#fef3c7" : "#fee2e2"};color:${v.ecoScore >= 85 ? "#166534" : v.ecoScore >= 70 ? "#92400e" : "#991b1b"};">${v.ecoScore} (${v.ecoGrade})</span></td>
        <td style="padding:10px;">${v.tripCount}</td>
        <td style="padding:10px;">${v.distanceKm} km</td>
        <td style="padding:10px;">${v.estFuelLiters} L</td>
        <td style="padding:10px;">${v.stopMinutes} min</td>
        <td style="padding:10px;">${v.overspeedCount} / ${v.harshCount}</td>
        <td style="padding:10px;"><button data-vid="${v.deviceId}" class="ds-btn ds-btn-primary ds-btn-sm">Inspect Trips</button></td>
      </tr>`).join("") : '<tr><td colspan="9" style="padding:18px;text-align:center;color:var(--ds-text-muted);">No vehicle trips found in selected date range.</td></tr>';
    const drill = selVeh ? `
      <div class="ds-card" style="padding:18px;margin-top:16px;border:1.5px solid #2563eb;">
        <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:10px;">
          <div><h3 style="margin:0;">${selVeh.vehicleName} — Individual Trip &amp; Eco Breakdown (${selVeh.driverName})</h3><div style="font-size:0.82rem;color:#2563eb;margin-top:3px;">Coaching Tip: ${selVeh.coachingTip || "Maintain steady highway speed and minimize idling."}</div></div>
          <button id="eco-close-drill" class="ds-btn ds-btn-ghost ds-btn-sm">✕ Close</button>
        </div>
        <div style="overflow-x:auto;"><table style="width:100%;border-collapse:collapse;font-size:0.8rem;">
          <thead><tr style="text-align:left;border-bottom:1px solid var(--ds-border);"><th style="padding:7px;">Start</th><th style="padding:7px;">Route (From → To)</th><th style="padding:7px;">Distance</th><th style="padding:7px;">Max Speed</th><th style="padding:7px;">Fuel</th><th style="padding:7px;">Eco Score</th><th style="padding:7px;">Events</th></tr></thead>
          <tbody>${(selVeh.trips || []).map((t) => `<tr style="border-bottom:1px solid var(--ds-border);"><td style="padding:7px;">${String(t.startTime || "").replace("T", " ").slice(0, 16)}</td><td style="padding:7px;">${t.startAddress || "—"} → ${t.endAddress || "—"}</td><td style="padding:7px;">${t.distanceKm} km</td><td style="padding:7px;">${Math.round(t.maxSpeedKmh || 0)} km/h</td><td style="padding:7px;">${t.estFuelLiters} L</td><td style="padding:7px;"><strong>${t.ecoScore}</strong> (${t.ecoGrade})</td><td style="padding:7px;">${(t.events || []).length} events</td></tr>`).join("")}</tbody>
        </table></div>
      </div>` : "";

    root.innerHTML = `
      <div class="ds-card" style="padding:16px;margin-bottom:16px;display:flex;justify-content:space-between;align-items:center;flex-wrap:wrap;gap:10px;">
        <div><h2 style="margin:0;font-size:1.2rem;">Trips &amp; Eco-Driving Intelligence</h2><div style="font-size:0.82rem;color:var(--ds-text-muted);">Organization-wide fleet scorecard &amp; individual vehicle driving behavior</div></div>
        <div style="display:flex;gap:8px;flex-wrap:wrap;align-items:center;">
          <input id="eco-search" class="ds-input" placeholder="Filter vehicle or driver..." value="${searchFilter}" style="max-width:210px;"/>
          <button data-days="1" class="ds-btn ${rangeDays===1?"ds-btn-primary":"ds-btn-secondary"} ds-btn-sm">24h</button>
          <button data-days="7" class="ds-btn ${rangeDays===7?"ds-btn-primary":"ds-btn-secondary"} ds-btn-sm">7 Days</button>
          <button data-days="30" class="ds-btn ${rangeDays===30?"ds-btn-primary":"ds-btn-secondary"} ds-btn-sm">30 Days</button>
        </div>
      </div>${kpis}
      <div class="ds-card" style="padding:16px;overflow-x:auto;">
        <h3 style="margin:0 0 10px;font-size:1rem;">Individual Vehicle Eco-Leaderboard</h3>
        <table style="width:100%;border-collapse:collapse;font-size:0.83rem;">
          <thead><tr style="text-align:left;border-bottom:1px solid var(--ds-border);"><th style="padding:8px;">Rank</th><th style="padding:8px;">Vehicle &amp; Driver</th><th style="padding:8px;">Eco-Score</th><th style="padding:8px;">Trips</th><th style="padding:8px;">Distance</th><th style="padding:8px;">Fuel</th><th style="padding:8px;">Stop/Idle</th><th style="padding:8px;">Speed / Harsh</th><th style="padding:8px;">Details</th></tr></thead>
          <tbody>${rows}</tbody>
        </table>
      </div>${drill}`;

    root.querySelectorAll("[data-days]").forEach((b) => (b.onclick = () => { rangeDays = Number(b.getAttribute("data-days")); loadEcoFleet(); }));
    root.querySelectorAll("[data-vid]").forEach((b) => (b.onclick = async () => { selectedDeviceId = Number(b.getAttribute("data-vid")); const v = (ecoData.vehicles||[]).find(x=>x.deviceId===selectedDeviceId); if (v && !v.trips.length) { const to = new Date(), fr = new Date(to.getTime() - rangeDays*86400000); const r = await fetch(`/api/v1/vehicles/trips/eco?deviceId=${selectedDeviceId}&from=${encodeURIComponent(fr.toISOString())}&to=${encodeURIComponent(to.toISOString())}`, { headers: hdrs() }); if (r.ok) { const d = await r.json(); v.trips = d.trips || []; } } renderEcoView(); }));
    const sb = document.getElementById("eco-search");
    if (sb) sb.oninput = (e) => { searchFilter = (e.target.value || "").toLowerCase().trim(); renderEcoView(); };
    const cb = document.getElementById("eco-close-drill");
    if (cb) cb.onclick = () => { selectedDeviceId = null; renderEcoView(); };
  }
  window.initEcoTrips = loadEcoFleet;
  document.addEventListener("click", (e) => { if (e.target.closest('.nav-item[data-view="eco-trips"]')) setTimeout(loadEcoFleet, 50); });
  if (document.getElementById("view-eco-trips") && !document.getElementById("view-eco-trips").classList.contains("hidden-view")) loadEcoFleet();
})();
