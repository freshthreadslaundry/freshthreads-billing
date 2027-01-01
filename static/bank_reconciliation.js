(() => {
  'use strict';
  const $ = id => document.getElementById(id);
  const money = value => new Intl.NumberFormat('en-IN', {style:'currency',currency:'INR'}).format(value/100);
  const amount = value => new Intl.NumberFormat('en-IN', {minimumFractionDigits:value%100 ? 2 : 0, maximumFractionDigits:2}).format(value/100);
  const escape = value => String(value ?? '').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
  const level = score => score > 85 ? 'high' : score >= 70 ? 'medium' : 'low';
  let result = null, pendingAction = null, busy = false, generation = 0, readingDates = false;
  const expanded = new Set();

  function notice(message,error=false) {
    $('notice').hidden=false;
    $('notice').className=error?'error':'';
    $('notice').textContent=message;
  }
  async function read(response) {
    if (response.status===401 || response.redirected) throw new Error('Your session expired. Open Home, sign in, then compare again.');
    let body;
    try { body=await response.json(); }
    catch (_) { throw new Error('The server could not read the request. Try a smaller statement or reload the page.'); }
    if (!response.ok || !body.success) throw new Error(body.message || 'The request could not be completed.');
    return body;
  }
  function showWarnings(summary) {
    const warnings=summary?.warnings||[];
    $('statement-warning').hidden=!warnings.length;
    $('statement-warning').textContent=warnings.join('\n');
  }
  const sourceLocation=t=>t.source_format==='PDF'?`PDF page ${t.source_page}, transaction ${t.row}`:`Excel row ${t.row}`;
  function invalidate() {
    generation++;
    result=null;
    expanded.clear();
    showWarnings(null);
    $('results').hidden=true;
  }
  function selectedFile() {
    const file=$('statement').files[0];
    if (!file) throw new Error('Choose a bank statement first.');
    if (file.size>5*1024*1024) throw new Error('Upload a file smaller than 5 MB.');
    return file;
  }
  async function populateDates() {
    invalidate();
    const version=generation;
    $('start').value=''; $('end').value='';
    readingDates=false;
    $('start').disabled=false; $('end').disabled=false;
    $('compare').disabled=false; $('compare').textContent='Compare';
    let file;
    try { file=selectedFile(); }
    catch(error) { notice(error.message,true); return; }
    readingDates=true;
    $('compare').disabled=true; $('compare').textContent='Reading…';
    $('start').disabled=true; $('end').disabled=true;
    notice('Reading dates from the statement…');
    try {
      const data=new FormData(); data.append('statement',file); data.append('mode','dates');
      const body=await read(await fetch('/api/bank-reconciliation/analyze',{method:'POST',body:data}));
      if (version!==generation) return;
      $('start').value=body.summary.earliest;
      $('end').value=body.summary.latest;
      showWarnings(body.summary);
      notice('Statement dates filled. Adjust them if needed, then Compare.');
    } catch(error) {
      if (version===generation) notice(error.message,true);
    } finally {
      if (version===generation) {
        readingDates=false;
        $('start').disabled=false; $('end').disabled=false;
        $('compare').disabled=false; $('compare').textContent='Compare';
      }
    }
  }

  function matchingGroups() {
    if (!result) return [];
    const filter=$('filter').value, query=$('search').value.trim().toLowerCase();
    const groups=[];
    result.outstanding_bills.forEach(({bill:b,matches},bi)=>{
      if (b.payment_status==='Paid' || b.due_paise<=0) return;
      const pending=matches.map(m=>{
        const ti=m.transaction_index, ci=m.candidate_index, t=result.transactions[ti];
        return {t,ti,c:t.candidates[ci],ci};
      });
      const billMatches=!query || [b.name,String(b.id)].some(value=>String(value).toLowerCase().includes(query));
      const options=pending.filter(({t,c})=>(filter==='all'||level(c.score)===filter) && (billMatches||[t.payer,t.reference].some(value=>String(value||'').toLowerCase().includes(query))));
      if (options.length || (!pending.length && (filter==='all'||filter==='unmatched') && billMatches)) groups.push({b,bi,options});
    });
    return groups;
  }
  function syncTableWidth() {
    if ($('results').hidden) return;
    const width=$('table-wrap').clientWidth;
    $('table-wrap').style.setProperty('--data-width',`${Math.max(1,width-(window.innerWidth>720 ? 72 : 0))}px`);
  }
  function rowHTML(group, option, alternate=false) {
    const {b,bi,options}=group, t=option?.t, ti=option?.ti ?? -1, c=option?.c, ci=option?.ci ?? -1;
    const toggle=!alternate && options.length>1 ? `<button type="button" class="alternatives-toggle" data-action="alternatives" data-bi="${bi}" aria-expanded="${expanded.has(b.id)}" aria-label="Show alternative payments for bill ${b.id}">${expanded.has(b.id)?'−': '+'} ${options.length-1} payments</button>` : '';
    const delivery=b.delivery_status==='Delivered' ? `<span class="done" aria-label="Bill ${b.id} already delivered">✓</span>` : `<button type="button" class="row-action secondary" data-action="delivered" data-bill="${b.id}" data-bi="${bi}" data-ti="${ti}" data-ci="${ci}" aria-label="Mark bill ${b.id} Delivered">Deliver</button>`;
    const score=c?.score;
    return `<tr class="match-row${alternate?' alternative-row':''}" data-bi="${bi}" data-ti="${ti}" data-ci="${ci}">
      <td>${escape(b.name)}<span class="bill-ids">#${b.id}</span>${toggle}</td>
      <td ${t?`title="${escape(t.date+' · '+(t.reference||'No reference'))}"`:''}>${t?escape(t.payer||'Not identified'):'<span class="unmatched">No match found</span>'}</td>
      <td class="money">${amount(b.bill_paise)}</td>
      <td class="money">${t?amount(t.credit_paise):'—'}</td>
      <td class="confidence">${c?`<button type="button" class="confidence-chip ${level(score)}" data-action="details" data-bi="${bi}" data-ti="${ti}" data-ci="${ci}" aria-label="${score}% confidence. View match details">${score}%</button>`:'—'}</td>
      <td class="action-cell">${c?.can_pay ? `<button type="button" class="row-action" data-action="paid" data-bi="${bi}" data-ti="${ti}" data-ci="${ci}" aria-label="Mark bill${c.bills.length>1?'s':''} ${c.bills.map(b=>b.id).join(' and ')} Paid">${c.bills.length>1?'Pay '+c.bills.length+' bills':'Paid'}</button>` : '—'}</td>
      <td class="action-cell">${delivery}</td>
      <td><a class="bill-link" href="/bill/${b.id}" aria-label="View bill ${b.id}">#${b.id} ↗</a></td>
    </tr>`;
  }
  function render() {
    const groups=matchingGroups(), s=result.summary;
    $('results').hidden=false;
    showWarnings(s);
    $('summary').textContent=`${groups.length} outstanding bills shown · ${s.outstanding_bills} outstanding · ${s.matched_bills} with possible payments · ${s.outstanding_bills-s.matched_bills} with no match · ${s.credits} statement credits (${money(s.total_paise)})${s.excluded_applied?' · '+s.excluded_applied+' previously applied, excluded':''}`;
    $('payments').innerHTML=groups.map(group=>rowHTML(group,group.options[0])+(expanded.has(group.b.id)?group.options.slice(1).map(option=>rowHTML(group,option,true)).join(''):'')).join('') || '<tr><td colspan="8" class="empty">No outstanding bills for this filter.</td></tr>';
    syncTableWidth();
  }
  async function compare(preserve=false) {
    if (readingDates) return false;
    let file;
    try { file=selectedFile(); }
    catch(error) { notice(error.message,true); return false; }
    if (Boolean($('start').value)!==Boolean($('end').value)) { notice('Select both dates.',true); return false; }
    const version=++generation;
    $('compare').disabled=true; $('compare').textContent='Comparing…';
    if (!preserve) { result=null; expanded.clear(); $('results').hidden=true; }
    try {
      const data=new FormData($('upload-form'));
      const body=await read(await fetch('/api/bank-reconciliation/analyze',{method:'POST',body:data}));
      if (version!==generation) return false;
      result=body;
      $('start').value=body.summary.start; $('end').value=body.summary.end;
      render();
      notice(preserve?'Pending matches refreshed.':'Comparison ready. Outstanding bills checked against the statement. Bills without a payment match are included.');
      return true;
    } catch(error) {
      if (version===generation) { result=null; $('results').hidden=true; notice(error.message,true); }
      return false;
    } finally {
      if (version===generation) { $('compare').disabled=false; $('compare').textContent='Compare'; }
    }
  }

  $('statement').addEventListener('change',()=>{if(!busy) populateDates();});
  for (const id of ['start','end']) $(id).addEventListener('change',()=>{
    invalidate(); $('compare').disabled=false; $('compare').textContent='Compare';
    notice('Dates changed. Compare again to update the matches.');
  });
  $('upload-form').addEventListener('submit',event=>{event.preventDefault(); if(!busy) compare();});
  $('filter').addEventListener('change',()=>{expanded.clear(); if(result) render();});
  $('search').addEventListener('input',()=>{if(result) render();});
  window.addEventListener('resize',syncTableWidth);
  if (window.ResizeObserver) new ResizeObserver(syncTableWidth).observe($('table-wrap'));

  $('payments').addEventListener('click',event=>{
    const button=event.target.closest('button[data-action]');
    if (!button || !result || busy) return;
    const bi=Number(button.dataset.bi), b=result.outstanding_bills[bi]?.bill;
    const ti=Number(button.dataset.ti),ci=Number(button.dataset.ci),t=result.transactions[ti],c=t?.candidates[ci];
    const action=button.dataset.action;
    if (action==='alternatives') {
      if (expanded.has(b.id)) expanded.delete(b.id); else expanded.add(b.id);
      render(); return;
    }
    if (action==='details') {
      $('match-details').textContent=`Account name: ${t.payer}\nBank payment: ${money(t.credit_paise)} · ${t.date}\nReference: ${t.reference||'Not supplied'}\n${sourceLocation(t)}\n\n`+(c ? `${c.bills.map(b=>`#${b.id} · ${b.name}\nBill ${money(b.bill_paise)} · pending ${money(b.due_paise)} · ${b.date}`).join('\n\n')}\n\nConfidence: ${c.score}% (${c.confidence_low}–${c.confidence_high}% estimated range)\n${c.reasons.join('\n')}` : 'No supported pending bill match.\nConfidence: 0% (0–10% estimated range).')+(t.payer_group?`\n\n${t.payer_group.count} credits from this account total ${money(t.payer_group.total_paise)} in this period. Allocate each credit separately.`:'')+(t.candidate_count>t.candidates.length?`\n\nShowing the top ${t.candidates.length} of ${t.candidate_count} suggestions.`:'');
      $('details-dialog').showModal(); return;
    }
    const paid=action==='paid';
    if (paid && !c) return;
    pendingAction={paid,token:c?.token,billId:Number(button.dataset.bill),generation};
    $('dialog-title').textContent=paid?'Mark bill'+(c.bills.length>1?'s':'')+' Paid?':'Mark #'+pendingAction.billId+' Delivered?';
    $('dialog-copy').textContent=paid?`${t.payer} paid ${money(t.credit_paise)} on ${t.date}.\n${c.bills.map(b=>'#'+b.id+' · '+b.name+' · bill '+money(b.bill_paise)+' · pending '+money(b.due_paise)).join('\n')}\nThis fully settles the selected bills, which will leave this pending-only list.`:'Confirm that this order has been handed over to the customer. Payment status stays pending.';
    const mismatch=paid && c.difference_paise!==0;
    $('dialog-warning').hidden=!mismatch;
    $('dialog-warning').textContent=mismatch?`The credit is ${money(Math.abs(c.difference_paise))} ${c.difference_paise>0?'more':'less'} than the selected balance. Marking Paid clears the whole pending balance; it does not record a partial payment or wallet credit for excess money.`:'';
    $('reason-label').hidden=!(paid && c?.requires_reason);
    $('reason').required=paid && c?.requires_reason; $('reason').minLength=paid && c?.requires_reason?8:0; $('reason').value='';
    $('also-delivered-label').hidden=!(paid && c?.bills.some(b=>b.delivery_status!=='Delivered'));
    $('also-delivered').checked=false;
    $('dialog-error').textContent=''; $('save').disabled=false;
    $('confirm-dialog').showModal();
  });
  $('close-details').addEventListener('click',()=>$('details-dialog').close());
  $('cancel').addEventListener('click',()=>{if(!busy) {$('confirm-dialog').close(); pendingAction=null;}});
  $('confirm-dialog').addEventListener('cancel',event=>{if(busy) event.preventDefault();});
  $('confirm-form').addEventListener('submit',async event=>{
    event.preventDefault(); if(!pendingAction || busy) return;
    if (pendingAction.generation!==generation) { $('dialog-error').textContent='Selection changed. Close this dialog and compare again.'; return; }
    busy=true; $('save').disabled=true; $('cancel').disabled=true;
    try {
      const action=pendingAction;
      const body=await read(await fetch(action.paid?'/api/bank-reconciliation/apply':'/api/mark-delivered',{
        method:'POST',headers:{'Content-Type':'application/json'},
        body:JSON.stringify(action.paid?{token:action.token,reason:$('reason').value,mark_delivered:!$('also-delivered-label').hidden && $('also-delivered').checked}:{bill_id:action.billId})
      }));
      $('confirm-dialog').close(); pendingAction=null;
      const refreshed=await compare(true);
      notice(body.message+(refreshed?' Pending list refreshed.':' Compare again to refresh the pending list.'),!refreshed);
    } catch(error) { $('dialog-error').textContent=error.message; }
    finally { busy=false; $('save').disabled=false; $('cancel').disabled=false; }
  });

  $('download').addEventListener('click',()=>{
    if (!result) return;
    const rows=[['Name (from bill)','Account name (statement)','Bill amount INR','Paid amount INR','Confidence %','Confidence level','Bill numbers','Pending balance INR','Payment date','Reference','Estimated range %','Evidence','Source','Source page','Source row']];
    matchingGroups().forEach(({b,options})=>(options.length?options:[null]).forEach(option=>{
      const c=option?.c,t=option?.t;
      rows.push([b.name,t?.payer||'',(b.bill_paise/100).toFixed(2),t?(t.credit_paise/100).toFixed(2):'',c?.score??'',c?level(c.score):'No match',b.id,(b.due_paise/100).toFixed(2),t?.date||'',t?.reference||'',c?`${c.confidence_low}–${c.confidence_high}`:'',c?c.reasons.join('; ')+(c.bills.length>1?'; Payment covers bills '+c.bills.map(b=>b.id).join(' + '):''):'No match found',t?.source_format||'',t?.source_page||'',t?.row||'']);
    }));
    const cell=value=>{let text=String(value??''); if(/^[\s]*[=+\-@\t\r]/.test(text)) text="'"+text; return '"'+text.replace(/"/g,'""')+'"';};
    const blob=new Blob(['\ufeff'+rows.map(row=>row.map(cell).join(',')).join('\r\n')],{type:'text/csv;charset=utf-8'});
    const url=URL.createObjectURL(blob),link=document.createElement('a');
    link.href=url; link.download=`pending-bank-matches-${result.summary.start}-${result.summary.end}.csv`;
    document.body.append(link); link.click(); link.remove(); setTimeout(()=>URL.revokeObjectURL(url),1000);
  });
})();
