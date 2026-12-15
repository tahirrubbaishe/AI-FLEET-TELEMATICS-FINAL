(function () {
  var P = [
    { id: "teltonika", l: "Teltonika (FMB920/120)", p: "5027", s: "setparam 2004:3.107.39.112;2005:5027" },
    { id: "gt06", l: "Concox / GT06", p: "5023", s: "SERVER,0,3.107.39.112,5023,0#" },
    { id: "gps103", l: "Coban / GPS103", p: "5001", s: "adminip123456 3.107.39.112 5001" },
    { id: "h02", l: "Sinotrack / H02", p: "5013", s: "8040000 3.107.39.112 5013" }
  ];
  function run() {
    var s = document.getElementById("zero-fleet-onboarding-slot");
    var k = document.getElementById("kpi-total-v2");
    if (!s || !k) return;
    var r = (k.textContent || "").trim();
    if (!r || r.indexOf("Loading") !== -1) return;
    var n = parseInt(r.replace(/[^0-9]/g, ""), 10);
    if (isNaN(n) || n > 0) { s.style.display = "none"; return; }
    s.style.display = "block";
    if (s.dataset.ok) return;
    s.dataset.ok = "1";
    var card = document.createElement("div");
    card.className = "premium-card";
    card.style.cssText = "margin-bottom:18px;padding:22px;border:1px solid #bfdbfe;background:#f8fbff;border-radius:16px;";
    var badge = document.createElement("span");
    badge.style.cssText = "background:#dbeafe;color:#1d4ed8;font-size:0.72rem;font-weight:800;padding:4px 10px;border-radius:999px;";
    badge.textContent = "0 VEHICLES CONNECTED";
    var h3 = document.createElement("h3");
    h3.style.cssText = "margin:8px 0 4px;font-size:1.18rem;font-weight:800;color:#0f172a;";
    h3.textContent = "Add Your First Vehicle (IMEI + Tracker Port)";
    var p = document.createElement("p");
    p.style.cssText = "margin:0 0 12px;font-size:0.84rem;color:#475569;";
    p.textContent = "Register your vehicle plate and GPS IMEI below, then point your device to 3.107.39.112.";
    var grid = document.createElement("div");
    grid.style.cssText = "display:grid;grid-template-columns:repeat(auto-fit,minmax(200px,1fr));gap:10px;margin-bottom:12px;";
    var inPlate = document.createElement("input");
    inPlate.placeholder = "Plate (e.g. KHI-9012)";
    inPlate.style.cssText = "padding:10px;border:1px solid #cbd5e1;border-radius:10px;background:#fff;";
    var inImei = document.createElement("input");
    inImei.placeholder = "Tracker IMEI (15 digits)";
    inImei.style.cssText = "padding:10px;border:1px solid #cbd5e1;border-radius:10px;font-family:monospace;background:#fff;";
    var sel = document.createElement("select");
    sel.style.cssText = "padding:10px;border:1px solid #cbd5e1;border-radius:10px;background:#fff;";
    P.forEach(function (x) { var o = document.createElement("option"); o.value = x.id; o.textContent = x.l + " - Port " + x.p; o.dataset.p = x.p; o.dataset.s = x.s; sel.appendChild(o); });
    var btn = document.createElement("button");
    btn.type = "button"; btn.className = "glass-btn primary"; btn.textContent = "+ Connect Vehicle";
    btn.style.cssText = "padding:10px 16px;font-weight:700;border-radius:10px;";
    grid.appendChild(inPlate); grid.appendChild(inImei); grid.appendChild(sel); grid.appendChild(btn);
    var info = document.createElement("div");
    info.style.cssText = "font-size:0.81rem;color:#334155;background:#fff;padding:10px 12px;border-radius:10px;border:1px solid #e2e8f0;";
    var cfg = document.createElement("span");
    cfg.textContent = "Server: 3.107.39.112 | Port: 5027 | SMS: setparam 2004:3.107.39.112;2005:5027";
    var st = document.createElement("span");
    st.style.cssText = "margin-left:12px;font-weight:700;color:#2563eb;";
    info.appendChild(cfg); info.appendChild(st);
    card.appendChild(badge); card.appendChild(h3); card.appendChild(p); card.appendChild(grid); card.appendChild(info);
    s.appendChild(card);
    sel.onchange = function () { var o = sel.options[sel.selectedIndex]; cfg.textContent = "Server: 3.107.39.112 | Port: " + o.dataset.p + " | SMS: " + o.dataset.s; };
    btn.onclick = async function () {
      var plate = inPlate.value.trim(), imei = inImei.value.trim();
      if (!plate || !imei) { st.style.color = "#dc2626"; st.textContent = "Enter Plate & IMEI"; return; }
      btn.disabled = true; st.style.color = "#2563eb"; st.textContent = "Connecting...";
      var tok = localStorage.getItem("token") || localStorage.getItem("access_token") || "";
      var hdr = { "Content-Type": "application/json" }; if (tok) hdr["Authorization"] = "Bearer " + tok;
      try {
        var res = await fetch("/api/admin/onboarding/first-vehicle", { method: "POST", headers: hdr, body: JSON.stringify({ registration: plate, imei: imei, protocol: sel.value }) });
        var d = await res.json(); if (!res.ok) throw new Error(d.detail || "Error");
        st.style.color = "#059669"; st.textContent = "Connected! Reloading..."; setTimeout(function () { location.reload(); }, 800);
      } catch (e) { btn.disabled = false; st.style.color = "#dc2626"; st.textContent = e.message; }
    };
  }
  setInterval(run, 1200);
})();
