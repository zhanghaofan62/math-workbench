'use strict';
const $=id=>document.getElementById(id);
const root='/dungeon-game/api/portal/';let current=null, pending=null, busy=false;
async function api(path,body){const res=await fetch(root+path,body?{method:'POST',credentials:'same-origin',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)}:{credentials:'same-origin'});const data=await res.json();if(!res.ok)throw Error(data?.detail?.message||'请先从学生入口登录');return data;}
// Keep request IDs across ambiguous retries; the authority alone advances a round.
function command(path, fields){const sig=JSON.stringify([path,fields]);if(!pending||pending.sig!==sig)pending={sig,body:{...fields,clientRequestId:crypto.randomUUID()}};return api(path,pending.body);}
function paint(data){const r=data.checkIn||{};const q=r.currentQuestion;$('opts').replaceChildren();$('q').textContent='';$('start').hidden=true;
 if(r.status==='completed'){const ok=r.outcome==='success';$('status').textContent=ok?'挑战成功':'本轮已结束';const coins=data.snapshot?.resources?.balances?.coins;if(typeof coins==='number')$('status').textContent+=' · 余额 '+coins;return;}
 if(!q){$('status').textContent='准备挑战';$('start').hidden=!current?.available;return;}
 $('status').textContent='挑战中';$('q').textContent=q.stem||q.content||'';
 (q.options||[]).forEach((o,i)=>{const key=o.key||String.fromCharCode(65+i),b=document.createElement('button');b.textContent=key+'. '+(o.text||o.content||o.value||String(o));b.onclick=()=>submit('check-in/answer',{questionId:q.questionId,...(q.questionInstanceId?{questionInstanceId:q.questionInstanceId}:{}),answer:key});$('opts').append(b);});}
async function submit(path,body){if(busy)return;busy=true;try{const data=await command(path,body);pending=null;paint(data);$('feedback').textContent=data.answer?(data.answer.correct?'答对了。':'答错了。正确选项：'+(data.answer.correctAnswer||'请查看解析')):'';}catch(e){$('feedback').textContent=e.message;}finally{busy=false;}}
$('start').onclick=()=>submit('check-in/start',{assignmentId:current.assignmentId,dailyMode:'normal',weaponLoadout:{mainWeaponId:null,secondaryWeaponIds:[],carriedWeaponIds:[]}});
(async()=>{try{current=await api('current');if(!current.available){$('status').textContent='隔离题库暂无可玩的题包';return;}paint(await api('check-in'));}catch(e){$('status').textContent=e.message;}})();
