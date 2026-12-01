// Animated agent graph: nodes light up as the trace grows; data "packets" flow along each edge.
import gsap from 'gsap'

const NODES = [
  { id: 'Triage', x: 60, icon: '◎', sub: 'classify' },
  { id: 'Research', x: 200, icon: '⌕', sub: 'tools' },
  { id: 'Writer', x: 340, icon: '✎', sub: 'draft' },
  { id: 'Reviewer', x: 480, icon: '✓', sub: 'guardrails' },
  { id: 'You', x: 620, icon: '★', sub: 'approve' },
]
const reduced = matchMedia('(prefers-reduced-motion: reduce)').matches

export function createGraph(el) {
  el.innerHTML = `<svg viewBox="0 0 680 150" role="img" aria-label="Agent pipeline progress">
    <defs><linearGradient id="g" x1="0" x2="1"><stop offset="0" stop-color="#a78bfa"/><stop offset="1" stop-color="#38bdf8"/></linearGradient></defs>
    ${NODES.slice(0, -1).map((n, i) => `<path class="edge" data-i="${i}" d="M${n.x + 26} 60 L${NODES[i + 1].x - 26} 60"/><circle class="packet" data-i="${i}" r="4" cx="${n.x + 26}" cy="60"/>`).join('')}
    <path class="loop" d="M480 34 C470 -4 350 -4 340 34" />
    ${NODES.map((n) => `<g class="node" data-id="${n.id}" transform="translate(${n.x} 60)"><circle r="26"/><text class="ic" y="6">${n.icon}</text>
      <text class="lb" y="48">${n.id}</text><text class="sb" y="64">${n.sub}</text></g>`).join('')}
  </svg>`
  const nodes = Object.fromEntries([...el.querySelectorAll('.node')].map((g) => [g.dataset.id, g]))
  const tweens = []

  function update(trace = [], status = 'new') {
    tweens.forEach((t) => t.kill())
    tweens.length = 0
    const seen = new Set(trace.map((t) => t.agent))
    if (['sent', 'followed_up'].includes(status)) seen.add('You')
    const order = NODES.map((n) => n.id)
    const active = status === 'running' ? order[Math.min(order.indexOf([...trace].pop()?.agent ?? 'Triage') + 1, 3)] : status === 'awaiting_approval' ? 'You' : null
    for (const id of order) {
      nodes[id].classList.toggle('done', seen.has(id))
      nodes[id].classList.toggle('active', id === active)
      nodes[id].classList.toggle('stopped', status === 'spam' && id !== 'Triage')
    }
    el.querySelector('.loop').classList.toggle('on', trace.filter((t) => t.agent === 'Writer').length > 1)
    el.querySelectorAll('.edge').forEach((e, i) => e.classList.toggle('lit', seen.has(order[i + 1]) || order[i + 1] === active))
    if (reduced) return
    el.querySelectorAll('.packet').forEach((p, i) => {
      const lit = seen.has(order[i + 1]) || order[i + 1] === active
      gsap.set(p, { opacity: lit ? 1 : 0, attr: { cx: NODES[i].x + 26 } })
      if (lit) tweens.push(gsap.to(p, { attr: { cx: NODES[i + 1].x - 26 }, duration: 1.1, repeat: -1, ease: 'power1.inOut', delay: i * 0.25 }))
    })
    if (active) tweens.push(gsap.fromTo(nodes[active].querySelector('circle'), { attr: { r: 26 } }, { attr: { r: 30 }, duration: 0.7, yoyo: true, repeat: -1, ease: 'sine.inOut' }))
  }
  return { update }
}
