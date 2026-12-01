import { describe, expect, it } from 'vitest'
import { citedNumbers, escapeHtml, renderAnswer } from './render.js'

describe('renderAnswer', () => {
  it('escapes HTML so model output cannot inject markup', () => {
    expect(renderAnswer('<img src=x onerror=alert(1)>')).toBe('<p>&lt;img src=x onerror=alert(1)&gt;</p>')
    expect(escapeHtml(`"'&`)).toBe('&quot;&#39;&amp;')
  })

  it('turns citations, bold and bullet lists into markup', () => {
    const html = renderAnswer('Prices:\n- **Whitening** ₹14,000 [1]\n- Kit ₹8,000 [2]')
    expect(html).toContain('<ul><li><strong>Whitening</strong> ₹14,000 <sup class="cite" data-n="1">1</sup></li>')
    expect(html.endsWith('</ul>')).toBe(true)
  })

  it('lists unique cited passage numbers', () => {
    expect(citedNumbers('a [1] b [3][1]')).toEqual([1, 3])
  })
})
