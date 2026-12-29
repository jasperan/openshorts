// Set VITE_API_URL only when the web app is served from somewhere other than the OpenShorts server.
export const getApiUrl = (path) => (path.startsWith('http') ? path : `${import.meta.env.VITE_API_URL || ''}${path}`)

/** Call the API. Resolves to the body, rejects with the server's own message. */
export async function api(path, { method = 'GET', json, body, headers, signal } = {}) {
  let response
  try {
    response = await fetch(getApiUrl(path), {
      method,
      signal,
      headers: { ...(json ? { 'Content-Type': 'application/json' } : {}), ...headers },
      body: json ? JSON.stringify(json) : body,
    })
  } catch (error) {
    if (error.name === 'AbortError') throw error
    throw new Error('OpenShorts is not answering. Is it still running?', { cause: error })
  }
  const text = await response.text()
  let data = null
  try {
    data = text ? JSON.parse(text) : null
  } catch {
    data = null
  }
  if (response.ok) return data
  const detail = Array.isArray(data?.detail) ? data.detail.map((d) => `${d.loc?.at(-1)}: ${d.msg}`).join('. ') : data?.detail
  const error = new Error(detail || `The server answered ${response.status}`)
  error.status = response.status
  throw error
}

export const clock = (seconds) => {
  const total = Math.max(0, Math.round(seconds || 0))
  const h = Math.floor(total / 3600)
  const m = Math.floor((total % 3600) / 60)
  return `${h ? `${h}:${String(m).padStart(2, '0')}` : m}:${String(total % 60).padStart(2, '0')}`
}
