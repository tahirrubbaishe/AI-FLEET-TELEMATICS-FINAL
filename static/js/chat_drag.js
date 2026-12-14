(function(){
const svg=`<svg viewBox="0 0 40 40" width="32" height="32" aria-hidden="true"><defs><linearGradient id="abg" x1="0" y1="0" x2="1" y2="1"><stop offset="0%" stop-color="#60a5fa"/><stop offset="100%" stop-color="#6366f1"/></linearGradient></defs><rect x="4" y="7" width="32" height="27" rx="11" fill="url(#abg)"/><line x1="20" y1="3" x2="20" y2="7" stroke="#6366f1" stroke-width="2.4" stroke-linecap="round"/><circle cx="20" cy="3" r="2.3" fill="#34d399"/><circle class="ab-eye" cx="14.5" cy="19.5" r="2.3" fill="#fff"/><circle class="ab-eye" cx="25.5" cy="19.5" r="2.3" fill="#fff"/><circle cx="10.5" cy="23" r="2" fill="#f9a8d4" opacity=".65"/><circle cx="29.5" cy="23" r="2" fill="#f9a8d4" opacity=".65"/><path d="M16 24.5q4 3.2 8 0" fill="none" stroke="#fff" stroke-width="2.1" stroke-linecap="round"/></svg>`;
function bind(){
  const icon=document.querySelector(".chat-trigger-icon"),el=icon?.parentElement;
  if(!el||el.dataset.dragOk) return;
  el.dataset.dragOk="1"; el.title="Fleet Buddy (drag to move)";
  if(!document.getElementById("ab-css")){const st=document.createElement("style");st.id="ab-css";st.textContent="@keyframes abBlink{0%,94%,100%{transform:scaleY(1)}97%{transform:scaleY(.12)}}.ab-eye{transform-box:fill-box;transform-origin:center;animation:abBlink 4.6s infinite}.ab-btn{transition:transform .14s ease!important;touch-action:none;user-select:none}.ab-btn:hover{transform:translateY(-2px) scale(1.04)}.ab-btn.dragging{transition:none!important;cursor:grabbing!important}";document.head.appendChild(st);}
  el.classList.add("ab-btn");
  el.querySelectorAll("span").forEach(sp=>{if(!sp.contains(icon))sp.style.display="none";});
  icon.innerHTML=svg;
  Object.assign(el.style,{width:"54px",height:"54px",padding:"0",borderRadius:"18px",background:"#fff",border:"1.5px solid #e0e7ff",display:"flex",alignItems:"center",justifyContent:"center",gap:"0"});
  const dot=document.createElement("i");
  Object.assign(dot.style,{position:"absolute",top:"-2px",right:"-2px",width:"11px",height:"11px",borderRadius:"50%",background:"#22c55e",border:"2px solid #fff"});
  el.appendChild(dot);
  try{const p=JSON.parse(localStorage.getItem("pos_chat_btn")||"null");if(p&&Number.isFinite(p.x)&&Number.isFinite(p.y))Object.assign(el.style,{position:"fixed",left:Math.min(innerWidth-62,Math.max(8,p.x))+"px",top:Math.min(innerHeight-62,Math.max(8,p.y))+"px",right:"auto",bottom:"auto"});}catch{}
  el.addEventListener("pointerdown",e=>{
    if(e.button!==0) return;
    const r=el.getBoundingClientRect(),sx=e.clientX,sy=e.clientY,ox=r.left,oy=r.top;
    let moved=false,nx=ox,ny=oy;
    el.setPointerCapture?.(e.pointerId);
    const move=ev=>{const dx=ev.clientX-sx,dy=ev.clientY-sy;if(!moved&&Math.hypot(dx,dy)<4)return;if(!moved){moved=true;el.classList.add("dragging");}nx=Math.max(8,Math.min(innerWidth-el.offsetWidth-8,ox+dx));ny=Math.max(8,Math.min(innerHeight-el.offsetHeight-8,oy+dy));el.style.transform=`translate3d(${nx-ox}px,${ny-oy}px,0)`;};
    const up=()=>{el.removeEventListener("pointermove",move);el.removeEventListener("pointerup",up);el.removeEventListener("pointercancel",up);el.classList.remove("dragging");el.style.transform="";if(!moved)return;Object.assign(el.style,{position:"fixed",left:Math.round(nx)+"px",top:Math.round(ny)+"px",right:"auto",bottom:"auto"});try{localStorage.setItem("pos_chat_btn",JSON.stringify({x:Math.round(nx),y:Math.round(ny)}));}catch{}const stop=ev=>{ev.stopPropagation();ev.preventDefault();};el.addEventListener("click",stop,{capture:true,once:true});setTimeout(()=>el.removeEventListener("click",stop,{capture:true}),0);};
    el.addEventListener("pointermove",move);el.addEventListener("pointerup",up);el.addEventListener("pointercancel",up);
  });
}
document.addEventListener("DOMContentLoaded",()=>setTimeout(bind,300));
})();