(function () {
  let state = {}, auditLogs = [];
  const hdrs = () => ({ "Content-Type": "application/json", Authorization: "Bearer " + (localStorage.getItem("fleet_token") || "") });
  const toast = (m) => (typeof showToast === "function" ? showToast(m) : alert(m));

  
  
  const PANEL_GROUPS = {
    overview: ["overview", "appearance"],
    profile: ["profile", "subscription"],
    fleet: ["fleet", "maps"],
    notifications: ["notifications"],
    sync: ["sync", "integrations"],
    ai: ["ai", "about"],
  };
  const RENAMES = { overview: "General & Branding", profile: "Account & Billing", fleet: "Fleet & Maps", notifications: "Notifications", sync: "Sync & Developer API", ai: "AI & System" };
  const MERGED_OUT = new Set(["appearance", "subscription", "maps", "integrations", "about"]);

  function consolidateSettingsTabs() {
    const nav = document.querySelector("#view-settings .ds-settings-nav");
    if (!nav || nav.dataset.consolidated) return;
    nav.dataset.consolidated = "1";
    nav.querySelectorAll(".ds-settings-nav-label").forEach((l) => (l.style.display = "none"));
    nav.querySelectorAll(".ds-settings-nav-item").forEach((btn) => {
      const k = btn.getAttribute("data-settings-nav");
      if (MERGED_OUT.has(k)) { btn.style.display = "none"; return; }
      if (RENAMES[k]) {
        const ic = btn.querySelector("i, svg");
        btn.innerHTML = "";
        if (ic) btn.appendChild(ic);
        btn.append(" " + RENAMES[k]);
      }
      btn.onclick = () => activateGroup(k);
    });
    window.switchSettingsPanel = activateGroup;
    activateGroup("overview");
  }

  function activateGroup(key) {
    const targetKey = Object.keys(PANEL_GROUPS).find((g) => PANEL_GROUPS[g].includes(key)) || "overview";
    const showSet = new Set(PANEL_GROUPS[targetKey]);
    document.querySelectorAll("#view-settings .ds-settings-nav-item").forEach((b) => b.classList.toggle("active", b.getAttribute("data-settings-nav") === targetKey));
    document.querySelectorAll("#view-settings .settings-panel").forEach((p) => {
      const pid = p.id.replace("settings-panel-", "");
      p.style.display = showSet.has(pid) ? "block" : "none";
    });
    if (targetKey === "profile" && typeof initSubscription === "function") initSubscription();
  }

  
  const PANEL_GROUPS = { overview: ["overview", "appearance"], profile: ["profile", "subscription"], fleet: ["fleet", "maps"], notifications: ["notifications"], sync: ["sync", "integrations"], ai: ["ai", "about"] };
  const RENAMES = { overview: "General & Branding", profile: "Account & Billing", fleet: "Fleet & Maps", notifications: "Notifications", sync: "Sync & Developer API", ai: "AI & System" };
  const MERGED_OUT = new Set(["appearance", "subscription", "maps", "integrations", "about"]);

  function consolidateSettingsTabs() {
    const nav = document.querySelector("#view-settings .ds-settings-nav");
    if (!nav || nav.dataset.consolidated) return;
    nav.dataset.consolidated = "1";
    nav.querySelectorAll(".ds-settings-nav-label").forEach((l) => (l.style.display = "none"));
    nav.querySelectorAll(".ds-settings-nav-item").forEach((btn) => {
      const k = btn.getAttribute("data-settings-nav");
      if (MERGED_OUT.has(k)) { btn.style.display = "none"; return; }
      if (RENAMES[k]) { const ic = btn.querySelector("i, svg"); btn.innerHTML = ""; if (ic) btn.appendChild(ic); btn.append(" " + RENAMES[k]); }
      btn.onclick = () => activateGroup(k);
    });
    window.switchSettingsPanel = activateGroup;
    activateGroup("overview");
  }

  function activateGroup(key) {
    const targetKey = Object.keys(PANEL_GROUPS).find((g) => PANEL_GROUPS[g].includes(key)) || "overview";
    const showSet = new Set(PANEL_GROUPS[targetKey]);
    document.querySelectorAll("#view-settings .ds-settings-nav-item").forEach((b) => b.classList.toggle("active", b.getAttribute("data-settings-nav") === targetKey));
    document.querySelectorAll("#view-settings .settings-panel").forEach((p) => { const pid = p.id.replace("settings-panel-", ""); p.style.display = showSet.has(pid) ? "block" : "none"; });
    if (targetKey === "profile" && typeof initSubscription === "function") initSubscription();
    if (typeof safeCreateIcons === "function") safeCreateIcons();
  }

  function polishSettingsNav() {
    document.querySelectorAll("#view-settings a").forEach((a) => { if (a.innerHTML.includes("â€º")) a.innerHTML = a.innerHTML.replace(/â€º/g, "/"); });
    const nav = document.querySelector("#view-settings .ds-settings-nav");
    if (!nav || document.getElementById("settings-quick-search")) return;
    const box = document.createElement("div");
    box.style.cssText = "padding:0 var(--ds-space-5) 12px;";
    box.innerHTML = '<input id="settings-quick-search" class="ds-input" placeholder="Search settings..." style="font-size:0.8rem;padding:6px 10px;"/>';
    nav.insertBefore(box, nav.children[1]);
    document.getElementById("settings-quick-search").oninput = (e) => {
      const q = (e.target.value || "").toLowerCase().trim();
      nav.querySelectorAll(".ds-settings-nav-item").forEach((btn) => { const k = btn.getAttribute('data-settings-nav'); btn.style.display = !MERGED_OUT.has(k) && (!q || btn.textContent.toLowerCase().includes(q)) ? '' : 'none'; });
    };
  }

  function fixSidebarPill() {
    const b = document.getElementById("saas-plan-badge");
    const r = document.getElementById("role-display");
    if (r) r.style.flexWrap = "wrap";
    if (b) { b.style.whiteSpace = "nowrap"; b.style.display = "inline-block"; b.style.lineHeight = "1.2"; }
  }

  async function loadEnterpriseSettings() {
    fixSidebarPill(); consolidateSettingsTabs(); polishSettingsNav();
    if (!localStorage.getItem("fleet_token")) return;
    const res = await fetch("/api/settings", { headers: hdrs() }).catch(() => null);
    if (!res || !res.ok) return;
    const data = await res.json();
    state = data.settings || {};
    auditLogs = data.audit_log || [];
    hydrateFields();
    renderEnterpriseBlocks();
  }
  function hydrateFields() {
    const map = { "setting-company": "company_name", "setting-distance-unit": "distance_unit", "setting-fuel-unit": "fuel_unit", "setting-refresh-interval": "refresh_interval", "setting-quiet-start": "quiet_start", "setting-quiet-end": "quiet_end", "setting-speed-limit": "speed_limit", "setting-idle-threshold": "idle_threshold", "setting-map-zoom": "map_zoom", "setting-sync-interval": "sync_interval", "setting-ai-style": "ai_style" };
    Object.entries(map).forEach(([id, k]) => { const el = document.getElementById(id); if (el && state[k] !== undefined) el.value = state[k]; });
    const cks = { "setting-auto-refresh": "auto_refresh", "setting-quiet-hours": "quiet_hours", "setting-map-cluster": "map_cluster", "setting-map-labels": "map_labels", "setting-map-traffic": "map_traffic", "setting-auto-sync": "auto_sync", "setting-ai-enabled": "ai_enabled" };
    Object.entries(cks).forEach(([id, k]) => { const el = document.getElementById(id); if (el && state[k] !== undefined) el.checked = Boolean(state[k]); });
  }

  async function persistSection(section, updates, msg) {
    const res = await fetch("/api/settings", { method: "PUT", headers: hdrs(), body: JSON.stringify({ section, updates }) });
    if (res.ok) { const d = await res.json(); state = d.settings || state; toast(msg || "Settings saved to database"); loadEnterpriseSettings(); }
  }
  function injectBox(panelId, boxId, html) {
    const p = document.getElementById(panelId);
    if (!p) return;
    let box = document.getElementById(boxId);
    if (!box) { box = document.createElement("div"); box.id = boxId; box.className = "ds-card"; box.style.cssText = "padding:18px;margin-top:16px;"; p.appendChild(box); }
    box.innerHTML = html;
  }

  function renderEnterpriseBlocks() {
    injectBox("settings-panel-overview", "ent-overview-box", `
      <h4 style="margin:0 0 12px;">Organization Branding, Tax &amp; Currency</h4>
      <div style="display:grid;grid-template-columns:repeat(auto-fit,minmax(210px,1fr));gap:12px;">
        <div><label style="font-size:0.78rem;color:var(--ds-text-muted);">NTN / Tax Registration #</label><input id="ent-ntn" class="ds-input" value="${state.company_ntn || ""}" placeholder="e.g. 1234567-8"/></div>
        <div><label style="font-size:0.78rem;color:var(--ds-text-muted);">Default Billing Currency</label><select id="ent-cur" class="ds-select"><option value="PKR" ${state.currency==="PKR"?"selected":""}>PKR (Pakistani Rupee)</option><option value="USD" ${state.currency==="USD"?"selected":""}>USD (US Dollar)</option><option value="AED" ${state.currency==="AED"?"selected":""}>AED (UAE Dirham)</option></select></div>
        <div><label style="font-size:0.78rem;color:var(--ds-text-muted);">Company Logo (Reports &amp; Share Links)</label><input id="ent-logo-file" type="file" accept="image/*" class="ds-input"/></div>
      </div>
      ${state.company_logo ? `<img src="${state.company_logo}" alt="Logo" style="height:42px;margin-top:10px;border-radius:6px;border:1px solid var(--ds-border);padding:3px;"/>` : ""}
      <div style="margin-top:14px;"><button id="ent-save-overview" class="ds-btn ds-btn-primary ds-btn-sm">Save Organization &amp; Branding</button></div>`);

    injectBox("settings-panel-fleet", "ent-fleet-box", `
      <h4 style="margin:0 0 12px;">Fuel Theft &amp; Driver Shift Policies</h4>
      <div style="display:grid;grid-template-columns:repeat(auto-fit,minmax(200px,1fr));gap:12px;">
        <div><label style="font-size:0.78rem;color:var(--ds-text-muted);">Fuel Siphoning Drop Alert (%)</label><input id="ent-fuel-drop" type="number" class="ds-input" value="${state.fuel_drop_pct ?? 8}"/></div>
        <div><label style="font-size:0.78rem;color:var(--ds-text-muted);">Max Driver Shift (Hours)</label><input id="ent-shift-hrs" type="number" class="ds-input" value="${state.max_shift_hours ?? 10}"/></div>
      </div>
      <div style="margin-top:14px;"><button id="ent-save-fleet" class="ds-btn ds-btn-primary ds-btn-sm">Save Fleet &amp; Safety Policies</button></div>`);
    injectBox("settings-panel-maps", "ent-maps-box", `
      <h4 style="margin:0 0 12px;">Default Depot Viewport</h4>
      <div style="display:flex;gap:10px;flex-wrap:wrap;">
        <input id="ent-lat" type="number" step="0.0001" class="ds-input" style="max-width:170px;" value="${state.map_lat ?? 24.8607}" placeholder="Latitude"/>
        <input id="ent-lng" type="number" step="0.0001" class="ds-input" style="max-width:170px;" value="${state.map_lng ?? 67.0011}" placeholder="Longitude"/>
        <button id="ent-save-maps" class="ds-btn ds-btn-primary ds-btn-sm">Save Map Settings</button>
      </div>`);

    injectBox("settings-panel-integrations", "ent-int-box", `
      <h4 style="margin:0 0 12px;">ERP Webhook &amp; Developer API Key</h4>
      <div style="display:flex;gap:8px;flex-wrap:wrap;margin-bottom:10px;">
        <input id="ent-webhook" class="ds-input" style="max-width:360px;" value="${state.webhook_url || ""}" placeholder="https://yourcompany.com"/>
        <button id="ent-save-webhook" class="ds-btn ds-btn-primary ds-btn-sm">Save Webhook</button>
      </div>
      <div style="display:flex;gap:8px;flex-wrap:wrap;align-items:center;">
        <input readonly class="ds-input" style="max-width:360px;font-family:monospace;" value="${state.api_key || "No API key generated yet"}"/>
        <button id="ent-gen-key" class="ds-btn ds-btn-secondary ds-btn-sm">Generate / Rotate API Key</button>
      </div>`);

    injectBox("settings-panel-about", "ent-audit-box", `
      <h4 style="margin:0 0 10px;">Recent Configuration Audit Log</h4>
      ${auditLogs.length ? auditLogs.map((a) => `<div style="font-size:0.8rem;padding:6px 0;border-bottom:1px solid var(--ds-border);"><strong>[${a.section}]</strong> ${a.summary} <span style="color:var(--ds-text-muted);">(${String(a.created_at || "").slice(0, 19)})</span></div>`).join("") : '<div style="font-size:0.8rem;color:var(--ds-text-muted);">No changes recorded yet.</div>'}`);

    document.getElementById("ent-save-overview").onclick = () => persistSection("overview", { company_name: document.getElementById("setting-company")?.value, company_ntn: document.getElementById("ent-ntn")?.value, currency: document.getElementById("ent-cur")?.value, distance_unit: document.getElementById("setting-distance-unit")?.value, fuel_unit: document.getElementById("setting-fuel-unit")?.value, auto_refresh: document.getElementById("setting-auto-refresh")?.checked, refresh_interval: Number(document.getElementById("setting-refresh-interval")?.value || 30) }, "Organization & branding saved");
    document.getElementById("ent-logo-file").onchange = (e) => { const f = e.target.files?.[0]; if (!f) return; const r = new FileReader(); r.onload = async () => { await fetch("/api/settings/logo", { method: "POST", headers: hdrs(), body: JSON.stringify({ data_url: r.result }) }); loadEnterpriseSettings(); toast("Company logo updated"); }; r.readAsDataURL(f); };
    document.getElementById("ent-save-fleet").onclick = () => persistSection("fleet", { speed_limit: Number(document.getElementById("setting-speed-limit")?.value || 100), idle_threshold: Number(document.getElementById("setting-idle-threshold")?.value || 10), fuel_drop_pct: Number(document.getElementById("ent-fuel-drop")?.value || 8), max_shift_hours: Number(document.getElementById("ent-shift-hrs")?.value || 10) }, "Fleet & safety thresholds saved");
    document.getElementById("ent-save-maps").onclick = () => persistSection("maps", { map_zoom: Number(document.getElementById("setting-map-zoom")?.value || 12), map_lat: Number(document.getElementById("ent-lat")?.value || 24.8607), map_lng: Number(document.getElementById("ent-lng")?.value || 67.0011), map_cluster: document.getElementById("setting-map-cluster")?.checked, map_labels: document.getElementById("setting-map-labels")?.checked, map_traffic: document.getElementById("setting-map-traffic")?.checked }, "Map preferences saved");
    document.getElementById("ent-save-webhook").onclick = () => persistSection("integrations", { webhook_url: document.getElementById("ent-webhook")?.value || "" }, "Webhook URL saved");
    document.getElementById("ent-gen-key").onclick = async () => { await fetch("/api/settings/api-key", { method: "POST", headers: hdrs() }); loadEnterpriseSettings(); toast("New API key generated"); };
  }

  document.addEventListener("DOMContentLoaded", () => { setTimeout(loadEnterpriseSettings, 900); });
})();
