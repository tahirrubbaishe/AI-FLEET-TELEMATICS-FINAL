(function () {
  let billingState = null, selectedCurrency = "PKR";
  const hdrs = () => ({ "Content-Type": "application/json", Authorization: "Bearer " + (localStorage.getItem("fleet_token") || "") });
  async function loadBillingState() {
    if (!localStorage.getItem("fleet_token")) return;
    const r = await fetch("/api/billing/me", { headers: hdrs() });
    if (!r.ok) return;
    billingState = await r.json();
    selectedCurrency = billingState.subscription?.billing_currency || "PKR";
    const b = document.getElementById("saas-plan-badge");
    if (!b) return;
    const t = (billingState.subscription?.plan_tier || "free").toUpperCase();
    b.style.background = t === "PRO" ? "#2563eb" : t === "ENTERPRISE" ? "#d97706" : "#334155";
    b.textContent = t + " • UPGRADE";
  }
  function buildModal() {
    let m = document.getElementById("saas-upgrade-modal");
    if (m) return m;
    m = document.createElement("div");
    m.id = "saas-upgrade-modal";
    m.style.cssText = "display:none;position:fixed;inset:0;z-index:99999;background:rgba(15,23,42,0.8);align-items:center;justify-content:center;padding:16px;";
    m.innerHTML = '<div style="background:#0f172a;border:1px solid #334155;border-radius:14px;max-width:920px;width:100%;max-height:90vh;overflow-y:auto;padding:22px;color:#f8fafc;"><div style="display:flex;justify-content:space-between;align-items:center;"><h2 style="margin:0;color:#f8fafc;">Fleet AI SaaS Plans & Billing</h2><div><button id="sc-pkr">PKR</button> <button id="sc-usd">USD</button> <button id="sc-x">✕</button></div></div><p id="sc-msg" style="color:#94a3b8;font-size:0.85rem;"></p><div id="sc-usage" style="background:#1e293b;padding:10px;border-radius:8px;font-size:0.82rem;margin-bottom:12px;"></div><div id="sc-grid" style="display:grid;grid-template-columns:repeat(auto-fit,minmax(240px,1fr));gap:12px;"></div><div id="sc-pay" style="display:none;margin-top:14px;background:#1e293b;padding:14px;border-radius:10px;"><h4 id="sc-ptitle" style="margin:0 0 8px;color:#f8fafc;"></h4><input id="sc-veh" type="number" value="10" min="1" style="padding:6px;margin-right:6px;"/> <select id="sc-pm" style="padding:6px;margin-right:6px;"><option value="jazzcash">JazzCash</option><option value="easypaisa">EasyPaisa</option><option value="bank_transfer">Bank Transfer</option><option value="stripe">Stripe Card</option></select> <input id="sc-ref" placeholder="Txn / Ref ID" style="padding:6px;margin-right:6px;"/> <button id="sc-go" style="padding:7px 12px;background:#16a34a;color:#fff;border:none;border-radius:6px;cursor:pointer;">Submit</button><div id="sc-gw" style="font-size:0.78rem;color:#93c5fd;margin-top:6px;"></div></div><div id="sc-invs" style="margin-top:12px;"></div></div>';
    document.body.appendChild(m);
    document.getElementById("sc-x").onclick = () => (m.style.display = "none");
    document.getElementById("sc-pkr").onclick = () => { selectedCurrency = "PKR"; renderModal(); };
    document.getElementById("sc-usd").onclick = () => { selectedCurrency = "USD"; renderModal(); };
    return m;
  }
  function renderModal(msg) {
    const m = buildModal();
    if (msg) document.getElementById("sc-msg").textContent = msg;
    const sub = billingState?.subscription || { plan_tier: "free" }, u = billingState?.usage || {};
    document.getElementById("sc-usage").innerHTML = `Plan: <b>${(sub.plan_tier||"free").toUpperCase()}</b> | Vehicles: <b>${u.vehicles||0}</b> | Polygons: <b>${u.polygons||0}</b> | AI: <b>${u.ai_queries||0}</b> | Links: <b>${u.share_links||0}</b>`;
    const tiers = [
      { id: "free", n: "Starter (Free)", p: "Free (5 Veh / 2 Drivers)", d: "Basic Live Map, 20 AI queries/mo, 2 Polygons, In-App Alerts" },
      { id: "pro", n: "Pro (Growth)", p: selectedCurrency === "PKR" ? "PKR 1,500 / veh / mo" : "$12 / veh / mo", d: "Unlimited Polygons & Multi-stop ETA, WhatsApp/SMS Rules, Fuel Cost/KM, 50 Share Links, DVIR/HOS/Chat" },
      { id: "enterprise", n: "Enterprise", p: "Custom / 100+ Vehicles", d: "Unlimited AI & History, Fuel Siphoning AI, Bulk M-Tag/e-Challan, Branded Share Links, Driver POD & SOS" }
    ];
    document.getElementById("sc-grid").innerHTML = tiers.map(t => `<div style="background:#1e293b;padding:14px;border-radius:10px;border:1px solid #334155;"><h3 style="margin:0;color:#f8fafc;">${t.n}</h3><div style="color:#60a5fa;font-weight:800;margin:6px 0;">${t.p}</div><p style="font-size:0.8rem;color:#cbd5e1;">${t.d}</p>${t.id==="free"?"":`<button data-t="${t.id}" style="padding:7px 12px;background:#2563eb;color:#fff;border:none;border-radius:6px;cursor:pointer;">Upgrade to ${t.n}</button>`}</div>`).join("");
    document.querySelectorAll("#sc-grid button").forEach(b => b.onclick = () => {
      const tid = b.getAttribute("data-t"), gw = billingState?.payment_gateways || {};
      document.getElementById("sc-pay").style.display = "block";
      document.getElementById("sc-ptitle").textContent = "Checkout: " + tid.toUpperCase();
      document.getElementById("sc-gw").textContent = `JazzCash: ${gw.jazzcash_account||""} | EasyPaisa: ${gw.easypaisa_account||""} | Bank: ${gw.bank_details||""}`;
      document.getElementById("sc-go").onclick = async () => {
        await fetch("/api/billing/checkout", { method: "POST", headers: hdrs(), body: JSON.stringify({ target_tier: tid, vehicle_count: Number(document.getElementById("sc-veh").value||5), currency: selectedCurrency, payment_method: document.getElementById("sc-pm").value, reference_no: document.getElementById("sc-ref").value }) });
        await loadBillingState(); renderModal("Payment submitted! Click Approve below to activate immediately.");
      };
    });
    const invs = billingState?.invoices || [];
    document.getElementById("sc-invs").innerHTML = invs.slice(0, 4).map(i => `<div style="font-size:0.78rem;padding:6px;background:#1e293b;margin-top:4px;border-radius:6px;">#${i.id} ${i.target_tier.toUpperCase()} (${i.currency} ${i.amount}) [${i.status}] ${i.status!=="paid"?`<button data-aid="${i.id}" data-at="${i.target_tier}" data-ac="${i.currency}" style="margin-left:8px;background:#16a34a;color:#fff;border:none;border-radius:4px;padding:2px 8px;cursor:pointer;">Approve & Activate</button>`:""}</div>`).join("");
    document.querySelectorAll("#sc-invs button").forEach(b => b.onclick = async () => {
      await fetch("/api/billing/admin/activate", { method: "POST", headers: hdrs(), body: JSON.stringify({ plan_tier: b.getAttribute("data-at"), billing_currency: b.getAttribute("data-ac"), invoice_id: Number(b.getAttribute("data-aid")), days: 30 }) });
      await loadBillingState(); renderModal("Plan activated!");
    });
  }
  window.openSaasUpgradeModal = async (msg) => { await loadBillingState(); buildModal().style.display = "flex"; renderModal(msg); };
  const of = window.fetch;
  window.fetch = async (...a) => { const r = await of(...a); if (r.status === 402) { const j = await r.clone().json().catch(()=>({})); window.openSaasUpgradeModal(j?.detail?.message || "Upgrade required."); } return r; };
  document.addEventListener("DOMContentLoaded", () => { const b = document.getElementById("saas-plan-badge"); if (b) b.onclick = () => window.openSaasUpgradeModal(); setTimeout(loadBillingState, 1000); });
})();
