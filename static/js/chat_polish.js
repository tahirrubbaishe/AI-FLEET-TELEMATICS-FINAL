(function(){
const tok=()=>localStorage.getItem('fleet_token')||window.authToken||'';
const note=t=>typeof window.toast==='function'?window.toast(t,'info'):alert(t);
let menu=null,openRow=null;
function closeMenu(){if(menu){menu.remove();menu=null;}if(openRow){openRow.classList.remove('menu-open');openRow=null;}}
document.addEventListener('click',e=>{if(menu&&!menu.contains(e.target)&&!e.target.closest?.('.history-more-btn'))closeMenu();});

function chatIdFromBtn(btn){
  const oc=btn.getAttribute('onclick')||'';
  const m=oc.match(/deleteChat\(([^)]+)\)/);
  if(!m) return null;
  try{return JSON.parse(m[1].replace(/&quot;/g,'"').replace(/&#39;/g,"'"));}catch{return m[1].replace(/^['"]|['"]$/g,'');}
}

function openMenu(btn,cid,row){
  closeMenu();
  openRow=row; row.classList.add('menu-open');
  const r=btn.getBoundingClientRect();
  menu=document.createElement('div'); menu.className='chat-ctx-menu';
  menu.style.left=Math.min(r.left,window.innerWidth-150)+'px';
  menu.style.top=Math.min(r.bottom+4,window.innerHeight-130)+'px';

  const bRen=document.createElement('button'); bRen.textContent='Rename';
  bRen.onclick=async()=>{
    closeMenu();
    const cur=row.querySelector('.history-title')?.textContent?.trim()||'';
    const next=(prompt('Rename chat:',cur)||'').trim();
    if(!next||next===cur) return;
    await fetch(`/api/v1/chat/${encodeURIComponent(cid)}`,{method:'PATCH',headers:{'Content-Type':'application/json',Authorization:'Bearer '+tok()},body:JSON.stringify({title:next})});
    if(typeof window.__paintChatHistory==='function') window.__paintChatHistory();
  };

  const bShr=document.createElement('button'); bShr.textContent='Share';
  bShr.onclick=async()=>{
    closeMenu();
    const res=await fetch(`/api/v1/chat/${encodeURIComponent(cid)}/messages`,{headers:{Authorization:'Bearer '+tok()}});
    const raw=res.ok?await res.json():[];
    const list=Array.isArray(raw)?raw:(Array.isArray(raw?.messages)?raw.messages:[]);
    const txt=list.map(m=>`${m.role==='user'?'You':'Assistant'}: ${m.content}`).join('\n\n');
    try{await navigator.clipboard.writeText(txt);note('Chat copied to clipboard');}catch{prompt('Copy chat:',txt);}
  };

  const bDel=document.createElement('button'); bDel.textContent='Delete'; bDel.className='danger';
  bDel.onclick=()=>{closeMenu();if(typeof window.deleteChat==='function')window.deleteChat(cid);};

  menu.append(bRen,bShr,bDel);
  document.body.appendChild(menu);
}

function tidy(){
  document.querySelectorAll('p,div,span').forEach(el=>{
    if(el.children.length===0&&/DeepSeek/i.test(el.textContent||''))
      el.textContent='Live fleet data - Tables & charts';
  });
  document.querySelectorAll('[data-chip-offenders]').forEach(el=>el.remove());
  document.querySelectorAll('.history-delete-btn').forEach(btn=>{
    if(btn.dataset.dotsReady) return;
    const cid=chatIdFromBtn(btn);
    if(!cid) return;
    btn.dataset.dotsReady='1';
    btn.classList.add('history-more-btn');
    btn.title='Options';
    btn.textContent='...';
    btn.onclick=e=>{e.stopPropagation();openMenu(btn,cid,btn.closest('.history-item'));};
  });
}
const mo=new MutationObserver(()=>tidy());
document.addEventListener('DOMContentLoaded',()=>{tidy();mo.observe(document.body,{childList:true,subtree:true});});
})();