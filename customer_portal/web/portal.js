import { buildEngagement, nextVisit } from './engagement.js';
import { portalApi, sampleAccount } from './portal-api.js';
const $ = selector => document.querySelector(selector);
const money = value => new Intl.NumberFormat('en-IN', { style: 'currency', currency: 'INR', maximumFractionDigits: 2 }).format(value / 100);
const date = value => {
  const parsed = value && /^\d{4}-\d{2}-\d{2}$/.test(value) ? new Date(`${value}T12:00:00`) : null;
  return parsed && !Number.isNaN(parsed.getTime()) ? new Intl.DateTimeFormat('en-IN', { day: 'numeric', month: 'short', year: 'numeric' }).format(parsed) : 'Not specified';
};
const escape = value => String(value ?? '').replace(/[&<>"']/g, char => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' })[char]);
const preview = document.body.dataset.staffReview !== 'true' && new URLSearchParams(location.search).get('preview') === '1';
function pending(button, busy) { button.disabled = busy; button.setAttribute('aria-busy', String(busy)); }
if (document.body.dataset.page === 'login') {
  const { openWidget, accessTokenFrom, widgetFailure } = await import('./msg91-widget.js');
  const button = $('#phone-form button[type="submit"]');
  const restart = $('#restart-verification');
  let verifying = false;
  let settled = false;
  function state(message, busy = false) {
    $('#login-message').textContent = message;
    pending(button, busy);
  }
  restart.addEventListener('click', () => location.reload());
  const ready = portalApi.config().then(config => {
    if (!config.otpConfigured) throw new Error('Phone login is not configured yet. Please contact our team.');
    state('');
    return config;
  }).catch(error => { state(error.message); return null; });
  $('#phone-form').addEventListener('submit', async event => {
    event.preventDefault();
    if (verifying) return;
    state('Preparing secure phone verification…', true);
    const config = await ready;
    if (!config) { state('Phone login is not configured yet. Please contact our team.'); return; }
    $('#phone').readOnly = true;
    try {
      await openWidget({
        identifier: '91' + $('#phone').value,
        success: async result => {
          if (verifying || settled) return;
          verifying = true;
          state('Confirming your phone number securely…', true);
          restart.disabled = true;
          try {
            await portalApi.verifyWidget(accessTokenFrom(result));
            settled = true;
            location.replace('account.html');
          } catch (error) {
            settled = true;
            state(error.message, true);
            restart.hidden = false;
          } finally { verifying = false; restart.disabled = false; }
        },
        failure: error => {
          if (settled || verifying) return;
          state(widgetFailure(error), true);
          restart.hidden = false;
        }
      });
      if (!verifying && !settled) state('Enter your code in the verification popup. Didn’t receive it? Use Resend there for a new code.', true);
      restart.hidden = false;
    } catch (error) {
      state(error.message, true);
      restart.hidden = false;
    }
  });
}
if (document.body.dataset.page === 'account') {
  let account;
  let filter = 'all';
  const status = invoice => invoice.cancelled ? 'cancelled' : invoice.amountDue > 0 ? 'unpaid' : 'paid';
  const statusLabel = invoice => ({ cancelled: 'Cancelled', unpaid: 'Unpaid', paid: 'Paid' })[status(invoice)];
  const dialog = $('#invoice-dialog');
  $('#preview-banner').hidden = !preview;
  $('#sign-out').textContent = preview ? 'Exit preview' : 'Sign out';
  $('#sign-out').addEventListener('click', async event => {
    pending(event.target, true);
    try {
      if (!preview) await portalApi.logout();
      location.replace(account?.impersonating ? account.staffReturnUrl : 'login.html');
    } catch (error) {
      $('#account-state').hidden = false;
      $('#account-state').textContent = 'We could not sign you out. Please try again.';
      pending(event.target, false);
    }
  });
  function fillProfile() {
    $('#profile-name').value = account.customer.name || '';
    $('#profile-phone').value = account.customer.phone || '';
    $('#profile-email').value = account.customer.email || '';
    $('#profile-address').value = account.customer.address || '';
  }
  const profileDialog = $('#profile-dialog');
  $('#edit-profile').addEventListener('click', () => {
    if (!account) return;
    fillProfile();
    $('#profile-status').textContent = '';
    profileDialog.showModal();
    $('#profile-name').focus();
  });
  $('#close-profile').addEventListener('click', () => profileDialog.close());
  $('#profile-cancel').addEventListener('click', () => { fillProfile(); profileDialog.close(); });
  $('#profile-form').addEventListener('submit', async event => {
    event.preventDefault();
    const button = event.submitter;
    const profile = { name: $('#profile-name').value.trim(), email: $('#profile-email').value.trim(), address: $('#profile-address').value.trim() };
    if (!profile.name) { $('#profile-status').textContent = 'Please enter your name.'; $('#profile-name').focus(); return; }
    pending(button, true);
    $('#profile-cancel').disabled = true;
    $('#profile-status').textContent = 'Saving…';
    try {
      if (preview) account.customer = { ...account.customer, ...profile };
      else account.customer = (await portalApi.updateProfile(profile)).customer;
      fillProfile();
      if (!preview) $('#greeting').textContent = `Hello, ${account.customer.name}.`;
      $('#profile-status').textContent = preview ? 'Sample profile updated for this visit.' : account.localTest ? 'Profile saved locally on this computer.' : 'Your profile has been updated.';
    } catch (error) { $('#profile-status').textContent = error.message; }
    finally { pending(button, false); $('#profile-cancel').disabled = false; }
  });
  function renderTimeSaved() {
    let storage;
    try { storage = sessionStorage; } catch { storage = null; }
    const visit = nextVisit(storage, 'ft-engagement-visit');
    const content = buildEngagement(account, visit);
    $('#time-title').textContent = content.title;
    $('#time-context').textContent = content.copy;
    $('#time-total').textContent = content.total;
    $('#time-total-label').textContent = content.label;
    $('#time-footnote').textContent = content.footnote;
    $('#time-period').textContent = content.showHours ? 'A LITTLE HELP. MORE FREEDOM.' : 'LESS TO DO. MORE YOU.';
    $('#time-summary').hidden = !content.showHours;
    const story = content.cards.length ? content.cards[visit % content.cards.length] : null;
    const secondary = content.nudge || (story ? { headline: story.headline, text: story.text, action: 'Plan your next pickup' } : {
      headline: 'Let us lighten your next laundry day.',
      text: 'Everyday washing, crisp ironing or a fresh start for your shoes. Find the care that fits your routine.',
      action: 'Explore your laundry options'
    });
    $('#nudge-kicker').textContent = content.nudge ? 'A LITTLE MORE OFF YOUR LIST' : story ? 'GOOD CARE. MORE BREATHING ROOM.' : 'YOUR NEXT FRESH START';
    $('#nudge-title').textContent = secondary.headline;
    $('#nudge-copy').textContent = secondary.text;
    $('#nudge-link').textContent = secondary.action;
    $('#nudge-link').href = 'https://wa.me/917036022033?text=' + encodeURIComponent(`Hi Fresh Threads! I’d like to know more: ${secondary.action}.`);
  }
  function renderList() {
    const query = $('#invoice-search').value.trim().toLowerCase();
    const invoices = account.invoices.filter(invoice => (filter === 'all' || status(invoice) === filter) &&
      [invoice.number, ...invoice.items.map(item => `${item.service} ${item.description}`)].join(' ').toLowerCase().includes(query));
    const reviews = (account.reviewInvoices || []).filter(i => filter === 'all' && i.number.toLowerCase().includes(query));
    $('#result-count').textContent = `${invoices.length} ${invoices.length === 1 ? 'invoice' : 'invoices'}`;
    $('#invoice-list').innerHTML = invoices.length ? invoices.map(invoice => `<article class="invoice-row"><div><h3>${escape(invoice.number)}</h3><p>${escape(invoice.items.map(item => item.service).join(' · '))}</p><small>Invoice date: ${date(invoice.date)}</small></div><div><small>Invoice total</small><span class="invoice-amount">${money(invoice.invoiceTotal)}</span><span class="status ${status(invoice)}">${statusLabel(invoice)}</span></div><div><small>Amount due</small><strong>${money(invoice.cancelled ? 0 : invoice.amountDue)}</strong></div><button class="secondary-button" data-invoice="${escape(invoice.id)}" aria-label="View invoice ${escape(invoice.number)}">View details</button></article>`).join('') : '<div class="state-card">No invoices found. Try a different search or filter.</div>';
    for (const review of reviews) $('#invoice-list').insertAdjacentHTML('beforeend', `<article class="state-card"><h3>${escape(review.number)}</h3><p>${escape(review.reason)} Amount unavailable; excluded from the total above.</p></article>`);
    document.querySelectorAll('[data-filter]').forEach(button => button.setAttribute('aria-pressed', String(button.dataset.filter === filter)));
  }
  function openInvoice(invoice) {
    const row = (label, value, className = '') => `<div class="${className}"><span>${label}</span><span>${money(value)}</span></div>`;
    $('#invoice-detail').innerHTML = `<span class="portal-eyebrow">${preview ? 'SAMPLE INVOICE' : 'FRESH THREADS'}</span><h2 id="invoice-title">${escape(invoice.number)}</h2><span class="status ${status(invoice)}">${statusLabel(invoice)}</span><p class="detail-meta">${escape(account.customer.name)} · ${escape(account.customer.phone)}<br>Invoice date: ${date(invoice.date)}<br>Expected ready date: ${date(invoice.deliveryDate)}</p>${invoice.cancelled ? '<p class="preview-note">This invoice was cancelled. Nothing is due against this invoice.</p>' : ''}<table class="line-items"><caption class="sr-only">Invoice items</caption><thead><tr><th scope="col">Service & details</th><th scope="col">Quantity</th><th scope="col">Amount</th></tr></thead><tbody>${invoice.items.map(item => `<tr><td>${escape(item.service)}<small>${escape(item.description)}</small><small>${money(item.rate)} / ${escape(item.unit)}</small></td><td>${escape(item.quantity)} ${escape(item.unit)}</td><td>${money(item.total)}</td></tr>`).join('')}</tbody></table><div class="totals">${row('Services subtotal', invoice.subtotal)}${invoice.discount ? row('Discount', -invoice.discount) : ''}${invoice.expressCharge ? row('Express charge', invoice.expressCharge) : ''}${row('Invoice total', invoice.invoiceTotal)}${row('Wallet applied', -invoice.walletUsed)}${row('Advance paid', -invoice.advancePaid)}${invoice.otherPayments ? row('Other payments received', -invoice.otherPayments) : ''}${invoice.settledBalance ? row('Remaining balance marked paid', -invoice.settledBalance) : ''}${row('Amount due', invoice.cancelled ? 0 : invoice.amountDue, 'total-final')}</div>${invoice.settledBalance ? '<p class="field-help">The billing system marks this balance as paid. A separate payment date or method is not recorded here.</p>' : ''}${preview ? '<p class="field-help">Fictional invoice for preview. This is not a payment receipt.</p>' : ''}`;
    $('#invoice-question').href = 'https://wa.me/917036022033?text=' + encodeURIComponent(`Hi Fresh Threads, I have a question about invoice ${invoice.number}.`);
    $('#print-note').hidden = true;
    dialog.showModal();
  }
  $('#invoice-list').addEventListener('click', event => {
    const button = event.target.closest('[data-invoice]');
    if (button) openInvoice(account.invoices.find(invoice => invoice.id === button.dataset.invoice));
  });
  dialog.querySelector('.dialog-close').addEventListener('click', () => dialog.close());
  $('#print-invoice').addEventListener('click', () => { $('#print-note').hidden = false; window.print(); });
  $('#invoice-search').addEventListener('input', renderList);
  document.querySelectorAll('[data-filter]').forEach(button => button.addEventListener('click', () => { filter = button.dataset.filter; renderList(); }));
  $('#show-unpaid').addEventListener('click', () => {
    filter = 'unpaid'; $('#invoice-search').value = ''; renderList(); $('#invoices-title').scrollIntoView({ block: 'start' });
  });
  try {
    account = preview ? await sampleAccount() : await portalApi.account();
    if (account.localTest) {
      $('#preview-banner').hidden = false;
      $('#preview-banner').textContent = 'Local test · Real customer data from AWS snapshot · OTP login · Read-only invoice snapshot';
    }
    if (account.impersonating) {
      $('#preview-banner').hidden = false;
      $('#preview-banner').textContent = `Staff view · ${account.customer.name} · Read-only customer preview`;
      $('#sign-out').textContent = 'Exit staff view';
      const returnLink = document.createElement('a');
      returnLink.href = account.staffReturnUrl; returnLink.textContent = 'Back to staff customers';
      $('#preview-banner').append(' · ', returnLink);
      $('#profile-form button[type="submit"]').disabled = true;
      $('#profile-note').textContent = 'Staff preview is read-only.';
    }
    account.invoices.sort((a, b) => b.date.localeCompare(a.date));
    $('#greeting').textContent = preview ? 'Welcome to your fresh corner.' : `Hello, ${account.customer.name}.`;
    const unpaid = account.invoices.filter(invoice => !invoice.cancelled && invoice.amountDue > 0);
    $('#outstanding').textContent = money(unpaid.reduce((sum, invoice) => sum + invoice.amountDue, 0));
    $('#due-count').textContent = unpaid.length ? `Across ${unpaid.length} unpaid ${unpaid.length === 1 ? 'invoice' : 'invoices'}.` : 'You’re all settled up.';
    $('#wallet').textContent = account.walletCredit == null ? 'Unavailable' : money(account.walletCredit);
    $('#invoice-count').textContent = account.invoices.length + (account.reviewInvoices || []).length;
    if (account.reviewInvoices?.length) {
      $('#account-state').hidden = false;
      $('#account-state').textContent = `${account.reviewInvoices.length} historical invoice needs review. Its amount is unavailable and excluded from the outstanding total. Other invoices are shown below.`;
      $('.due-card > span').textContent = 'Verified outstanding amount';
    }
    $('#account-phone').textContent = account.customer.phone;
    fillProfile();
    $('#profile-note').textContent = account.impersonating ? 'Staff preview is read-only.' : preview ? 'Sample account: changes last for this visit only.' : account.localTest ? 'Local test: profile changes are saved on this computer. They do not update the live FreshThreads account.' : '';
    $('#account-state').hidden = !account.reviewInvoices?.length;
    $('#account-content').hidden = false;
    renderList();
    renderTimeSaved();
  } catch (error) {
    if (error.status === 401) location.replace(document.body.dataset.staffReview === 'true' ? '/customers' : 'login.html');
    else {
      $('#account-state').textContent = error.message + ' ';
      const link = document.createElement('a'); link.href = document.body.dataset.staffReview === 'true' ? '/customers' : 'login.html'; link.textContent = document.body.dataset.staffReview === 'true' ? 'Back to staff customers' : 'Back to login';
      $('#account-state').append(link);
    }
  }
}
