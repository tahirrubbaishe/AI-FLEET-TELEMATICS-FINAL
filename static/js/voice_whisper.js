(function(){
let mr=null,chunks=[],stream=null;
const msg=t=>typeof window.toast==='function'?window.toast(t,'info'):alert(t);
const btn=()=>document.getElementById('voice-input-btn');
const inp=()=>document.getElementById('user-input');
function state(s){
  const b=btn(); if(!b) return;
  b.classList.remove('voice-idle','voice-listening','voice-processing');
  b.classList.add('voice-'+s);
  b.innerHTML=`<i data-lucide="${s==='listening'?'mic-off':'mic'}"></i>`;
  b.title=s==='listening'?'Recording... click to stop':(s==='processing'?'Transcribing...':'Voice Input');
  try{if(typeof lucide!=='undefined')lucide.createIcons({nodes:[b]});}catch{}
}
window.toggleVoiceInput=async function(){
  if(mr&&mr.state==='recording'){mr.stop();return;}
  if(!window.isSecureContext||!navigator.mediaDevices?.getUserMedia){
    msg('Voice needs HTTPS or localhost:3001 (Chrome blocks mic on plain HTTP IP).');
    return;
  }
  try{
    stream=await navigator.mediaDevices.getUserMedia({audio:true});
    chunks=[];
    mr=new MediaRecorder(stream);
    mr.ondataavailable=e=>{if(e.data&&e.data.size)chunks.push(e.data);};
    mr.onstop=async()=>{
      stream?.getTracks().forEach(t=>t.stop());
      state('processing');
      try{
        const fd=new FormData();
        fd.append('file',new Blob(chunks,{type:mr.mimeType||'audio/webm'}),'voice.webm');
        const tok=localStorage.getItem('fleet_token')||window.authToken||'';
        const r=await fetch('/api/v1/chat/transcribe',{method:'POST',headers:{Authorization:'Bearer '+tok},body:fd});
        const d=await r.json();
        if(!r.ok) throw new Error(d.detail||'Transcribe failed');
        const el=inp();
        if(el&&d.text){el.value=(el.value?el.value+' ':'')+d.text;el.focus();}
      }catch(e){msg(e.message||'Voice transcription failed');}
      finally{state('idle');}
    };
    mr.start();
    state('listening');
  }catch{state('idle');msg('Microphone blocked. Allow mic permission in Chrome.');}
};
})();