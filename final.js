const $=id=>document.getElementById(id);
const esc=v=>String(v??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const tabs=['Live comparison','Ticket queue','Fix library','Benchmark'];
let token='',state=null,tab=tabs[0],active='T-101',busy=false,epoch=0;
let dialogRequest=0,historyOnly=false,manualHandoff=false;
const modifying=new Set(['solve','approve','reject','revoke','advance','pair','retry-turn','resume','take-manual']);
const fmt=n=>Number(n).toLocaleString('en-US',{maximumFractionDigits:1});
const button=(text,cmd,arg='',alt=false)=>historyOnly&&modifying.has(cmd)?'':`<button class="btn ${alt?'alt':''}" data-cmd="${cmd}" data-arg="${esc(arg)}" ${busy?'disabled':''}>${esc(text)}</button>`;
async function api(path,data,auth=token){
    const res=await fetch(path,{method:data?'POST':'GET',headers:{Authorization:'Bearer '+auth,...(data?{'Content-Type':'application/json'}:{})},body:data?JSON.stringify(data):undefined});
    const body=await res.json();if(!res.ok)throw Error(body.error||res.statusText);return body;
}
async function refresh(force=false){
    if(!token)return;
    const e=epoch,s=await api('/state');if(e!==epoch||(state&&s.serial<state.serial))return;
    const changed=!state||state.serial!==s.serial||JSON.stringify(state.pending_turns)!==JSON.stringify(s.pending_turns);state=s;if(changed||force)draw();
}
async function join(){
    const e=++epoch;token='';state=null;busy=false;$('nav').innerHTML='';$('view').textContent='Opening workspace…';$('error').textContent='';$('proof').close();
    try{const s=await api('/session',{tenant:$('tenant').value,agent:$('agent').value,key:$('accesskey').value},'');
        if(e!==epoch)return;token=s.token;await refresh(true);}
    catch(error){if(e===epoch){$('error').textContent=error.message;$('view').textContent='Open a workspace session to view its tickets.'}}
}
async function mutate(path,data){
    if(busy)return;busy=true;const e=epoch;$('error').textContent='';draw();
    try{await api(path,data);if(e===epoch)await refresh(true)}
    catch(error){if(e===epoch){$('error').textContent=error.message;try{await refresh(true)}catch{}}}
    finally{if(e===epoch){busy=false;draw()}}
}
async function audit(id,back=''){
    const request=++dialogRequest,e=epoch,d=$('proof');if(!d.open)d.showModal();$('auditbody').textContent='Reading committed receipts…';
    try{const result=await api('/audit?event='+encodeURIComponent(id));const parts=[];
        for(const [name,r] of Object.entries(result)){if(!r)continue;
            const bytes=await crypto.subtle.digest('SHA-256',new TextEncoder().encode(r.canonical_json));
            const local=Array.from(new Uint8Array(bytes),n=>n.toString(16).padStart(2,'0')).join('');
            const valid=local===r.sha256&&r.verified,p=JSON.parse(r.canonical_json);
            const assignment=p.kind==='manual_handoff'?`<p>Manual follow-up owner · ${esc(p.owner)}</p>
                <dl><dt>Interrupted operation</dt><dd>${esc(p.operation)}</dd><dt>Original agent / checkpoint</dt>
                <dd>${esc(p.checkpoint.agent)} · ${esc(p.checkpoint.stage)}</dd><dt>Inference result, usage and charge</dt>
                <dd>Unknown · no decision receipt for this operation</dd></dl>`:'';
            parts.push(`<section class="decision wrap"><span class="badge">${valid?'SHA-256 verified':'Verification failed'}</span><h3>${name==='approval'?'Origin approval':esc(p.kind)} · ${esc(p.id||p.origin||'')}</h3><dl><dt>YugabyteDB write time (UTC)</dt><dd>${esc(r.written_at)}</dd><dt>Stored by</dt><dd>${esc(r.engine)} · ${esc(r.field)}</dd><dt>Reviewer</dt><dd>${esc(p.reviewer||'Pending / no approval used')}</dd><dt>Source / revision</dt><dd>${esc(p.source||'No procedure selected')} · v${esc(p.version)}</dd><dt>Tenant / Meko datapack</dt><dd>${esc(p.tenant)} · ${esc(p.datapack)}</dd><dt>Verification hash</dt><dd class="detail">${esc(r.sha256)}</dd></dl>${assignment}${handoffEvidence(p.handoff)}<details><summary>Canonical UTF-8 evidence</summary><pre>${esc(r.canonical_json)}</pre></details></section>`);
        }if(e===epoch&&request===dialogRequest)$('auditbody').innerHTML=(back?button('Back to version history','history',back,true):'')+parts.join('');
    }catch(err){if(e===epoch&&request===dialogRequest)$('auditbody').textContent=err.message}
}
function live(){
    const rows=state.desk.tickets,pair=state.desk.pairs.at(-1),hits=rows.filter(r=>r.route==='reuse').length;
    const top=`<div class="pairhead"><div><span class="eyebrow">${esc(state.desk.tenant)} · Live measurement</span><h2>Memory hit vs. cold start</h2></div>${button(busy?'Measuring…':'Measure a matched pair','pair')}</div><p>One fresh datapack, the same ticket twice. Mara resolves the cold case. After scripted approval, Jules tries the same request.</p>`;
    const card=(title,r,hit)=>`<section class="box ${hit?'hit':''}"><span class="eyebrow">${title}</span><div class="value">${r?fmt(r.ms):'—'} <span class="unit">ms</span></div><div class="bar"><i style="width:${r?Math.max(1,r.ms/Math.max(pair.cold.ms,pair.hit.ms)*100):0}%"></i></div><p>${r?fmt(r.usage.total_tokens)+' model tokens · '+r.steps.length+' steps':'Awaiting measurement'}</p>${r?button('Audit this decision','audit',r.event,true):''}</section>`;
    return top+'<div class="twocol">'+card('Cold start',pair?.cold,false)+card('Approved memory hit',pair?.hit,true)+'</div>'+
        `<p class="subtitle">${pair?'Measured '+esc(pair.at)+' · ':''}Resolution latency includes queueing and lookup through the decision. Final YSQL receipt commit and human waiting time are excluded.</p><div class="box"><h3>Workspace traffic</h3><p>${hits} memory hits / ${rows.length} decisions · ${rows.length?fmt(100*hits/rows.length)+'%':'No samples'} · ${state.desk.pairs.length} saved comparison pairs</p><span class="subtitle">Live queue decisions and isolated comparison runs are counted separately. This view refreshes automatically.</span></div>`;
}
function reviewCard(f){
    const expired=f.expires_at&&Date.parse(f.expires_at)<=Date.now()&&f.status==='approved';
    return `<div class="review"><strong>${esc(expired?'Expired':f.status)} fix</strong><div class="detail">Source ticket · ${esc(f.origin)} / ${esc(f.author)}<br>Approval · ${esc(f.reviewer||'Pending')} · v${esc(f.version)}<br>Expires · ${esc(f.expires_at||'Set on approval')}</div><div class="actions">${f.status==='pending'?button('Approve & share','approve',f.fix)+button('Reject','reject',f.fix,true):''}${f.approval_event?button('Audit review','audit',f.approval_event,true):''}${f.status==='approved'?button('Withdraw','revoke',f.fix,true)+button('Advance revision','advance',f.fix,true):''}${f.invalidation_event?button('Audit policy change','audit',f.invalidation_event,true):''}</div></div>`;
}
function handoffEvidence(h){
    if(!h)return '';
    const reason=h.reason==='prior_attempt'?'Customer reports an unsuccessful attempt':'Multiple procedures match the device and alert';
    const sources=h.sources.map(c=>'<li>'+esc(c.source)+' — '+esc(c.procedure)+'</li>').join('');
    return '<section class="review"><h3>Basis for referral</h3><p>Policy assessment · '+esc(reason)+'</p><strong>Customer report</strong><p>'+esc(h.report)+'</p><strong>Runbook entries for review</strong><ul>'+sources+'</ul></section>';
}
function recoveryPanel(ticket,s){
    const entry=s.recoveries?.[ticket.id];
    if(!entry)return '';
    const fix=s.fixes[s.active[JSON.stringify([ticket.device,ticket.alert])]];
    const source=fix?.approval_event?button('Inspect prior YSQL approval','audit',fix.approval_event,true):'';
    if(manualHandoff&&entry.status!=='waiting'){
        const assigned=entry.status==='manual_handoff';
        const claim=state.agent==='Assigned agent'?'Select your name in Agent to take manual follow-up.':
            button('Take manual follow-up','take-manual',ticket.id);
        const action=assigned?button('Audit manual handoff','audit',entry.handoff_event,true):historyOnly?'':claim;
        return `<section class="review wrap" data-recovery="${esc(entry.status)}">
            <h3>${assigned?'Manual follow-up · '+esc(entry.owner):'Supervisor review required'}</h3>
            <p>${assigned?'The named owner will handle this ticket manually.':'Take ownership to handle this ticket manually. An active resolution must finish before ownership can change.'}</p>
            <dl><dt>YSQL checkpoint</dt><dd>${esc(entry.stage)} · ${esc(entry.agent)} · v${esc(entry.version)}</dd>
            <dt>Operation</dt><dd>${esc(entry.operation)}</dd><dt>Decision for this operation</dt><dd>No committed receipt</dd>
            <dt>Inference result, token usage and charge</dt><dd>Unknown</dd></dl>
            <p>Automatic replay is blocked.</p>${action} ${source}</section>`;
    }
    const waiting=entry.status==='waiting';
    const label={conversation_create:'Open Meko conversation',memory_get_all:'Check promoted memory',context_search:'Search Meko context'};
    const message=waiting?'No decision was saved and no model inference ran for this attempt.':
        'No decision receipt is available. Inference may be running or may have already finished. Refresh the ticket. If it remains here, ask a supervisor to reconcile usage.';
    const conversation=waiting?(entry.conversation?'Confirmed Meko conversation · '+esc(entry.conversation):
        'Meko conversation creation is unconfirmed. Resuming uses the same session ID.'):'Automatic replay is paused.';
    return `<section class="review" data-recovery="${esc(entry.status)}"><h3>${waiting?'Waiting for Meko':'Supervisor review required'}</h3>
        <p>${message}</p><p class="detail">${esc(label[entry.stage]||entry.stage)} · Original agent ${esc(entry.agent)}<br>${conversation}</p>
        ${source?'<p>Historical approval for this device and alert. Eligibility is checked again on resume.</p>'+source:''}
        ${waiting?button('Resume when Meko is available','resume',ticket.id):''}</section>`;
}
function queue(){
    const s=state.desk,t=state.queue.find(r=>r.id===active),rows=s.tickets,r=rows.findLast(x=>x.id===active),f=r&&s.fixes[r.candidate||r.reuse];
    const q=state.queue.map(x=>`<button class="qitem ${active===x.id?'selected':''}" data-cmd="select" data-arg="${x.id}"><span>${x.id} · ${x.alert}</span>${x.device} ${s.recoveries?.[x.id]?.status==='manual_handoff'?'· Manual follow-up':s.recoveries?.[x.id]?'· Needs attention':rows.some(r=>r.id===x.id)?'✓':''}</button>`).join('');
    return `<div class="grid"><section class="box queue"><div class="qhead"><strong>Incoming tickets</strong> <span class="badge">${state.queue.length}</span></div><div class="qlist">${q}</div></section><section class="box"><span class="eyebrow">${t.id} / ${esc(state.agent==='Assigned agent'?t.agent:state.agent)}</span><h2>${esc(t.device)}</h2><span class="badge">${t.alert}</span><blockquote>“${esc(t.message)}”</blockquote>${s.recoveries?.[t.id]?recoveryPanel(t,s):button(r?'Resolve again':'Resolve ticket','solve',t.id)}${s.recoveries?.[t.id]&&r?'<h3>Last committed decision</h3>':''}${r?`<div class="decision"><span class="badge">${esc(r.route==='reuse'?'Approved fix reused':r.route)}</span><p class="primary">${esc(r.answer)}</p><p>${esc(r.source)}</p>${handoffEvidence(r.handoff)}${button('Audit decision','audit',r.event,true)}</div>`:''}${f?reviewCard(f):''}</section><aside class="box"><h3>Decision trace</h3>${r?`<div class="detail">${r.usage.total_tokens} tokens · ${fmt(r.ms)} ms</div><ol class="trace">${r.steps.map(s=>'<li>'+esc(s.replaceAll('_',' '))+'</li>').join('')}</ol><div class="detail">Meko conversation · ${esc(r.conversation)}</div>`:'Resolve a ticket to inspect its steps.'}</aside></div>`;
}
function reviewStatus(f){
    if(f.status==='superseded'||f.status==='revoked')return f.status;
    if(f.status==='approved'&&Date.parse(f.expires_at)<=Date.now())return 'expired';
    return f.status;
}
function needsReview(f){return ['superseded','revoked','expired'].includes(reviewStatus(f))}
function library(){
    const fixes=Object.values(state.desk.fixes).reverse().sort((a,b)=>Number(needsReview(b))-Number(needsReview(a)));
    const cards=fixes.map(f=>{
        const count=state.desk.tickets.filter(r=>r.route==='reuse'&&r.reuse===f.fix).length;
        const link=f.memory&&f.approval_event?button(`Open version history (${count})`,'history',f.fix,true):'';
        return `<article class="box fix"><span class="eyebrow">v${esc(f.version)} · ${esc(reviewStatus(f))}</span><h2>${esc(f.device)}</h2><p>${esc(f.answer)}</p><p>${esc(f.source)} · ${esc(f.alert)}</p>${link}${reviewCard(f)}</article>`;
    });
    return '<h2>Decision history by approval</h2>'+ (cards.join('')||'<div class="box">Resolve a ticket to create the first review candidate.</div>');
}
async function verifiedPayload(receipt){
    if(!receipt?.verified)throw Error('Unverified receipt');
    const bytes=await crypto.subtle.digest('SHA-256',new TextEncoder().encode(receipt.canonical_json));
    const hex=Array.from(new Uint8Array(bytes),b=>b.toString(16).padStart(2,'0')).join('');
    const p=JSON.parse(receipt.canonical_json);
    if(hex!==receipt.sha256||p.written_at!==receipt.written_at)throw Error('Receipt integrity check failed');
    return p;
}
// Preserve YSQL microseconds at approval, expiry and policy boundaries.
function utcMicros(value){
    const match=/^(\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d)(?:\.(\d{1,6}))?(?:Z|\+00:00)$/.exec(value);
    if(!match)throw Error('Unsupported receipt timestamp');
    return BigInt(Date.parse(match[1]+'Z'))*1000n+BigInt((match[2]||'').padEnd(6,'0'));
}
async function versionHistory(key){
    const request=++dialogRequest,e=epoch,d=$('proof');
    const active=()=>e===epoch&&request===dialogRequest&&d.open;
    if(!d.open)d.showModal();
    $('auditbody').textContent='Checking historical decision receipts…';
    try{
        const snapshot=await api('/state');
        if(!active())return;
        const s=snapshot.desk,f=s.fixes[key];
        if(!f||f.tenant!==s.tenant)throw Error('This approval is unavailable in the selected workspace.');
        if(reviewStatus(f)==='approved'&&s.active[JSON.stringify([f.device,f.alert])]!==key)
            throw Error('The selected approval is not the current policy for this scope.');
        const read=async event=>verifiedPayload((await api('/audit?event='+encodeURIComponent(event))).decision);
        const a=await read(f.approval_event);
        if(a.kind!=='approved'||a.event!==f.approval_event||a.fix!==key||a.memory!==f.memory||
            a.tenant!==s.tenant||a.datapack!==s.pack||a.room!=='desk'||a.version!==f.version||
            ['source','source_hash','answer','device','alert','reviewer','expires_at'].some(k=>a[k]!==f[k]))
            throw Error('The approval identity could not be verified.');
        let change=null;
        if(f.invalidation_event||['revoked','superseded'].includes(f.status)){
            change=await read(f.invalidation_event);
            if(change.event!==f.invalidation_event||change.kind!==f.status||change.fix!==key||
                change.approval_event!==a.event||['version','tenant','room','memory','datapack'].some(k=>change[k]!==a[k]))
                throw Error('The policy change could not be verified.');
        }
        const linked=s.tickets.filter(r=>r.route==='reuse'&&r.reuse===key);
        const rows=[];
        for(const r of linked){
            if(!active())return;
            const p=await read(r.event);
            if(p.kind!=='decision'||p.event!==r.event||p.reuse!==key||p.route!=='reuse'||p.approval_event!==a.event||
                ['room','version','tenant','datapack','memory','source','answer','device','alert','reviewer','origin','expires_at'].some(k=>p[k]!==a[k])||
                utcMicros(p.written_at)<utcMicros(a.written_at)||utcMicros(p.written_at)>=utcMicros(a.expires_at)||
                (change&&utcMicros(p.written_at)>utcMicros(change.written_at)))
                throw Error('A decision did not pass its approval and time checks.');
            rows.push(p);
        }
        if(!active())return;
        const status=reviewStatus(f),heading=needsReview(f)?'For supervisor review':'Current approval history';
        const meta=change?`${change.kind} · ${change.written_at} · ${change.reviewer}`:
            status==='expired'?'Expired · '+a.expires_at:'Approved · '+a.written_at+' · '+a.reviewer;
        const items=rows.map(p=>`<li class="decision"><strong>${esc(p.id)} · ${esc(p.agent)}</strong><p class="detail">${esc(p.written_at)}<br>Event ${esc(p.event)}</p>${button('Open decision receipt','decision-proof',p.event,true)}</li>`).join('');
        $('auditbody').innerHTML=`<section class="wrap" data-history="${esc(key)}"><span class="eyebrow">${esc(s.tenant)} · workspace snapshot ${esc(snapshot.serial)}</span><h3>${esc(f.device)} · v${esc(a.version)} · ${esc(status)}</h3><p>${esc(a.source)} · ${esc(meta)}</p><p class="detail">Approval ${esc(a.event)}</p>${button('Open approval receipt','decision-proof',a.event,true)} ${change?button('Open policy receipt','decision-proof',change.event,true):''}<h3 class="decision">${heading} (${rows.length})</h3><p>These decisions had a valid approval when written. Other approvals, revisions and non-reuse decisions are excluded. Only this tenant’s workspace is shown.</p><ol>${items}</ol>${rows.length?'':'<p>No decisions reused this approval.</p>'}${button('Refresh version history','history',key,true)}</section>`;
    }catch(err){if(active())$('auditbody').textContent='History unavailable. '+err.message}
}
function benchmark(){return '<section class="box"><span class="eyebrow">Archived study · 10 rounds per arm</span><h2>Retrieval policy comparison</h2><p>32 synthetic tickets per round. The historical study predates the live YSQL audit ledger.</p><img style="width:100%;height:auto" alt="Latency, accuracy, tokens and steps for three archived workflows" src="/comparison.svg"></section>'}
function pendingDelivery(){
    if(!state.pending_turns?.length)return '';
    const queued=new Set(state.pending_turns);
    const items=state.desk.tickets.filter(r=>queued.has(r.event)).map(r=>
        `<li><strong>${esc(r.id)} · ${esc(r.agent)}</strong> <span class="detail">${esc(r.event)}</span>
        ${button('Open decision receipt','audit',r.event,true)} ${button('Retry Meko delivery','retry-turn',r.event)}</li>`);
    return `<section class="box"><h3>Pending Meko delivery (${items.length})</h3>
        <p>The decision is saved in YugabyteDB. Meko has not confirmed its conversation entry.</p><ul>${items.join('')}</ul></section>`;
}
function draw(){
    if(!state)return;
    $('nav').innerHTML=tabs.map((n,i)=>historyOnly&&i!==1&&i!==2?'':`<button data-index="${i}" class="${n===tab?'on':''}">${n}</button>`).join('');
    $('view').innerHTML=pendingDelivery()+(tab===tabs[0]?live():tab===tabs[1]?queue():tab===tabs[2]?library():benchmark());
}
$('nav').onclick=e=>{const b=e.target.closest('[data-index]');if(b){tab=tabs[Number(b.dataset.index)];draw()}};
$('view').onclick=e=>{const b=e.target.closest('[data-cmd]');if(!b)return;const {cmd,arg}=b.dataset;
    if(cmd==='select'){const pos=document.querySelector('.qlist')?.scrollTop;active=arg;draw();document.querySelector('.qlist').scrollTop=pos;return}
    if(cmd==='audit')return audit(arg);
    if(cmd==='history')return versionHistory(arg);
    if(cmd==='retry-turn')return mutate('/retry-turn',{event:arg});
    if(cmd==='take-manual')return mutate('/manual-handoff',{ticket:arg,operation:state.desk.recoveries[arg].operation});
    if(cmd==='resume')return mutate('/resume',{ticket:arg,operation:state.desk.recoveries[arg].operation});
    if(cmd==='pair')return mutate('/compare',{});
    if(cmd==='solve'){const t=state.queue.find(x=>x.id===arg);return mutate('/solve',{ticket:arg,previous_event:state.desk.tickets.findLast(r=>r.id===arg)?.event||null,version:state.desk.versions[JSON.stringify([t.device,t.alert])]||1})}
    if(['approve','reject'].includes(cmd))return mutate('/review',{fix:arg,approve:cmd==='approve'});
    if(['advance','revoke'].includes(cmd))return mutate('/invalidate',{fix:arg,operation:cmd});
};
$('join').onclick=join;$('close').onclick=()=>$('proof').close();
$('auditbody').onclick=e=>{
    const b=e.target.closest('button[data-cmd]');if(!b)return;
    if(b.dataset.cmd==='history')return versionHistory(b.dataset.arg);
    if(b.dataset.cmd==='decision-proof')return audit(b.dataset.arg,b.closest('[data-history]').dataset.history);
};
(async()=>{const cfg=await api('/config');historyOnly=cfg.history_only===true;manualHandoff=cfg.manual_handoff===true;if(historyOnly)tab=tabs[2];if($('build'))$('build').textContent=cfg.build?'· Build '+cfg.build+(cfg.turn_recovery?' · Turn recovery':'')+(cfg.predecision_recovery?' · Ticket recovery':'')+(manualHandoff?' · Manual handoff':'')+(historyOnly?' · Read-only YSQL history':''):'· Earlier build';$('tenant').innerHTML=cfg.tenants.map(v=>'<option>'+esc(v)+'</option>').join('');
    $('agent').innerHTML=['Assigned agent',...cfg.agents].map(v=>'<option>'+v+'</option>').join('');
    $('keylabel').hidden=!cfg.requires_key;if(!cfg.requires_key)await join();else $('view').textContent='Enter your workspace access key.';
    for(const id of ['tenant','agent'])$(id).onchange=()=>join();
    setInterval(()=>{if(!busy&&!$('proof').open&&!document.hidden)refresh().catch(e=>$('error').textContent=e.message)},2500);
})().catch(e=>$('error').textContent=e.message);

