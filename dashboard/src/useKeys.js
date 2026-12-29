import { useCallback, useState } from 'react'

const STORAGE = 'openshorts.keys'
const EMPTY = { gemini: '', fal: '', elevenlabs: '', uploadPost: '', uploadUser: '' }

/** Keys for the optional services. They stay in this browser and travel only with the request that needs them. */
export function useKeys() {
  const [keys, setKeys] = useState(() => {
    try {
      return { ...EMPTY, ...JSON.parse(localStorage.getItem(STORAGE)) }
    } catch {
      return EMPTY
    }
  })
  const setKey = useCallback((name, value) => {
    setKeys((current) => {
      const next = { ...current, [name]: value.trim() }
      localStorage.setItem(STORAGE, JSON.stringify(next))
      return next
    })
  }, [])
  return { keys, setKey }
}
