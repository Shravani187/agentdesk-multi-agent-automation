import gsap from 'gsap'
import { Flip } from 'gsap/Flip'
import { createApi } from './api.js'
import { createGraph } from './graph.js'
import { escapeHtml, renderAnswer } from './render.js'
import './styles/app.scss'

gsap.registerPlugin(Flip)
const api = createApi()
const $ = (s) => document.querySelector(s)
const esc = escapeHtml
const SYM = { USD: '$', INR: '₹', EUR: '€', GBP: '£' }
const money = (n, c = 'USD') => (n == null ? 'Quotation pending' : n < 0 ? '-' + money(-n, c) : c === 'INR' ? `₹${Math.round(n).toLocaleString('en-IN')}` : `${SYM[c] || c + ' '}${Number(n).toLocaleString(undefined, { maximumFractionDigits: 2 })}`)
const COLUMNS = [['new', 'New'], ['running', 'Agents working'], ['awaiting_approval', 'Needs your approval'], ['blocked', 'Needs resolution'],
  ['sent', 'Sent'], ['followed_up', 'Followed up'], ['closed', 'Spam / rejected']]
const col = (s) => (['spam', 'rejected', 'error'].includes(s) ? 'closed' : s === 'sending' ? 'sent' : s)
const TYPE = { quotation: 'Quotation', negotiation: 'Needs negotiation', clarification: 'Needs clarification' }
let me = null
let openId = null
let poll = null
let busy = false
const graph = createGraph($('#graph'))

// ---------- auth ----------
let mode = 'login'
document.querySelectorAll('[data-tab]').forEach((b) => (b.onclick = () => {
  mode = b.dataset.tab
  document.querySelectorAll('[data-tab]').forEach((t) => t.setAttribute('aria-selected', t === b))
  $('[data-only=register]').hidden = mode !== 'register'
  $('#login').name.required = mode === 'register'
  if (mode === 'register') $('#login').email.value = $('#login').password.value = ''
}))
$('#login').onsubmit = async (e) => {
  e.preventDefault()
  const f = e.target
  const btn = f.querySelector('button[type=submit]')
  btn.disabled = true
  try {
    const body = { email: f.email.value, password: f.password.value, ...(mode === 'register' && { name: f.name.value }) }
    api.setToken((await api.req(`/api/auth/${mode}`, { method: 'POST', body })).token)
    await start()
  } catch (err) { f.querySelector('.err').textContent = err.message } finally { btn.disabled = false }
}
$('#logout').onclick = () => { api.setToken(''); location.reload() }

// ---------- views ----------
function view(name) {
  document.querySelectorAll('[data-panel]').forEach((p) => (p.hidden = p.dataset.panel !== name))
  document.querySelectorAll('[data-view]').forEach((b) => (b.dataset.view === name ? b.setAttribute('aria-current', 'page') : b.removeAttribute('aria-current')))
  ;({ outbox: loadOutbox, model: loadModel, automations: loadAutomation, mcp: loadConnect }[name] || (() => {}))()
}
document.querySelectorAll('[data-view]').forEach((b) => (b.onclick = () => view(b.dataset.view)))

async function loadStats() {
  const s = await api.req('/api/stats')
  $('#stats').innerHTML = [['Leads', s.total], ['Needs approval', s.needs_approval], ['Needs resolution', s.blocked],
    ['Firm quotes (not revenue)', money(s.quoted_value)], ['Follow-ups scheduled', s.follow_ups_scheduled]]
    .map(([k, v]) => `<div class="stat"><b>${v}</b><span>${k}</span></div>`).join('')
}

async function loadBoard() {
  const leads = await api.req('/api/leads')
  const board = $('#board')
  const state = Flip.getState(board.querySelectorAll('.lead'))
  board.innerHTML = COLUMNS.map(([key, label]) => {
    const items = leads.filter((l) => col(l.status) === key)
    return `<div class="col" data-col="${key}"><h3>${label} <span>${items.length}</span></h3><div class="col-body">${items.map((l) => `
      <button class="lead ${l.status}" data-flip-id="l${l.id}" data-id="${l.id}" aria-label="${esc(l.company || l.name)}, ${l.status.replace('_', ' ')}">
        <b>${esc(l.company || l.name)}</b><span>${esc(l.triage ? l.triage.service.replace('_', ' ') : 'not triaged')}${l.proposal_type ? ' · ' + TYPE[l.proposal_type] : ''}</span>
        <span class="row"><em class="pri ${l.triage?.priority || ''}">${l.triage?.priority || l.source}</em><i>${l.proposal_type === 'quotation' ? money(l.quote_total) : l.status === 'spam' ? '' : l.proposal_type ? 'No firm quote' : ''}</i></span></button>`).join('') || '<p class="empty">Nothing here</p>'}</div></div>`
  }).join('')
  Flip.from(state, { duration: 0.5, ease: 'power2.inOut', absolute: true })
}
$('#board').onclick = (e) => { const b = e.target.closest('.lead'); if (b) openLead(+b.dataset.id) }

// ---------- lead drawer ----------
let pv = 'preview'
document.querySelectorAll('[data-pv]').forEach((b) => (b.onclick = () => setPv(b.dataset.pv)))
function setPv(v) {
  pv = v
  document.querySelectorAll('[data-pv]').forEach((t) => t.setAttribute('aria-selected', t.dataset.pv === v))
  $('#d-preview').hidden = v !== 'preview'
  $('#d-proposal').hidden = v !== 'edit'
  if (v === 'preview') $('#d-preview').innerHTML = renderAnswer($('#d-proposal').value) || '<p class="muted">No proposal yet.</p>'
  else $('#d-proposal').focus()
}

async function openLead(id) {
  openId = id
  history.replaceState(null, '', `#lead-${id}`)
  if (!$('#drawer').open) $('#drawer').showModal()
  setPv('preview')
  await renderLead(true)
}

function facts(f) {
  if (!f) return ''
  const b = f.budget
  const rows = [['Service', f.known_service ? f.service_name : 'Not clear yet'], ['Reply type', TYPE[f.proposal_type]],
    ['Customer budget', b.status === 'ok' ? money(b.amount, b.currency) : `Not provided (${b.status.replace('_', ' ')})`]]
  if (b.status === 'ok' && b.currency !== f.catalog_currency) {
    rows.push(['Budget in ' + f.catalog_currency, f.fx?.verified ? `${money(b.in_catalog_currency)} · rate ${f.fx.rate} (${f.fx.source}, ${f.fx.as_of})` : 'Conversion could not be verified'])
  }
  rows.push(['Catalog price', f.known_service ? `${money(f.quote_total)} · about ${f.quote_days} days` : 'Quotation pending'])
  if (f.quote_in_budget_currency) rows.push(['Catalog price in ' + b.currency, money(f.quote_in_budget_currency, b.currency)])
  if (f.known_service) rows.push(['Smallest package', `${money(f.reduced_scope_total)} · about ${f.reduced_scope_days} days`])
  if (f.difference != null) rows.push(['Budget difference', `${f.difference >= 0 ? '+' : ''}${money(f.difference)} (${f.budget_status.replaceAll('_', ' ')})`])
  rows.push(['Deposit', f.deposit.allowed ? `${f.deposit.percent}% = ${money(f.deposit.amount)}, only after scope and price are agreed` : 'Not requested yet'])
  rows.push(['Timeline', `${f.deadline.raw || 'Not provided'} · ${f.deadline.status.replaceAll('_', ' ')}`], ['Business size', f.business_size])
  return rows.map(([k, v]) => `<dt>${esc(k)}</dt><dd>${esc(v)}</dd>`).join('')
}

const BANNERS = {
  spam: 'Marked as spam. The agents stopped after triage, so there is no proposal, and it can\'t be approved or regenerated.',
  rejected: 'Rejected. Its history is kept; it can\'t be sent or regenerated.',
  sent: 'Sent. The proposal and its history are locked; it can\'t be regenerated or sent again.',
  followed_up: 'Sent and followed up. The history is locked.',
  blocked: 'Needs resolution: the reviewer found critical issues it couldn\'t fix. Edit the proposal or regenerate it; it can\'t be sent until the checks pass.',
  running: 'The agents are working on this lead…', error: 'The pipeline hit an error. You can run the agents again.',
}

async function renderLead(first = false) {
  let l
  try { l = await api.req(`/api/leads/${openId}`) } catch (e) { $('#d-err').textContent = e.message; return }
  const f = l.facts
  $('#d-status').textContent = l.status.replace('_', ' ') + (f ? ` · ${TYPE[f.proposal_type]}` : '')
  $('#d-title').textContent = l.company || l.name
  $('#d-sub').textContent = `${l.name} · ${l.email} · via ${l.source}`
  $('#d-msg').textContent = l.message
  const t = l.triage
  $('#d-chips').innerHTML = t ? [t.service.replace('_', ' '), `scope: ${t.size}`, `${t.priority} priority`, t.spam ? 'spam' : null, t.spam_overridden ? 'model said spam: overridden (real service + budget)' : null, ...(f?.flags || []).map((x) => x.replaceAll('_', ' ')), `triage: ${t.backend}`]
    .filter(Boolean).map((c) => `<span class="chip">${esc(c)}</span>`).join('') : ''
  $('#d-facts').innerHTML = t?.spam ? '' : facts(f)
  $('#d-questions').innerHTML = !t?.spam && f?.questions?.length ? '<li class="qh">Questions the reply asks:</li>' + f.questions.map((q) => `<li>${esc(q)}</li>`).join('') : ''
  $('#d-follow').innerHTML = l.follow_up ? `<p class="follow">Follow-up: <b>${esc(l.follow_up.status)}</b> · due ${new Date(l.follow_up.due).toLocaleString()} ${l.follow_up.note ? '· ' + esc(l.follow_up.note) : ''}
    ${l.follow_up.status === 'scheduled' ? '<button class="link" id="d-cancel">Cancel follow-up</button>' : ''}</p>` : ''
  $('#d-cancel')?.addEventListener('click', () => act('cancel-follow-up'))
  $('#d-trace').innerHTML = l.trace.map((s) => `<li><b>${esc(s.agent)}</b> ${esc(s.summary)}<small>${[s.model, s.cache && 'cache ' + s.cache, s.fallback && 'fallback', s.ms ? s.ms + ' ms' : ''].filter(Boolean).map(esc).join(' · ')}</small></li>`).join('')
    || '<li class="muted">The agents haven\'t run yet.</li>'
  const ta = $('#d-proposal')
  if (first || document.activeElement !== ta) ta.value = l.proposal
  if (pv === 'preview') $('#d-preview').innerHTML = t?.spam ? `<p class="muted">${BANNERS.spam}</p>` : renderAnswer(l.proposal) || '<p class="muted">No proposal yet. Run the agents to draft one.</p>'
  const issues = l.review?.issues || []
  $('#d-issues').innerHTML = issues.map((i) => `<p class="${i.severity === 'critical' ? 'crit' : 'warn'}">${i.severity === 'critical' ? 'Blocking' : 'Suggestion'}: ${esc(i.message)}</p>`).join('')
  const banner = BANNERS[l.status]
  $('#d-banner').hidden = !banner
  $('#d-banner').textContent = banner || ''
  $('#d-banner').className = `banner ${l.status}`
  const can = { run: ['new', 'awaiting_approval', 'blocked', 'error'].includes(l.status), approve: ['awaiting_approval', 'blocked'].includes(l.status),
    reject: ['new', 'awaiting_approval', 'blocked', 'error'].includes(l.status) }
  $('#d-first').hidden = l.status !== 'new' && l.status !== 'error'
  $('#d-regen').hidden = !can.run || l.status === 'new'
  $('#d-approve').hidden = !can.approve
  $('#d-reject').hidden = !can.reject
  $('#d-approve').textContent = me?.email_delivery === 'smtp' && !me?.is_demo ? 'Approve & send email' : 'Approve & simulate send'
  ta.readOnly = !can.approve
  for (const b of ['#d-first', '#d-run', '#d-approve', '#d-reject']) $(b).disabled = busy || l.status === 'running'
  graph.update(l.trace, l.status)
  clearTimeout(poll)
  if (l.status === 'running') poll = setTimeout(() => renderLead().then(refresh), 1000)
}

async function act(path, body) {
  if (busy || !openId) return
  busy = true
  $('#d-err').textContent = ''
  for (const b of ['#d-first', '#d-run', '#d-approve', '#d-reject']) $(b).disabled = true
  try {
    const r = await api.req(`/api/leads/${openId}/${path}`, { method: 'POST', body: body || {} })
    if (path === 'approve') $('#d-err').innerHTML = `<span class="ok">${r.delivery_status === 'simulated' ? 'Saved to the Outbox (simulated send, nothing was emailed).' : 'Email ' + esc(r.delivery_status) + '.'}</span>`
  } catch (err) {
    $('#d-err').textContent = err.message
  } finally {
    busy = false
    await renderLead(true)
    await refresh()
  }
}
$('#d-first').onclick = () => act('run', { fresh: false })
$('#d-run').onclick = () => act('run', { fresh: true, instructions: $('#d-instr').value })
$('#d-approve').onclick = () => act('approve', { proposal: $('#d-proposal').value })
$('#d-reject').onclick = () => confirm('Reject this lead? It will stay in the history but can\'t be sent.') && act('reject')
$('#d-close').onclick = () => $('#drawer').close()
$('#drawer').onclose = () => { if ($('#drawer').open) return; clearTimeout(poll); openId = null; history.replaceState(null, '', location.pathname); document.querySelector(`[data-id]`)?.focus() }
let vt
$('#d-proposal').oninput = () => {
  clearTimeout(vt)
  vt = setTimeout(async () => {
    const r = await api.req(`/api/leads/${openId}/validate`, { method: 'POST', body: { proposal: $('#d-proposal').value } }).catch(() => null)
    if (r) $('#d-issues').innerHTML = r.issues.map((i) => `<p class="${i.severity === 'critical' ? 'crit' : 'warn'}">${i.severity === 'critical' ? 'Blocking' : 'Suggestion'}: ${esc(i.message)}</p>`).join('') || '<p class="ok">All checks pass.</p>'
  }, 500)
}

// ---------- add lead ----------
$('#new-lead').onclick = () => $('#add-dialog').showModal()
$('#add-dialog').onclose = async () => {
  if ($('#add-dialog').returnValue !== 'ok') return
  const f = $('#add-form')
  try {
    const lead = await api.req('/api/leads', { method: 'POST', body: Object.fromEntries(new FormData(f)) })
    f.reset()
    await refresh()
    await openLead(lead.id)
    if (lead.status === 'new') act('run', { fresh: false })
  } catch (e) { alert(e.message) }
}

// ---------- automations ----------
async function loadAutomation() {
  const a = await api.req('/api/automation')
  const f = $('#auto-form')
  f.enabled.checked = a.follow_up_enabled
  f.days.value = a.follow_up_days
  const w = a.webhook
  $('#webhook-state').innerHTML = a.is_demo ? '<p class="notice">Webhooks are disabled in the shared demo workspace. Create your own workspace to use them.</p>'
    : `<p>${w.configured ? `Token active: <code>${esc(w.hint)}</code> (created ${new Date(w.rotated).toLocaleString()})` : 'No token yet: webhooks are off until you generate one.'}</p>`
  $('#rotate').disabled = $('#revoke').disabled = a.is_demo
  $('#scheduled').innerHTML = a.scheduled.map((t) => `<tr><td>${esc(t.lead)}</td><td>${new Date(t.due).toLocaleString()}</td><td>${esc(t.status)}</td><td>${esc(t.note)}</td>
    <td>${t.status === 'scheduled' ? `<button class="link danger" data-cancel="${t.lead_id}">Cancel</button>` : ''}</td></tr>`).join('') || '<tr><td colspan="5" class="empty">No follow-ups yet. Approve a proposal to schedule one.</td></tr>'
  const c = await api.req('/api/connect')
  $('#webhook').textContent = `curl -X POST "${c.webhook_url}" \\\n  -H "Authorization: Bearer $AGENTDESK_WEBHOOK_TOKEN" \\\n  -H "Content-Type: application/json" \\\n  -d '{"name":"Ana","email":"ana@example.com","message":"Need a landing page, budget $800"}'`
}
$('#scheduled').onclick = async (e) => {
  const id = e.target.dataset.cancel
  if (!id) return
  await api.req(`/api/leads/${id}/cancel-follow-up`, { method: 'POST' })
  loadAutomation(); loadStats()
}
$('#auto-form').onsubmit = async (e) => {
  e.preventDefault()
  try {
    await api.req('/api/automation', { method: 'PUT', body: { follow_up_enabled: e.target.enabled.checked, follow_up_days: Number(e.target.days.value) } })
    $('#auto-msg').textContent = 'Saved.'
  } catch (err) { $('#auto-msg').textContent = err.message }
}
$('#rotate').onclick = async () => {
  if (!confirm('Generate a new webhook token? The current one stops working immediately.')) return
  const r = await api.req('/api/webhook/rotate', { method: 'POST' })
  $('#token').textContent = r.token
  $('#token-box').hidden = false
  loadAutomation()
}
$('#revoke').onclick = async () => {
  if (!confirm('Revoke the webhook token? Incoming webhooks will be rejected.')) return
  await api.req('/api/webhook', { method: 'DELETE' })
  $('#token-box').hidden = true
  loadAutomation()
}
$('#fast-forward').onclick = async (e) => {
  e.target.disabled = true
  try {
    const r = await api.req('/api/automation/simulate?days_ahead=4', { method: 'POST' })
    $('#ff-msg').textContent = r.sent || r.skipped
      ? `Simulation: ${r.sent} follow-up(s) saved to the Outbox${r.skipped ? `, ${r.skipped} skipped (lead no longer in "Sent")` : ''}.`
      : 'No follow-ups were due in the next 4 days. Approve a proposal first.'
  } finally { e.target.disabled = false; refresh(); loadAutomation() }
}

// ---------- outbox / mcp / model ----------
async function loadOutbox() {
  const rows = await api.req('/api/outbox')
  $('#outbox-note').textContent = me?.is_demo ? 'Demo workspace: recipient addresses are masked and every message is simulated (saved here, never emailed).'
    : 'Messages marked "simulated" were saved here only. Real delivery needs SMTP settings on the server.'
  $('#outbox').innerHTML = rows.map((m) => `<details class="mail"><summary><span class="tag ${m.kind}">${m.kind.replace('_', '-')}</span><b>${esc(m.subject)}</b><span>to ${esc(m.to)}</span>
    <span class="status ${m.delivery_status}">${m.delivery_status === 'simulated' ? 'Simulated, not emailed' : esc(m.delivery_status)}</span><time>${new Date(m.created).toLocaleString()}</time></summary>
    <div class="preview">${renderAnswer(m.body)}</div></details>`).join('') || '<p class="muted">Nothing yet. Approve a proposal to see it here.</p>'
}
async function loadConnect() { $('#mcp-url').textContent = (await api.req('/api/connect')).mcp }
async function loadModel() {
  const m = await api.req('/api/model')
  $('#model-deploy').textContent = m.deployment
  if (!m.available) return ($('#model').innerHTML = '<p class="muted">No training report found.</p>')
  const t = m.train
  $('#model-note').textContent = `LoRA (r=${t.lora_r}) fine-tune of ${t.base} on ${t.examples} synthetic leads, ${t.epochs} epochs, about ${t.compute_minutes_estimate} min of laptop-CPU compute, final loss ${t.final_loss}. Tested on ${m.test_examples} leads with phrasings held out of training. "Scope" is project size, not the client's business size.`
  const metrics = ['exact_match', 'service', 'size', 'priority', 'spam', 'valid_json']
  let html = `<h2 class="h3">Original evaluation</h2><div class="bars">${metrics.map((k) => `<div class="metric"><h4>${k === 'size' ? 'scope' : k.replace('_', ' ')}</h4>${m.results.map((r, i) =>
    `<div class="bar-row"><span>${esc(r.name)}</span><div class="bar"><i class="c${i}" style="--w:${r[k] * 100}%"></i></div><b>${Math.round(r[k] * 100)}%</b></div>`).join('')}</div>`).join('')}</div>`
  if (m.v2) {
    html += `<h2 class="h3">Corrected evaluation (v2)</h2><p class="small">${esc(m.v2.method.split('\n')[2] || '')} The prompt-only baseline originally scored 0% because the model echoed the schema and was cut off at 48 tokens; v2 gives it a fair few-shot prompt and separates format failures from wrong labels.</p>
      <table class="table"><thead><tr><th>System</th><th>Valid JSON</th><th>Exact match</th><th>Exact (valid only)</th><th>Service F1</th><th>Scope F1</th><th>Priority F1</th><th>Spam F1</th></tr></thead><tbody>
      ${m.v2.results.map((r) => `<tr><td>${esc(r.name)}</td><td>${Math.round(r.valid_json * 100)}%</td><td>${Math.round(r.exact_match * 100)}%</td><td>${r.exact_match_on_valid == null ? '—' : Math.round(r.exact_match_on_valid * 100) + '%'}</td>
        ${['service', 'size', 'priority', 'spam'].map((f) => `<td>${r.fields[f].macro.f1.toFixed(2)}</td>`).join('')}</tr>`).join('')}</tbody></table>`
  }
  $('#model').innerHTML = html + `<p class="small">${esc(m.note || '')}</p>`
}

async function refresh() { await Promise.all([loadBoard(), loadStats()]) }

async function start() {
  try {
    me = await api.req('/api/me')
    me.email_delivery = (await api.req('/api/health')).email_delivery
    await refresh()
  } catch (e) {
    if (e.status === 401) return (($('#auth').hidden = false), ($('#shell').hidden = true))
    throw e
  }
  $('#ws-name').textContent = me.name + (me.is_demo ? ' · shared demo' : '')
  $('#auth').hidden = true
  $('#shell').hidden = false
  setInterval(() => !document.hidden && refresh().catch(() => {}), 6000)
  const m = location.hash.match(/lead-(\d+)/)
  if (m) openLead(+m[1])
}
api.authed ? start() : ($('#auth').hidden = false)
