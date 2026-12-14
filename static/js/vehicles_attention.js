(function(){
const hdr=()=>({Authorization:'Bearer '+(localStorage.getItem('fleet_token')||authToken||'')});
const esc=s=>String(s??'').replace(/[&<>"']/g,m=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[m]));
const get=u=>fetch(u,{headers:hdr()}).then(r=>r.ok?r.json():null).catch(()=>null);
function hl(root,q){
  const t=String(q||'').toLowerCase(); if(!root||!t) return;
  const el=[...root.querySelectorAll('tr,.ws-job-card,.job-card,[data-vehicle]')].find(n=>(n.textContent||'').toLowerCase().includes(t));
  if(!el) return;
  el.scrollIntoView({behavior:'smooth',block:'center'});
  el.style.outline='2px solid #2563eb'; el.style.background='rgba(37,99,235,0.08)';
  setTimeout(()=>{el.style.outline='';},3500);
}
window.openAttentionVehicle=function(view,veh,tab){
  window.__attentionTargetVehicle={view,veh,tab};
  if(typeof switchView==='function') switchView(view);
  if(view==='inspections'){
    [250,750,1400].forEach(ms=>setTimeout(()=>{
      const st=document.getElementById('inspections-status-filter'); if(st) st.value='fail';
      const inp=document.getElementById('inspections-search-input'); if(inp) inp.value=veh;
      if(typeof searchInspections==='function') searchInspections(veh);
      if(typeof filterInspections==='function') filterInspections();
      hl(document.getElementById('view-inspections'),veh);
    },ms));
  }else if(view==='maintenance'){
    setTimeout(()=>{if(tab&&typeof switchMaintTab==='function') switchMaintTab(tab);},180);
    [350,900,1500].forEach(ms=>setTimeout(()=>{
      const inp=document.getElementById('maint-search-input'); if(inp) inp.value=veh;
      if(typeof filterMaintTableRows==='function') filterMaintTableRows();
      hl(document.getElementById('view-maintenance'),veh);
    },ms));
  }else if(view==='workshop'){
    setTimeout(()=>{if(typeof switchWorkshopTab==='function') switchWorkshopTab('jobs');},180);
    [450,1000,1600].forEach(ms=>setTimeout(()=>hl(document.getElementById('workshop-tab-content'),veh),ms));
  }
};
async function renderAttention(){
  const feed=document.getElementById('dashboard-activity-feed'),cnt=document.getElementById('timeline-event-count');
  if(!feed) return;
  const [ins,flt,ovd,jobs]=await Promise.all([get('/api/maintenance/inspections'),get('/api/maintenance/planner/fault-alerts?status=open'),get('/api/maintenance/planner/scheduler/overdue'),get('/api/maintenance/workshop/jobs')]);
  const map=new Map(), add=(veh,pri,sev,clr,view,tab,reason)=>{const k=String(veh||'').trim(); if(!k) return; const cur=map.get(k)||{veh:k,pri:99,sev,clr,view,tab,reasons:[]}; if(!cur.reasons.includes(reason)) cur.reasons.push(reason); if(pri<cur.pri){cur.pri=pri;cur.sev=sev;cur.clr=clr;cur.view=view;cur.tab=tab;} map.set(k,cur);};
  ((ins&&ins.inspections)||[]).filter(x=>/fail|defect/i.test(String(x.status||x.overall_status||''))).forEach(x=>add(x.vehicle_name||x.vehicle||x.registration,1,'Critical','#dc2626','inspections','','Failed DVIR inspection'));
  (Array.isArray(flt)?flt:(flt&&flt.items)||[]).forEach(x=>add(x.vehicle_name||x.registration||x.device_name||('Device '+x.device_id),2,'High','#ea580c','maintenance','',x.title||x.fault_code||'Open fault alert'));
  (Array.isArray(ovd)?ovd:(ovd&&ovd.items)||[]).forEach(x=>add(x.vehicle_name||x.registration||x.name,3,'Overdue','#d97706','maintenance','overdue',x.task_name||x.type_name||'Overdue maintenance'));
  ((jobs&&(jobs.jobs||jobs.items))||[]).filter(j=>!/complete|cancel|reject/i.test(String(j.status||''))).forEach(j=>add(j.vehicle_name||j.registration||('Device '+j.vehicle_id),4,'In Shop','#2563eb','workshop','jobs','Workshop: '+(j.type||j.status||'Open job')));
  const list=[...map.values()].sort((a,b)=>a.pri-b.pri||b.reasons.length-a.reasons.length);
  if(cnt) cnt.innerText=list.length+(list.length===1?' Vehicle':' Vehicles');
  if(!list.length){feed.innerHTML='<div class="timeline-item-refined timeline-empty"><div class="timeline-icon-v2" style="background:rgba(16,185,129,0.12);color:#10b981;"><i data-lucide="check-circle"></i></div><div class="timeline-info-v2"><h5>All vehicles look good</h5><p>No failed inspections, open faults, overdue service, or active shop jobs.</p></div></div>'; if(window.lucide) lucide.createIcons({el:feed}); return;}
  feed.innerHTML=list.slice(0,6).map(v=>`<div class="timeline-item-refined" style="border-left:3px solid ${v.clr};cursor:pointer;" onclick="openAttentionVehicle('${v.view}','${esc(v.veh).replace(/'/g,"&#39;")}','${v.tab}')"><div class="timeline-icon-v2" style="background:${v.clr}18;color:${v.clr};"><i data-lucide="alert-triangle"></i></div><div class="timeline-info-v2"><div class="timeline-title-row"><h5>${esc(v.veh)}</h5><span class="timeline-time-v2" style="color:${v.clr};font-weight:700;">${v.sev}</span></div><p>${esc(v.reasons[0])}${v.reasons.length>1?` <strong>(+${v.reasons.length-1} more)</strong>`:''}</p></div></div>`).join('');
  if(window.lucide) lucide.createIcons({el:feed});
}
window.updateDashboardTimelineFeed=renderAttention;
document.addEventListener('DOMContentLoaded',()=>setTimeout(renderAttention,900));
})();