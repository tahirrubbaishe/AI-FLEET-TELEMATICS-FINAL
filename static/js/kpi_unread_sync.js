(function(){
const hdr=()=>({Authorization:'Bearer '+(localStorage.getItem('fleet_token')||window.authToken||'')});
async function sync(){
  const el=document.getElementById('kpi-alerts-count-v2'); if(!el) return;
  try{
    const r=await fetch('/api/fleet/fdb/alerts/unread-count',{headers:hdr()});
    if(!r.ok) return;
    const d=await r.json(), n=Number(d.unread ?? d.count ?? 0);
    if(Number.isFinite(n)) el.textContent=n.toLocaleString();
  }catch{}
}
const orig=window.fetchAlertUnreadCount;
if(typeof orig==='function'){window.fetchAlertUnreadCount=function(){const r=orig.apply(this,arguments);setTimeout(sync,150);return r;};}
document.addEventListener('DOMContentLoaded',()=>{[350,1500,3200].forEach(ms=>setTimeout(sync,ms));});
})();