(() => {
  'use strict';
  const $ = id => document.getElementById(id);
  const money = value => new Intl.NumberFormat('en-IN', {style:'currency',currency:'INR'}).format(value/100);
  const escape = value => String(value ?? '').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
  let result = null, pendingAction = null, busy = false, generation = 0;
  function notice(message,error=false) { $('notice').hidden=false; $('notice').className=error?'error':''; $('notice').textContent=message; }
  async function read(response) {
    if (response.status===401 || response.redirected) throw new Error('Your session expired. Open Home, sign in, then compare again.');
    let body; try { body=await response.json(); } catch (_) { throw new Error('The server could not read the request. Try a smaller statement or reload the page.'); }
    if (!response.ok || !body.success) throw new Error(body.message || 'The change was not saved.');
    return body;
  }
  function candidateHTML(c,tIndex,cIndex) {
    const bills=c.bills.map(b=>`<div class="bill-grid"><div><strong>#${b.id} · ${escape(b.name)}</strong><small>Bill date ${escape(b.date)}</small></div><div><small>Bill amount</small><strong>${money(b.bill_paise)}</strong></div><div><small>Pending balance</small><strong>${money(b.due_paise)}</strong></div><div><small>Payment / Delivery</small>${escape(b.payment_status)}<br>${escape(b.delivery_status)}</div><a class="bill-link" href="/bill/${b.id}" target="_blank" rel="noopener">View bill ↗</a></div>`).join('');
    const applied=result.transactions[tIndex].applied;
    const delivery=c.bills.filter(b=>b.delivery_status!=='Delivered').map(b=>`<button class="secondary" data-action="delivered" data-bill="${b.id}" data-ti="${tIndex}" data-ci="${cIndex}">Mark #${b.id} Delivered</button>`).join('');
    return `<section class="candidate"><div class="candidate-head"><span class="badge ${c.kind==='Already paid'?'paid':'pending'}">${escape(c.kind)}</span><span class="confidence">${c.score}% confidence <small>(${c.confidence_low}–${c.confidence_high}% estimate)</small></span></div>${bills}<ul>${c.reasons.map(r=>`<li>${escape(r)}</li>`).join('')}</ul><div class="actions">${c.can_pay&&!applied?`<button data-action="paid" data-ti="${tIndex}" data-ci="${cIndex}">Mark ${c.bills.length>1?'bills':'#'+c.bills[0].id} Paid</button>`:''}${delivery}</div></section>`;
  }
  function visible(t) {
    const filter=$('filter').value;
    const relevant=filter==='all'||filter==='pending'&&!t.applied&&t.candidates.some(c=>c.can_pay)||filter==='paid'&&!t.applied&&t.candidates.some(c=>c.kind==='Already paid')||filter==='unmatched'&&!t.applied&&!t.candidates.length||filter==='applied'&&t.applied;
    const query=$('search').value.toLowerCase().trim();
    return relevant&&(!query||[t.payer,t.reference,...t.candidates.flatMap(c=>c.bills.flatMap(b=>[b.name,String(b.id)]))].some(v=>String(v).toLowerCase().includes(query)));
  }
  function render() {
    const s=result.summary;
    $('summary').innerHTML=`<div class="stat"><span>${escape(s.start)} to ${escape(s.end)}</span><strong>${s.credits} payments</strong></div><div class="stat"><span>Incoming credits</span><strong>${money(s.total_paise)}</strong></div><div class="stat"><span>Debits excluded</span><strong>${s.excluded_debits}</strong></div><div class="stat"><span>Duplicate rows skipped</span><strong>${s.duplicate_rows}</strong></div>`;
    $('results').hidden=false;
    $('payments').innerHTML=result.transactions.map((t,i)=>{
      if (!visible(t)) return '';
      const applied=t.applied?`<p class="good">Applied through bank matching to ${t.applied.bill_ids.map(id=>'#'+id).join(', ')} · ${escape(t.applied.actor)} · ${escape(t.applied.created_at)}</p>`:'';
      const group=t.payer_group?`<p class="meta">${t.payer_group.count} credits from this payer total ${money(t.payer_group.total_paise)} in this period. Review their allocation separately.</p>`:'';
      return `<article class="payment"><div class="payment-head"><div><div class="payer">${escape(t.payer||'Payer not identified')}</div><div class="meta">${escape(t.date)} · Excel row ${t.row} · Reference ${escape(t.reference||'not supplied')}</div></div><div class="amount">${money(t.credit_paise)}</div></div><p class="meta">${escape(t.remarks)}</p>${applied}${group}${!t.candidates.length?'<p>No supported bill candidate found. Leave this payment unresolved.</p><p class="meta">0% confidence (0–10% estimate); no proposed match.</p>':candidateHTML(t.candidates[0],i,0)}${t.candidates.length>1?`<details><summary>Review ${t.candidates.length-1} alternative suggestions${t.candidate_count>20?' (top 20 shown from '+t.candidate_count+')':''}</summary>${t.candidates.slice(1).map((c,j)=>candidateHTML(c,i,j+1)).join('')}</details>`:''}</article>`;
    }).join('')||'<p class="empty">No payments match this filter.</p>';
  }
  async function compare(preserve=false) {
    const file=$('statement').files[0];
    if (!file) { notice('Choose a bank statement first.',true); return; }
    if (file.size>5*1024*1024) { notice('Upload a file smaller than 5 MB.',true); return; }
    if (Boolean($('start').value)!==Boolean($('end').value)) { notice('Select both dates, or leave both empty.',true); return; }
    const version=++generation;
    $('compare').disabled=true; $('compare').textContent='Comparing…';
    if (!preserve) {result=null;$('results').hidden=true;}
    try {
      const data=new FormData($('upload-form'));
      const body=await read(await fetch('/api/bank-reconciliation/analyze',{method:'POST',body:data}));
      if (version!==generation) return;
      result=body;render();notice(preserve?'Results refreshed against current bill statuses.':'Comparison ready. Review the evidence before updating a bill.');
    } catch(error) {result=null;$('results').hidden=true;notice(error.message,true);}
    finally {$('compare').disabled=false;$('compare').textContent='Compare payments';}
  }
  $('upload-form').addEventListener('submit',e=>{e.preventDefault();if(!busy) compare();});
  for (const id of ['statement','start','end']) $(id).addEventListener('change',()=>{generation++;result=null;$('results').hidden=true;notice('Selection changed. Compare again to see updated suggestions.');});
  $('filter').addEventListener('change',()=>result&&render());$('search').addEventListener('input',()=>result&&render());
  $('payments').addEventListener('click',event=>{
    const button=event.target.closest('button[data-action]');
    if (!button||!result||busy) return;
    const t=result.transactions[Number(button.dataset.ti)],c=t.candidates[Number(button.dataset.ci)];
    const paid=button.dataset.action==='paid';
    pendingAction={paid,token:c.token,billId:Number(button.dataset.bill),generation};
    $('dialog-title').textContent=paid?'Mark bill'+(c.bills.length>1?'s':'')+' Paid?':'Mark #'+pendingAction.billId+' Delivered?';
    $('dialog-copy').textContent=paid?`${t.payer} paid ${money(t.credit_paise)} on ${t.date}.\n${c.bills.map(b=>'#'+b.id+' · '+b.name+' · bill '+money(b.bill_paise)+' · pending '+money(b.due_paise)).join('\n')}\nThis sets the selected bills to fully Paid.`:'Confirm that this order has been handed over to the customer. Payment status will remain as it is.';
    const mismatch=paid&&c.difference_paise!==0;
    $('dialog-warning').hidden=!mismatch;
    $('dialog-warning').textContent=mismatch?`The bank credit is ${money(Math.abs(c.difference_paise))} ${c.difference_paise>0?'more':'less'} than the selected bill balance. Marking Paid clears the entire pending balance; it does not record a partial payment or create a wallet credit for any excess.`:'';
    $('reason-label').hidden=!(paid&&c.requires_reason);$('reason').required=paid&&c.requires_reason;$('reason').minLength=paid&&c.requires_reason?8:0;$('reason').value='';$('dialog-error').textContent='';$('save').disabled=false;$('confirm-dialog').showModal();
  });
  $('cancel').addEventListener('click',()=>{if(!busy){$('confirm-dialog').close();pendingAction=null;}});
  $('confirm-dialog').addEventListener('cancel',event=>{if(busy) event.preventDefault();});
  $('confirm-form').addEventListener('submit',async event=>{
    event.preventDefault();if(!pendingAction||busy) return;
    if(pendingAction.generation!==generation){$('dialog-error').textContent='Selection changed. Close this dialog and compare again.';return;}
    busy=true;$('save').disabled=true;$('cancel').disabled=true;
    try {
      const action=pendingAction;
      const body=await read(await fetch(action.paid?'/api/bank-reconciliation/apply':'/api/mark-delivered',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(action.paid?{token:action.token,reason:$('reason').value}:{bill_id:action.billId})}));
      $('confirm-dialog').close();pendingAction=null;
      await compare(true);notice(body.message+(result?' Results refreshed.':' Payment action succeeded; compare again to refresh results.'));
    } catch(error) {$('dialog-error').textContent=error.message;}
    finally {busy=false;$('save').disabled=false;$('cancel').disabled=false;}
  });
  $('download').addEventListener('click',()=>{
    if(!result) return;
    const rows=[['Statement row','Payment date','Payer','Reference','Bank credit INR','Candidate rank','Bill numbers','Customers','Bill amounts INR','Pending balances INR','Match status','Confidence %','Estimated range %','Evidence','Applied bill numbers']];
    result.transactions.forEach(t=>(t.candidates.length?t.candidates:[null]).forEach((c,index)=>rows.push([t.row,t.date,t.payer,t.reference,(t.credit_paise/100).toFixed(2),c?index+1:'',c?c.bills.map(b=>b.id).join(' + '):'',c?c.bills.map(b=>b.name).join(' + '):'',c?c.bills.map(b=>(b.bill_paise/100).toFixed(2)).join(' + '):'',c?c.bills.map(b=>(b.due_paise/100).toFixed(2)).join(' + '):'',t.applied?'Applied through this feature':c?c.kind:'Unmatched',c?c.score:0,c?`${c.confidence_low}–${c.confidence_high}`:'0–10',c?c.reasons.join('; '):'No supported candidate',t.applied?t.applied.bill_ids.join(' + '):''])));
    // Neutralize spreadsheet formulas in untrusted bank/customer text.
    const cell=value=>{let text=String(value??'');if(/^[\s]*[=+\-@\t\r]/.test(text))text="'"+text;return '"'+text.replace(/"/g,'""')+'"';};
    const blob=new Blob(['\ufeff'+rows.map(row=>row.map(cell).join(',')).join('\r\n')],{type:'text/csv;charset=utf-8'});
    const url=URL.createObjectURL(blob),link=document.createElement('a');link.href=url;link.download=`bank-matching-${result.summary.start}-${result.summary.end}.csv`;document.body.append(link);link.click();link.remove();setTimeout(()=>URL.revokeObjectURL(url),1000);
  });
})();
