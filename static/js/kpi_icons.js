(function(){
const ICONS=[
  ["#eff6ff","#2563eb",'<svg viewBox="0 0 24 24" width="26" height="26" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M14 18V6a2 2 0 0 0-2-2H4a2 2 0 0 0-2 2v11a1 1 0 0 0 1 1h2"/><path d="M15 18h2"/><path d="M19 18h2a1 1 0 0 0 1-1v-3.65a1 1 0 0 0-.22-.624l-3.48-4.35A1 1 0 0 0 17.52 8H14"/><circle cx="17" cy="18" r="2"/><circle cx="7" cy="18" r="2"/></svg>'],
  ["#ecfdf5","#059669",'<svg viewBox="0 0 24 24" width="26" height="26" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><circle cx="6" cy="19" r="3"/><path d="M9 19h8.5a3.5 3.5 0 0 0 0-7h-11a3.5 3.5 0 0 1 0-7H15"/><circle cx="18" cy="5" r="3"/></svg>'],
  ["#fef2f2","#dc2626",'<svg viewBox="0 0 24 24" width="26" height="26" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M20 13c0 5-3.5 7.5-7.66 8.95a1 1 0 0 1-.67-.01C7.5 20.5 4 18 4 13V6a1 1 0 0 1 1-1c2 0 4.5-1.2 6.24-2.72a1.17 1.17 0 0 1 1.52 0C14.51 3.81 17 5 19 5a1 1 0 0 1 1 1z"/><path d="M12 8v4"/><path d="M12 16h.01"/></svg>']
];
function mount(){
  const first=document.getElementById("kpi-card-vehicles");
  const cards=first? [...first.parentElement.children].slice(0,3) : [...document.querySelectorAll(".dash-v2-kpi-card")].slice(0,3);
  cards.forEach((card,i)=>{
    const slot=card.querySelector(".kpi-visual-box"); if(!slot) return;
    const [bg,fg,svg]=ICONS[i]; slot.innerHTML=svg;
    slot.style.cssText=`width:52px!important;height:52px!important;min-width:52px!important;border-radius:16px;background:${bg};color:${fg};display:flex;align-items:center;justify-content:center;flex-shrink:0;margin:auto 0;`;
  });
}
if(document.readyState!=="loading") mount();
document.addEventListener("DOMContentLoaded",mount);
setTimeout(mount,400);
})();