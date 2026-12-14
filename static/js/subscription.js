(function () {
  let subState = { active_modules: ["core"], monthly_total: 0, currency: "PKR" };
  let catalog = [], usageMap = {}, pendingCheckout = [], pendingPayMethod = "raast", payInstructions = {};
  const hdrs = () => ({ "Content-Type": "application/json", Authorization: "Bearer " + (localStorage.getItem("fleet_token") || "") });
  const VIEW_MOD_MAP = { workshop: "workshop", planner: "maintenance", maintenance: "maintenance", inspections: "inspections", fuel: "analytics", analytics: "analytics", rta: "compliance" };

  async function refreshSubscription() {
    if (!localStorage.getItem("fleet_token")) return;
    const [r1, r2, r3, r4] = await Promise.all([fetch("/api/subscription/current", { headers: hdrs() }), fetch("/api/subscription/catalog", { headers: hdrs() }), fetch("/api/subscription/usage", { headers: hdrs() }), fetch("/api/subscription/payment-instructions")]); if (r4.ok) payInstructions = (await r4.json()).methods || {};
    if (r1.ok) subState = await r1.json();
    if (r2.ok) catalog = (await r2.json()).modules || [];
    if (r3.ok) usageMap = (await r3.json()).usage || {};
    applySidebarLocks(); renderSubscriptionView();
  }
  function applySidebarLocks() {
    const active = new Set(subState.active_modules || ["core"]);
    const badge = document.getElementById("saas-plan-badge");
    if (badge) { badge.style.background = active.size > 1 ? "#2563eb" : "#475569"; badge.textContent = `${active.size} MODS • ${Number(subState.monthly_total || 0).toLocaleString()} PKR`; }
    document.querySelectorAll(".nav-item[data-view]").forEach((el) => {
      const mod = VIEW_MOD_MAP[el.getAttribute("data-view")];
      if (!mod) return;
      const locked = !active.has(mod);
      el.style.opacity = locked ? "0.62" : "1";
      let lockTag = el.querySelector(".mod-lock-tag");
      if (locked && !lockTag) { lockTag = document.createElement("span"); lockTag.className = "mod-lock-tag"; lockTag.textContent = " 🔒"; el.appendChild(lockTag); }
      else if (!locked && lockTag) lockTag.remove();
    });
  }
  function goToSubscriptionSettings() {
    if (typeof switchView === "function") switchView("settings");
    if (typeof switchSettingsPanel === "function") switchSettingsPanel("subscription");
    refreshSubscription();
  }
  function openUpgradePrompt(modObj) {
    let m = document.getElementById("mod-upgrade-modal");
    if (!m) { m = document.createElement("div"); m.id = "mod-upgrade-modal"; m.style.cssText = "display:none;position:fixed;inset:0;z-index:99999;background:rgba(15,23,42,0.65);align-items:center;justify-content:center;padding:16px;"; document.body.appendChild(m); }
    m.style.display = "flex";
    m.innerHTML = `<div class="ds-card" style="max-width:440px;width:100%;padding:22px;border-radius:14px;"><h3 style="margin:0 0 8px;">Unlock ${modObj.name}</h3><p style="margin:0 0 12px;color:var(--ds-text-muted);font-size:0.88rem;">${modObj.description || ""}</p><div style="font-size:1.05rem;font-weight:800;color:#2563eb;margin-bottom:16px;">${Number(modObj.price_monthly).toLocaleString()} PKR / month</div><div style="display:flex;gap:8px;"><button id="mp-accept" class="ds-btn ds-btn-primary ds-btn-sm">Accept &amp; Pay</button><button id="mp-later" class="ds-btn ds-btn-secondary ds-btn-sm">Later (7d)</button><button id="mp-dismiss" class="ds-btn ds-btn-ghost ds-btn-sm">Dismiss</button></div></div>`;
    const sendResp = async (act) => { await fetch(`/api/subscription/prompts/${modObj.code}/respond`, { method: "POST", headers: hdrs(), body: JSON.stringify({ action: act }) }); m.style.display = "none"; if (act === "accept") { pendingCheckout = [modObj.code]; goToSubscriptionSettings(); } };
    document.getElementById("mp-accept").onclick = () => sendResp("accept"); document.getElementById("mp-later").onclick = () => sendResp("later"); document.getElementById("mp-dismiss").onclick = () => sendResp("dismiss");
  }
  function renderSubscriptionView() {
    const root = document.getElementById("subscription-root");
    if (!root) return;
    const active = new Set(subState.active_modules || ["core"]);
    const sumCodes = (codes) => catalog.reduce((s, m) => (codes.includes(m.code) ? s + Number(m.price_monthly || 0) : s), 0); const presets = [{ n: "Pro Bundle", codes: ["workshop", "maintenance", "inspections", "inventory", "analytics"] }, { n: "Enterprise Bundle", codes: ["workshop", "maintenance", "inspections", "inventory", "analytics", "compliance", "ai_copilot", "notifications"] }, { n: "Full Platform", codes: ["workshop", "maintenance", "inspections", "inventory", "analytics", "compliance", "ai_copilot", "notifications", "multiuser"] }].map((pr) => ({ ...pr, p: `${sumCodes(pr.codes).toLocaleString()} PKR` }));
    const payMods = catalog.filter((m) => pendingCheckout.includes(m.code));
    const paySum = payMods.reduce((s, m) => s + Number(m.price_monthly || 0), 0);
    const payHtml = payMods.length ? `<div class="ds-card" style="padding:16px;margin-bottom:16px;border:1.5px solid #2563eb;"><h4 style="margin:0 0 6px;">Complete Payment (${paySum.toLocaleString()} PKR/mo)</h4><div style="font-size:0.84rem;color:var(--ds-text-muted);margin-bottom:10px;">${payMods.map((m) => `${m.name} (${Number(m.price_monthly).toLocaleString()} PKR)`).join(", ")}</div><div style="display:flex;gap:8px;flex-wrap:wrap;"><select id="sub-pay-method" class="ds-input" style="max-width:220px;"><optgroup label="International"><option value="card">Visa / Mastercard</option><option value="swift_wire">SWIFT / Wire</option><option value="payoneer">Payoneer</option></optgroup><optgroup label="Pakistan (PKR)"><option value="raast">Raast</option><option value="bank_transfer">Bank Transfer (IBFT)</option><option value="jazzcash">JazzCash</option><option value="easypaisa">EasyPaisa</option></optgroup></select><input id="sub-pay-ref" class="ds-input" placeholder="Transaction Ref #" style="max-width:210px;"/><button id="sub-confirm-pay" class="ds-btn ds-btn-primary ds-btn-sm">Submit Payment Proof</button></div><div id="sub-pay-details" style="font-size:0.82rem;margin-top:8px;padding:10px 12px;border-radius:8px;border:1px solid var(--ds-border,#cbd5e1);"></div><div style="font-size:0.75rem;color:var(--ds-text-muted);margin-top:6px;">Modules stay locked until payment is verified.</div></div>` : "";
    const cardsHtml = catalog.map((m) => {
      const isAct = active.has(m.code), isPend = m.state === "pending", u = usageMap[m.code] || { label: "Records", count: 0 };
      const bdr = isAct ? "1.5px solid #16a34a" : isPend ? "1.5px solid #d97706" : "1px solid var(--ds-border,#e2e8f0)";
      const btn = m.code === "core" ? '<span style="font-size:0.75rem;color:var(--ds-text-muted);">Included Free</span>' : isAct ? `<button data-cancel="${m.code}" class="ds-btn ds-btn-ghost ds-btn-sm" style="color:#dc2626;">Cancel</button>` : isPend ? `<button data-verify="${m.code}" class="ds-btn ds-btn-primary ds-btn-sm">Verify &amp; Activate</button>` : `<button data-add="${m.code}" class="ds-btn ds-btn-primary ds-btn-sm">Select &amp; Pay</button>`;
      return `<div class="ds-card" style="padding:16px;display:flex;flex-direction:column;justify-content:space-between;border:${bdr};"><div><div style="display:flex;justify-content:space-between;gap:8px;"><strong>${m.name}</strong><span style="font-size:0.68rem;font-weight:700;padding:2px 8px;border-radius:999px;background:rgba(37,99,235,0.12);color:#2563eb;">${isAct ? "ACTIVE" : isPend ? "PENDING" : m.tier.toUpperCase()}</span></div><p style="font-size:0.82rem;color:var(--ds-text-muted);margin:8px 0;">${m.description || ""}</p><div style="font-size:0.8rem;color:#2563eb;font-weight:600;margin-bottom:10px;">Live Usage: ${u.count.toLocaleString()} ${u.label}</div></div><div style="display:flex;justify-content:space-between;align-items:center;padding-top:10px;border-top:1px solid var(--ds-border,#e2e8f0);"><span style="font-weight:800;">${Number(m.price_monthly).toLocaleString()} PKR/mo</span>${btn}</div></div>`;
    }).join("");
    root.innerHTML = `<div class="ds-card" style="padding:18px;margin-bottom:16px;display:flex;justify-content:space-between;align-items:center;flex-wrap:wrap;gap:12px;"><div><h3 style="margin:0;">Subscription, Modules &amp; Live Usage</h3><div style="color:var(--ds-text-muted);font-size:0.82rem;margin-top:4px;">Next Billing: ${subState.next_billing_date || "—"} • Active: ${active.size}</div></div><div style="font-size:1.2rem;font-weight:800;color:#2563eb;">Monthly Bill: ${Number(subState.monthly_total || 0).toLocaleString()} PKR</div></div>${payHtml}<div style="display:flex;gap:8px;flex-wrap:wrap;margin-bottom:16px;">${presets.map((pr, idx) => `<button data-preset="${idx}" class="ds-btn ds-btn-secondary ds-btn-sm">${pr.n} (${pr.p})</button>`).join("")}</div><div style="display:grid;grid-template-columns:repeat(auto-fill,minmax(280px,1fr));gap:14px;">${cardsHtml}</div><div class="ds-card" style="padding:16px;margin-top:18px;">
      <details><summary style="cursor:pointer;font-weight:700;font-size:0.95rem;">Super-Admin: Edit Module Prices &amp; Reset Upgrade Prompts</summary>
      <div style="overflow-x:auto;margin-top:12px;"><table style="width:100%;border-collapse:collapse;font-size:0.82rem;">
        <thead><tr style="text-align:left;border-bottom:1px solid var(--ds-border,#e2e8f0);"><th style="padding:6px;">Module</th><th style="padding:6px;">Tier</th><th style="padding:6px;">Price (PKR/mo)</th><th style="padding:6px;">Dismissals</th><th style="padding:6px;">Actions</th></tr></thead>
        <tbody>${catalog.map((m) => `<tr style="border-bottom:1px solid var(--ds-border,#e2e8f0);"><td style="padding:6px;"><strong>${m.name}</strong> <small style="color:var(--ds-text-muted);">(${m.code})</small></td><td style="padding:6px;">${m.tier.toUpperCase()}</td><td style="padding:6px;"><input data-pinput="${m.code}" type="number" value="${m.price_monthly}" class="ds-input" style="max-width:110px;padding:4px 8px;"/></td><td style="padding:6px;">${m.dismiss_count || 0}</td><td style="padding:6px;display:flex;gap:6px;"><button data-psave="${m.code}" class="ds-btn ds-btn-primary ds-btn-sm">Save Price</button><button data-preset-p="${m.code}" class="ds-btn ds-btn-secondary ds-btn-sm">Reset Prompt</button></td></tr>`).join("")}</tbody>
      </table></div></details></div>`;
    root.querySelectorAll("[data-preset]").forEach((b) => (b.onclick = () => { pendingCheckout = presets[Number(b.getAttribute("data-preset"))].codes; renderSubscriptionView(); }));
    root.querySelectorAll("[data-add]").forEach((b) => (b.onclick = () => { pendingCheckout = [b.getAttribute("data-add")]; renderSubscriptionView(); }));
    root.querySelectorAll("[data-cancel]").forEach((b) => (b.onclick = async () => { await fetch(`/api/subscription/modules/${b.getAttribute("data-cancel")}/cancel`, { method: "POST", headers: hdrs() }); await refreshSubscription(); }));
    root.querySelectorAll("[data-verify]").forEach((b) => (b.onclick = async () => { await fetch(`/api/subscription/modules/${b.getAttribute("data-verify")}/activate`, { method: "POST", headers: hdrs() }); await refreshSubscription(); }));
    root.querySelectorAll("[data-psave]").forEach((b) => (b.onclick = async () => { const c = b.getAttribute("data-psave"); const val = Number(root.querySelector(`[data-pinput="${c}"]`)?.value || 0); await fetch(`/api/subscription/admin/modules/${c}`, { method: "PATCH", headers: hdrs(), body: JSON.stringify({ price_monthly: val }) }); await refreshSubscription(); }));
    root.querySelectorAll("[data-preset-p]").forEach((b) => (b.onclick = async () => { await fetch(`/api/subscription/prompts/${b.getAttribute("data-preset-p")}/reset`, { method: "POST", headers: hdrs() }); await refreshSubscription(); }));
    const REF_HINTS = {
      card: "Invoice / Checkout Ref (never enter card #)",
      swift_wire: "SWIFT / MT103 Wire Reference",
      payoneer: "Payoneer Payment ID",
      raast: "Raast Reference #",
      bank_transfer: "IBFT / Bank Reference #",
      jazzcash: "JazzCash Txn ID",
      easypaisa: "EasyPaisa Txn ID"
    };
    const mSel = document.getElementById("sub-pay-method");
    const rInp = document.getElementById("sub-pay-ref");
    const dBox = document.getElementById("sub-pay-details");
    const syncHint = () => {
      if (rInp) rInp.placeholder = REF_HINTS[pendingPayMethod] || "Transaction / Receipt Ref #";
      if (!dBox) return;
      const cur = payInstructions[pendingPayMethod];
      if (!cur || !cur.configured) {
        dBox.textContent = "Receiving details for this method are not published yet. Do not guess an account.";
        return;
      }
      const parts = [cur.label, cur.account_title, cur.primary, cur.secondary].filter(Boolean);
      dBox.textContent = parts.join(" · ");
    };
    if (mSel) {
      mSel.value = pendingPayMethod;
      syncHint();
      mSel.onchange = () => { pendingPayMethod = mSel.value; syncHint(); };
    }
    const cbtn = document.getElementById("sub-confirm-pay");
    if (cbtn) cbtn.onclick = async () => {
      const ref = (document.getElementById("sub-pay-ref")?.value || "").trim();
      if (!ref) { alert("Enter Transaction / Receipt Reference # first."); return; }
      const mth = document.getElementById("sub-pay-method")?.value || pendingPayMethod || "raast";
      for (const c of pendingCheckout) {
        const res = await fetch(`/api/subscription/modules/${c}/request-payment?method=${encodeURIComponent(mth)}&ref=${encodeURIComponent(ref)}`, { method: "POST", headers: hdrs() });
        if (!res.ok) {
          const err = await res.json().catch(() => ({}));
          alert(err.detail || "Could not submit payment proof.");
          return;
        }
      }
      pendingCheckout = []; await refreshSubscription();
    };
  }
  window.initSubscription = refreshSubscription;
  document.addEventListener("click", (e) => { const nav = e.target.closest(".nav-item[data-view]"); if (!nav) return; const mod = VIEW_MOD_MAP[nav.getAttribute("data-view")]; if (mod && !(subState.active_modules || ["core"]).includes(mod)) { const mObj = catalog.find((x) => x.code === mod); if (mObj) { e.preventDefault(); e.stopPropagation(); openUpgradePrompt(mObj); } } }, true);
  document.addEventListener("DOMContentLoaded", async () => { const badge = document.getElementById("saas-plan-badge"); if (badge) badge.onclick = goToSubscriptionSettings; await refreshSubscription(); const sp = new URLSearchParams(location.search); const pm = sp.get("payment_method"); if (["card", "swift_wire", "payoneer", "raast", "bank_transfer", "jazzcash", "easypaisa"].includes(pm)) pendingPayMethod = pm; const qp = sp.get("checkout_modules"); if (qp) { pendingCheckout = qp.split(",").filter(c => c && c !== "core"); if (pendingCheckout.length) goToSubscriptionSettings(); } });
})();
