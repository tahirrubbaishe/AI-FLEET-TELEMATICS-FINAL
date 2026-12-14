(function(){
const PAL=['#2563eb','#10b981','#f59e0b','#ef4444','#8b5cf6','#06b6d4','#64748b'];
function upgrade(root){
  if(typeof window.Chart!=='function') return;
  root.querySelectorAll('pre code.language-chart').forEach(code=>{
    const pre=code.closest('pre');
    if(!pre||pre.dataset.chartDone) return;
    let spec; try{spec=JSON.parse(code.textContent.trim());}catch{return;}
    if(!Array.isArray(spec.labels)||!Array.isArray(spec.values)||!spec.labels.length) return;
    pre.dataset.chartDone='1';
    const wrap=document.createElement('div');
    wrap.style.cssText='margin:10px 0;padding:12px;border-radius:12px;background:rgba(15,23,42,.04);border:1px solid rgba(148,163,184,.3);height:240px;position:relative;';
    const cv=document.createElement('canvas');
    wrap.appendChild(cv);
    pre.replaceWith(wrap);
    const kind=['bar','line','doughnut'].includes(spec.type)?spec.type:'bar';
    new window.Chart(cv,{
      type:kind,
      data:{labels:spec.labels,datasets:[{label:spec.label||'Value',data:spec.values.map(Number),backgroundColor:kind==='line'?'rgba(37,99,235,.18)':spec.labels.map((_,i)=>PAL[i%PAL.length]),borderColor:'#2563eb',borderWidth:2,tension:.3,fill:kind==='line'}]},
      options:{responsive:true,maintainAspectRatio:false,plugins:{title:{display:!!spec.title,text:spec.title||''},legend:{display:kind==='doughnut'}}}
    });
  });
}
const mo=new MutationObserver(ms=>{for(const m of ms)m.addedNodes.forEach(n=>{if(n.nodeType===1)upgrade(n);});});
document.addEventListener('DOMContentLoaded',()=>{upgrade(document);mo.observe(document.body,{childList:true,subtree:true});});
})();