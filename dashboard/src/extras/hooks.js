import { useEffect, useState } from 'react'
import { api } from '../config'

/** Which keys the server has itself, and whether it has a public gallery. */
export function useServer() {
  const [server, setServer] = useState({ keys: {}, gallery: false })
  useEffect(() => {
    api('/api/extras').then(setServer, () => {})
  }, [])
  return server
}

/** The Upload-Post profiles behind a key. `profiles` is null while they load. */
export function useProfiles(key) {
  const [state, setState] = useState({ profiles: null, error: '' })
  useEffect(() => {
    if (!key) return undefined
    const abort = new AbortController()
    setState({ profiles: null, error: '' })
    api('/api/social/user', { headers: { 'X-Upload-Post-Key': key }, signal: abort.signal }).then(
      ({ profiles }) => setState({ profiles, error: '' }),
      (e) => e.name !== 'AbortError' && setState({ profiles: [], error: e.message }),
    )
    return () => abort.abort()
  }, [key])
  return state
}

/** Run one request at a time. `busy` names the one that runs, `error` is what the server said. */
export function useTask() {
  const [state, setState] = useState({ busy: '', error: '' })
  const run = async (name, work) => {
    setState({ busy: name, error: '' })
    try {
      await work()
      setState({ busy: '', error: '' })
    } catch (e) {
      setState({ busy: '', error: e.message })
    }
  }
  return { ...state, run }
}
