(function(){
const esc=v=>String(v??'').replace(/[&<>"']/g,m=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[m]));
const tok=()=>localStorage.getItem('fleet_token')||window.authToken||'';
async function paint(){
  const box=document.getElementById('chat-history-list')||document.querySelector('.history-list');
  if(!box||!tok()) return;
  try{
    const r=await fetch('/api/v1/chat/sessions',{headers:{Authorization:'Bearer '+tok()}});
    if(!r.ok) return;
    const raw=await r.json();
    const list=Array.isArray(raw)?raw:(Array.isArray(raw?.sessions)?raw.sessions:[]);
    if(!list.length){box.innerHTML='<div class="history-empty">No previous chats</div>';return;}
    box.innerHTML=list.map(s=>{
      const qid=esc(JSON.stringify(String(s.id)));
      const dt=s.updated_at?new Date(s.updated_at).toLocaleDateString():'';
      const cnt=Number(s.message_count??0);
      return `<div class="history-item ${String(window.currentChatId)===String(s.id)?'active':''}" onclick="switchChat(${qid})"><i data-lucide="message-square"></i><div class="history-info"><span class="history-title">${esc(s.title||'Untitled Chat')}</span><span class="history-meta">${dt} - ${cnt} msgs</span></div><button class="history-delete-btn" onclick="event.stopPropagation(); deleteChat(${qid})"><i data-lucide="trash-2"></i></button></div>`;
    }).join('');
    if(typeof lucide!=='undefined') lucide.createIcons({nodes:[box]});
  }catch{}
}
window.switchChat=async function(chatId){
  if(window.isGenerating){alert('Please wait for the current response to finish or stop it.');return;}
  window.currentChatId=chatId;
  const msgsEl=document.getElementById('chat-messages');
  const tip=document.getElementById('typing-indicator');
  if(!msgsEl) return;
  msgsEl.innerHTML='';
  if(tip) tip.style.display='flex';
  try{
    const r=await fetch(`/api/v1/chat/${encodeURIComponent(chatId)}/messages`,{headers:{Authorization:'Bearer '+tok()}});
    const raw=r.ok?await r.json():[];
    const list=Array.isArray(raw)?raw:(Array.isArray(raw?.messages)?raw.messages:[]);
    if(!list.length){
      msgsEl.innerHTML='<div class="history-empty">No messages in this chat yet.</div>';
    }else{
      for(const m of list){
        const isUser=m.role==='user';
        const row=document.createElement('div');
        row.className='message '+(isUser?'user-message':'bot-message');
        const body=document.createElement('div');
        body.className='message-content';
        body.innerHTML=(!isUser&&typeof marked!=='undefined')?marked.parse(String(m.content||'')):esc(m.content||'').replace(/\n/g,'<br>');
        row.appendChild(body);
        msgsEl.appendChild(row);
      }
    }
    paint();
    msgsEl.scrollTop=msgsEl.scrollHeight;
  }catch{
    msgsEl.innerHTML='<div class="history-empty">Could not load messages.</div>';
  }finally{
    if(tip) tip.style.display='none';
  }
};
document.addEventListener('DOMContentLoaded',()=>[400,1500].forEach(ms=>setTimeout(paint,ms)));
document.addEventListener('click',e=>{if(e.target.closest?.('#new-chat-btn,#new-chat-btn-main,#send-btn'))setTimeout(paint,500);});
window.__paintChatHistory=paint;
})();