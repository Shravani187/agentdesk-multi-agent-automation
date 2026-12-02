// Fetch wrapper shared by the landing page, dashboard and widget.
export function createApi(base = '') {
  let token = localStorage.getItem('agentdesk_token') || ''
  async function req(path, { method = 'GET', body, form } = {}) {
    const headers = token ? { Authorization: `Bearer ${token}` } : {}
    if (body) headers['Content-Type'] = 'application/json'
    let res
    try {
      res = await fetch(base + path, { method, headers, body: form || (body && JSON.stringify(body)) })
    } catch {
      throw new Error('Network error. Check your connection and try again.')
    }
    const data = await res.json().catch(() => ({}))
    if (!res.ok) {
      const d = data.detail
      const msg = Array.isArray(d) ? d.map((x) => x.msg).join(', ')
        : d && typeof d === 'object' ? [d.message, ...(d.issues || []).map((i) => i.message)].filter(Boolean).join(' ')
        : d || `Request failed (${res.status})`
      throw Object.assign(new Error(msg), { status: res.status, issues: d?.issues })
    }
    return data
  }
  return {
    req,
    setToken(t) {
      token = t || ''
      t ? localStorage.setItem('agentdesk_token', t) : localStorage.removeItem('agentdesk_token')
    },
    get authed() {
      return Boolean(token)
    },
  }
}
