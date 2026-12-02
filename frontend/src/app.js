import gsap from 'gsap'
import { Flip } from 'gsap/Flip'
import { createApi } from './api.js'
import { createGraph } from './graph.js'
import { escapeHtml } from './render.js'
import './styles/app.scss'

gsap.registerPlugin(Flip)
const api = createApi()
const $ = (s) => document.querySelector(s)
const money = (n) => (n == null ? '—' : `$${Number(n).toLocaleString()}`)
const COLUMNS = [
  ['new', 'New'], ['running', 'Agents working'], ['awaiting_approval', 'Needs your approval'],
  ['sent', 'Sent'], ['followed_up', 'Followed up'], ['closed', 'Spam / rejected'],
]
const col = (s) => (['spam', 'rejected', 'error'].includes(s) ? 'closed' : s)
let openId = null
let poll = null
const graph = createGraph($('#graph'))

// ---------- auth ----------
$('#login').onsubmit = async (e) => {
  e.preventDefault()
  try {
    const r = await api.req('/api/auth/login', { method: 'POST', body: { email: e.target.email.value, password: e.target.password.value } })
    api.setToken(r.token)
    start()
  } catch (err) { e.target.querySelector('.err').textContent = err.message }
}
$('#logout').onclick = () => { api.setToken(''); location.reload() }

// ---------- views ----------
function view(name) {
  document.querySelectorAll('[data-panel]').forEach((p) => (p.hidden = p.dataset.panel !== name))
  document.querySelectorAll('[data-view]').forEach((b) => (b.dataset.view === name ? b.setAttribute('aria-current', 'page') : b.removeAttribute('aria-current')))
  ;({ outbox: loadOutbox, model: loadModel, automations: loadConnect, mcp: loadConnect }[name] || (() => {}))()
}
document.querySelectorAll('[data-view]').forEach((b) => (b.onclick = () => view(b.dataset.view)))

async function loadStats() {
  const s = await api.req('/api/stats')
  const b = s.by_status
  $('#stats').innerHTML = [['Leads', s.total], ['Need approval', b.awaiting_approval || 0], ['Open pipeline', money(s.pipeline_value)], ['Follow-ups scheduled', s.follow_ups_scheduled]]
    .map(([k, v]) => `<div class="stat"><b>${v}</b><span>${k}</span></div>`).join('')
}

// ---------- board (GSAP Flip animates cards moving between columns) ----------
async function loadBoard() {
  const leads = await api.req('/api/leads')
  const board = $('#board')
  const state = Flip.getState(board.querySelectorAll('.lead'))
  board.innerHTML = COLUMNS.map(([key, label]) => {
    const items = leads.filter((l) => col(l.status) === key)
    return `<div class="col" data-col="${key}"><h3>${label} <span>${items.length}</span></h3>${items.map((l) => `
      <button class="lead ${l.status}" data-flip-id="l${l.id}" data-id="${l.id}">
        <b>${escapeHtml(l.company || l.name)}</b><span>${escapeHtml(l.triage ? l.triage.service.replace('_', ' ') : 'not triaged')}</span>
        <span class="row"><em class="pri ${l.triage?.priority || ''}">${l.triage?.priority || l.source}</em><i>${money(l.quote_total)}</i></span></button>`).join('') || '<p class="empty">—</p>'}</div>`
  }).join('')
  Flip.from(state, { duration: 0.6, ease: 'power2.inOut', absolute: true, onEnter: (els) => gsap.from(els, { opacity: 0, scale: 0.9, duration: 0.4 }) })
  return leads
}
$('#board').onclick = (e) => { const b = e.target.closest('.lead'); if (b) openLead(+b.dataset.id) }

// ---------- lead drawer ----------
async function openLead(id) {
  openId = id
  history.replaceState(null, '', `#lead-${id}`)
  if (!$('#drawer').open) $('#drawer').showModal()
  await renderLead()
}

async function renderLead() {
  const l = await api.req(`/api/leads/${openId}`)
  $('#d-status').textContent = l.status.replace('_', ' ')
  $('#d-title').textContent = l.company || l.name
  $('#d-sub').textContent = `${l.name} · ${l.email} · via ${l.source}`
  $('#d-msg').textContent = l.message
  const t = l.triage
  $('#d-chips').innerHTML = t ? [t.service.replace('_', ' '), t.size, `${t.priority} priority`, t.spam ? 'spam' : null, `model: ${t.backend}`].filter(Boolean)
    .map((c) => `<span class="chip">${escapeHtml(c)}</span>`).join('') : ''
  const q = l.quote
  $('#d-quote').innerHTML = q?.total ? `<div class="quote"><b>${money(q.total)}</b><span>${escapeHtml(q.name)} · ${q.days} days · deposit ${money(q.deposit)}</span></div>` : ''
  $('#d-trace').innerHTML = l.trace.map((s) => `<li><b>${escapeHtml(s.agent)}</b> ${escapeHtml(s.summary)}${s.ms ? ` <small>${s.ms} ms</small>` : ''}</li>`).join('') || '<li class="muted">The agents haven\'t run yet.</li>'
  const ta = $('#d-proposal')
  if (document.activeElement !== ta) ta.value = l.proposal
  $('#d-issues').innerHTML = (l.review?.issues || []).map((i) => `<p class="warn">Reviewer: ${escapeHtml(i)}</p>`).join('')
  $('#d-approve').disabled = l.status !== 'awaiting_approval'
  $('#d-run').disabled = l.status === 'running'
  graph.update(l.trace, l.status)
  clearTimeout(poll)
  if (l.status === 'running' || l.status === 'new' && l.trace.length === 0 && $('#drawer').dataset.waiting) poll = setTimeout(() => renderLead().then(refresh), 900)
}

async function act(path, body) {
  $('#d-err').textContent = ''
  try {
    await api.req(`/api/leads/${openId}/${path}`, { method: 'POST', body: body || {} })
    $('#drawer').dataset.waiting = path === 'run' ? '1' : ''
    await renderLead()
    await refresh()
  } catch (err) { $('#d-err').textContent = err.message }
}
$('#d-run').onclick = () => act('run')
$('#d-approve').onclick = () => act('approve', { proposal: $('#d-proposal').value })
$('#d-reject').onclick = () => act('reject')
$('#d-close').onclick = () => $('#drawer').close()
$('#drawer').onclose = () => { clearTimeout(poll); openId = null; history.replaceState(null, '', location.pathname) }

// ---------- add lead ----------
$('#new-lead').onclick = () => $('#add-dialog').showModal()
$('#add-dialog').onclose = async () => {
  if ($('#add-dialog').returnValue !== 'ok') return
  const f = $('#add-form')
  const lead = await api.req('/api/leads', { method: 'POST', body: Object.fromEntries(new FormData(f)) })
  f.reset()
  await refresh()
  await openLead(lead.id)
  act('run')
}

// ---------- other panels ----------
async function loadOutbox() {
  const rows = await api.req('/api/outbox')
  $('#outbox').innerHTML = rows.map((m) => `<details class="mail"><summary><span class="tag ${m.kind}">${m.kind.replace('_', '-')}</span><b>${escapeHtml(m.subject)}</b><span>to ${escapeHtml(m.to)}</span><time>${new Date(m.created).toLocaleString()}</time></summary><pre>${escapeHtml(m.body)}</pre></details>`).join('')
    || '<p class="muted">Nothing sent yet. Approve a proposal to see it here.</p>'
}
async function loadConnect() {
  const c = await api.req('/api/connect')
  $('#webhook').textContent = `curl -X POST "${c.webhook}" \\\n  -H "Content-Type: application/json" \\\n  -d '{"name":"Ana","email":"ana@example.com","message":"Need a landing page"}'`
  $('#mcp-url').textContent = c.mcp
}
$('#fast-forward').onclick = async () => {
  const r = await api.req('/api/automation/run?days_ahead=4', { method: 'POST' })
  $('#ff-msg').textContent = r.processed ? `Sent ${r.processed} follow-up(s). Check the Outbox.` : 'No follow-ups were due. Approve a proposal first.'
  refresh()
}
async function loadModel() {
  const m = await api.req('/api/model')
  if (!m.available) return ($('#model').innerHTML = '<p class="muted">No training report found.</p>')
  $('#model-note').textContent = `LoRA fine-tune of ${m.train.base} on ${m.train.examples} synthetic leads (${m.train.epochs} epochs, r=${m.train.lora_r}, about ${m.train.compute_minutes_estimate} min of laptop-CPU compute). Tested on ${m.test_examples} leads written with phrasings held out of training.`
  const metrics = ['exact_match', 'service', 'size', 'priority', 'spam', 'valid_json']
  $('#model').innerHTML = `<div class="bars">${metrics.map((k) => `<div class="metric"><h4>${k.replace('_', ' ')}</h4>${m.results.map((r, i) =>
    `<div class="bar-row"><span>${escapeHtml(r.name)}</span><div class="bar"><i class="c${i}" style="--w:${r[k] * 100}%"></i></div><b>${Math.round(r[k] * 100)}%</b></div>`).join('')}</div>`).join('')}</div>
    <p class="small">${escapeHtml(m.note)} Latency per lead: ${m.results.map((r) => `${escapeHtml(r.name)} ${r.ms_per_lead} ms`).join(' · ')}.</p>`
  gsap.from('#model .bar i', { width: 0, duration: 1, stagger: 0.03, ease: 'power3.out' })
}

async function refresh() {
  await Promise.all([loadBoard(), loadStats()])
}

async function start() {
  try {
    await refresh()
  } catch (e) {
    if (e.status === 401) return (($('#auth').hidden = false), ($('#shell').hidden = true))
    throw e
  }
  $('#auth').hidden = true
  $('#shell').hidden = false
  setInterval(() => !document.hidden && refresh().catch(() => {}), 5000)
  const m = location.hash.match(/lead-(\d+)/)
  if (m) { $('#drawer').dataset.waiting = '1'; openLead(+m[1]) }
}
api.authed ? start() : ($('#auth').hidden = false)
