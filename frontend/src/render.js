// Safe rendering of assistant replies: escape HTML first, then add a tiny subset of formatting.
export const escapeHtml = (s) =>
  String(s).replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' })[c])

export function renderAnswer(text) {
  const lines = escapeHtml(text).split('\n')
  const out = []
  let list = false
  for (const raw of lines) {
    const line = raw.replace(/\*\*(.+?)\*\*/g, '<strong>$1</strong>').replace(/\[(\d{1,2})\]/g, '<sup class="cite" data-n="$1">$1</sup>')
    const item = line.match(/^\s*[-*•]\s+(.*)/)
    if (item) {
      if (!list) out.push('<ul>'), (list = true)
      out.push(`<li>${item[1]}</li>`)
      continue
    }
    if (list) out.push('</ul>'), (list = false)
    const h = line.match(/^(#{1,4})\s+(.*)/)
    if (h) out.push(`<h4>${h[2]}</h4>`)
    else if (line.trim()) out.push(`<p>${line}</p>`)
  }
  if (list) out.push('</ul>')
  return out.join('')
}

export const citedNumbers = (text) => [...new Set([...String(text).matchAll(/\[(\d{1,2})\]/g)].map((m) => Number(m[1])))]
