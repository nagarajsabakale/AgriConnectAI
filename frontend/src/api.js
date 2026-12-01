const API_BASE = (import.meta.env.VITE_API_BASE_URL || 'http://127.0.0.1:5000/api').replace(/\/+$/, '')

export function mediaUrl(path) {
  if (!path) return ''
  if (/^https?:\/\//i.test(path)) return path
  return new URL(path, `${API_BASE}/`).toString()
}

export async function apiRequest(path, { token, body, signal, method } = {}) {
  const headers = { Accept: 'application/json' }
  let requestBody = body
  if (token) headers.Authorization = `Bearer ${token}`
  if (body && !(body instanceof FormData)) {
    headers['Content-Type'] = 'application/json'
    requestBody = JSON.stringify(body)
  }

  let response
  try {
    response = await fetch(`${API_BASE}${path}`, {
      method: method || (body ? 'POST' : 'GET'),
      headers,
      body: requestBody,
      signal,
    })
  } catch (error) {
    if (error.name === 'AbortError') throw error
    throw new Error('Cannot reach AgriConnect. Check that the Flask API is running.')
  }

  const payload = await response.json().catch(() => ({}))
  if (!response.ok) {
    const error = new Error(payload.message || `Request failed (${response.status}).`)
    error.status = response.status
    error.data = payload.data
    throw error
  }
  return payload.data
}

export function uploadRequest(path, { token, body, onProgress, signal } = {}) {
  return new Promise((resolve, reject) => {
    const xhr = new XMLHttpRequest()
    xhr.open('POST', `${API_BASE}${path}`)
    xhr.setRequestHeader('Accept', 'application/json')
    if (token) xhr.setRequestHeader('Authorization', `Bearer ${token}`)
    xhr.upload.addEventListener('progress', event => {
      if (event.lengthComputable && onProgress) onProgress(Math.round((event.loaded / event.total) * 100))
    })
    xhr.addEventListener('load', () => {
      let payload = {}
      try { payload = JSON.parse(xhr.responseText || '{}') } catch { /* Use the standard status message below. */ }
      if (xhr.status < 200 || xhr.status >= 300) {
        const error = new Error(payload.message || `Request failed (${xhr.status}).`)
        error.status = xhr.status
        error.data = payload.data
        reject(error)
        return
      }
      resolve(payload.data)
    })
    xhr.addEventListener('error', () => reject(new Error('Cannot reach AgriConnect. Check that the Flask API is running.')))
    xhr.addEventListener('abort', () => {
      const error = new Error('Upload cancelled.')
      error.name = 'AbortError'
      reject(error)
    })
    if (signal) {
      if (signal.aborted) { xhr.abort(); return }
      signal.addEventListener('abort', () => xhr.abort(), { once: true })
    }
    // The browser must set the multipart boundary itself.
    xhr.send(body)
  })
}

export { API_BASE }
