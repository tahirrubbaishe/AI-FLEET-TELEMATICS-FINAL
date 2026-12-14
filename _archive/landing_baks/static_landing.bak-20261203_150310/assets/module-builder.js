(async function () {
  const selected = new Set(["core"]);
  let mods = [], presets = [];
  const r = await fetch("/api/subscription/public-catalog").catch(() => null);
  if (r && r.ok) { const d = await r.json(); mods = d.modules || []; presets = d.presets || []; }
  if (!mods.length) return;

  const fab = document.createElement("button");
  fab.textContent = "⚡ Build Custom Plan (PKR)";
  fab.style.cssText = "position:fixed;bottom:22px;right:22px;z-index:99998;padding:12px 18px;border-radius:999px;border:1px solid #3b82f6;background:#0f172a;color:#f8fafc;font-weight:700;cursor:pointer;box-shadow:0 12px 28px rgba(0,0,0,.45);";
  document.body.appendChild(fab);

  const modal = document.createElement("div");
  modal.style.cssText = "display:none;position:fixed;inset:0;z-index:99999;background:rgba(9,13,22,.82);backdrop-filter:blur(6px);align-items:center;justify-content:center;padding:16px;";
  document.body.appendChild(modal);
  fab.onclick = () => { modal.style.display = "flex"; render(); };
  function render() {
    let sum = 0; mods.forEach((m) => { if (selected.has(m.code)) sum += Number(m.price_monthly || 0); });
    const pBtns = presets.map((p, i) => `<button data-pi="${i}" style="padding:7px 12px;border-radius:8px;border:1px solid #3b82f6;background:#1e293b;color:#f8fafc;font-weight:700;cursor:pointer;">${p.name} (${Number(p.price_monthly).toLocaleString()} PKR)</button>`).join("");
    const cards = mods.map((m) => { const on = selected.has(m.code); return `<div data-mc="${m.code}" style="cursor:pointer;background:#111827;border:1.5px solid ${on ? "#2563eb" : "#1f2937"};border-radius:10px;padding:12px;"><div style="display:flex;justify-content:space-between;color:#f8fafc;"><strong>${m.name}</strong><span style="font-size:.68rem;color:#60a5fa;">${m.tier.toUpperCase()}</span></div><p style="font-size:.78rem;color:#94a3b8;margin:6px 0;">${m.description || ""}</p><div style="display:flex;justify-content:space-between;"><b style="color:#60a5fa;">${Number(m.price_monthly).toLocaleString()} PKR/mo</b><span style="font-size:.75rem;font-weight:700;color:${on ? "#4ade80" : "#64748b"};">${m.code === "core" ? "INCLUDED" : on ? "✓ SELECTED" : "+ ADD"}</span></div></div>`; }).join("");
    const href = "/admin?checkout_modules=" + encodeURIComponent(Array.from(selected).join(","));
    modal.innerHTML = `<div style="background:#090d16;border:1px solid #334155;border-radius:16px;max-width:940px;width:100%;max-height:90vh;overflow-y:auto;padding:22px;color:#f8fafc;"><div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:12px;"><h2 style="margin:0;color:#f8fafc;">A-Telematics Modular Pricing Calculator</h2><button id="mb-x" style="background:#1e293b;color:#fff;border:1px solid #334155;border-radius:8px;padding:6px 12px;cursor:pointer;">✕</button></div><div style="display:flex;gap:8px;flex-wrap:wrap;margin-bottom:14px;">${pBtns}</div><div style="display:grid;grid-template-columns:repeat(auto-fill,minmax(250px,1fr));gap:10px;">${cards}</div><div style="margin-top:16px;padding:14px;background:#111827;border:1px solid #2563eb;border-radius:12px;display:flex;justify-content:space-between;align-items:center;flex-wrap:wrap;gap:10px;"><div><div style="font-size:.78rem;color:#94a3b8;">Selected: ${Array.from(selected).join(", ")}</div><div style="font-size:1.25rem;font-weight:800;color:#60a5fa;">Total: ${sum.toLocaleString()} PKR / month</div></div><a href="${href}" style="padding:10px 18px;background:#2563eb;color:#fff;border-radius:8px;font-weight:700;text-decoration:none;">Continue to Portal &amp; Activate →</a></div></div>`;
    document.getElementById("mb-x").onclick = () => (modal.style.display = "none");
    modal.querySelectorAll("[data-pi]").forEach((b) => (b.onclick = () => { selected.clear(); presets[Number(b.getAttribute("data-pi"))].modules.forEach((c) => selected.add(c)); render(); }));
    modal.querySelectorAll("[data-mc]").forEach((c) => (c.onclick = () => { const code = c.getAttribute("data-mc"); if (code === "core") return; selected.has(code) ? selected.delete(code) : selected.add(code); render(); }));
  }
})();
