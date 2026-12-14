(function(){
const hdr=()=>({Authorization:'Bearer '+(localStorage.getItem('fleet_token')||window.authToken||'')});
const esc=v=>String(v??'').replace(/[&<>"']/g,m=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[m]));
async function syncOrgFuel(){
  const tc=document.getElementById('fuel-total-cost'); if(!tc) return;
  try{
    const r=await fetch('/api/fuel-intel',{headers:hdr()});
    if(!r.ok) return;
    const d=await r.json();
    const cpk=d.cost_per_km||[], idlers=d.idlers||[], thefts=d.thefts||[];
    const totCost=Math.round(cpk.reduce((a,x)=>a+Number(x.total_cost||0),0));
    const idleL=idlers.reduce((a,x)=>a+Number(x.wasted_liters||0),0);
    const idleCost=Math.round(idlers.reduce((a,x)=>a+Number(x.idle_cost||0),0));
    const idleMins=Math.round(idlers.reduce((a,x)=>a+Number(x.idle_mins||0),0));
    tc.textContent='Rs. '+totCost.toLocaleString();
    const ic=document.getElementById('fuel-idle-cost'); if(ic) ic.textContent='Rs. '+idleCost.toLocaleString();
    const it=document.getElementById('fuel-idle-time'); if(it) it.textContent=`${idleMins.toLocaleString()} min (${idleL.toFixed(1)} L)`;
    const thc=document.getElementById('fuel-theft-count'); if(thc) thc.textContent=`${thefts.length} Alerts`;
    const thl=document.getElementById('fuel-theft-list');
    if(thl&&thefts.length){thl.innerHTML=thefts.slice(0,5).map(a=>`<div style="padding:8px 10px;border-left:3px solid #dc2626;margin-bottom:6px;font-size:0.8rem;"><strong>${esc(a.vehicle_name)}</strong> — drop ${esc(a.drop_val)} (${esc(a.zone)})</div>`).join('');}
  }catch{}
}
document.addEventListener('DOMContentLoaded',()=>[400,1600].forEach(ms=>setTimeout(syncOrgFuel,ms)));
document.addEventListener('click',e=>{if(e.target.closest?.('[data-view="fuel"]'))setTimeout(syncOrgFuel,250);});
})();