export const EXPECTED_API_VERSION = 1

const tokenFromUrl = new URLSearchParams(window.location.search).get('token')
if (tokenFromUrl) sessionStorage.setItem('keyRouterToolToken', tokenFromUrl)
export const TOOL_TOKEN = tokenFromUrl || sessionStorage.getItem('keyRouterToolToken') || ''

export async function api(path, options = {}) {
  const { method = 'GET', body } = options
  const res = await fetch(path, {
    method,
    headers: {
      ...(body === undefined ? {} : { 'Content-Type': 'application/json' }),
      ...(TOOL_TOKEN ? { 'X-Tool-Token': TOOL_TOKEN } : {}),
    },
    body: body === undefined ? undefined : JSON.stringify(body),
  })
  const data = await res.json().catch(() => ({}))
  if (!res.ok) {
    const detail = data.detail
    const error = new Error(
      typeof detail === 'string'
        ? detail
        : detail
          ? JSON.stringify(detail)
          : `Request failed (${res.status})`,
    )
    error.candidates = data.candidates || []
    error.status = res.status
    throw error
  }
  return data
}

export function terminalUrl(session = 'main') {
  const protocol = window.location.protocol === 'https:' ? 'wss:' : 'ws:'
  const params = new URLSearchParams({ session })
  if (TOOL_TOKEN) params.set('token', TOOL_TOKEN)
  return `${protocol}//${window.location.host}/ws/terminal?${params.toString()}`
}

export function googleDocUrl(id) {
  return `https://docs.google.com/document/d/${id}/edit`
}

export function drivePreviewUrl(id) {
  return `https://drive.google.com/file/d/${id}/preview`
}
