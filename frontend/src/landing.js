import gsap from 'gsap'
import { ScrollTrigger } from 'gsap/ScrollTrigger'
import { createApi } from './api.js'
import { createGraph } from './graph.js'
import './styles/landing.scss'

gsap.registerPlugin(ScrollTrigger)
const reduced = matchMedia('(prefers-reduced-motion: reduce)').matches
const api = createApi()

// Hero: loop the agent graph through a full run so visitors see the workflow before reading about it
const graph = createGraph(document.getElementById('hero-graph'))
const steps = [['new', []], ['running', ['Triage']], ['running', ['Triage', 'Research']], ['running', ['Triage', 'Research', 'Writer']],
  ['awaiting_approval', ['Triage', 'Research', 'Writer', 'Reviewer']], ['sent', ['Triage', 'Research', 'Writer', 'Reviewer']]]
let i = 0
const tick = () => { const [status, agents] = steps[i++ % steps.length]; graph.update(agents.map((agent) => ({ agent })), status) }
tick()
if (!reduced) setInterval(tick, 1400)

if (!reduced) {
  gsap.from('.hero-copy > *', { y: 30, opacity: 0, duration: 0.9, stagger: 0.12, ease: 'power3.out' })
  gsap.from('.hero-graph', { scale: 0.9, opacity: 0, duration: 1.2, ease: 'power3.out', delay: 0.3 })
  gsap.utils.toArray('.reveal').forEach((el) => gsap.from(el, { y: 40, opacity: 0, duration: 0.8, scrollTrigger: { trigger: el, start: 'top 85%' } }))
}

const form = document.getElementById('lead-form')
form.onsubmit = async (e) => {
  e.preventDefault()
  const msg = form.querySelector('.form-msg')
  const btn = form.querySelector('button')
  btn.disabled = true
  try {
    const body = Object.fromEntries(new FormData(form))
    const r = await api.req('/api/leads/public', { method: 'POST', body })
    form.reset()
    msg.className = 'form-msg full ok'
    msg.innerHTML = `Thanks! Lead #${r.id} is with the agents. <a href="/app.html#lead-${r.id}">Watch them work in the dashboard →</a>`
  } catch (err) {
    msg.className = 'form-msg full err'
    msg.textContent = err.message
  } finally {
    btn.disabled = false
  }
}
