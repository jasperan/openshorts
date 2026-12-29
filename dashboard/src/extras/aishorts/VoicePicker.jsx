import { useEffect, useMemo, useRef, useState } from 'react'
import { Play, Square } from 'lucide-react'
import { api } from '../../config'
import { Problem, Working } from '../parts'

const ACCENTS = { en: /american|british|australian|irish/i, es: /spanish|latin|mexican|castilian|peninsular/i }

export default function VoicePicker({ apiKey, language, gender, value, onChange }) {
  const [voices, setVoices] = useState(null)
  const [error, setError] = useState('')
  const [playing, setPlaying] = useState('')
  const audio = useRef(null)

  useEffect(() => {
    const abort = new AbortController()
    setError('')
    setVoices(null)
    api('/api/saasshorts/voices', { headers: { 'X-ElevenLabs-Key': apiKey }, signal: abort.signal }).then(
      (data) => setVoices(data.voices),
      (e) => { if (e.name !== 'AbortError') { setVoices([]); setError(e.message) } },
    )
    return () => abort.abort()
  }, [apiKey])
  useEffect(() => () => audio.current?.pause(), [])

  // The best matches come first. Every voice stays available.
  const sorted = useMemo(() => {
    const rank = (voice) => (gender === 'any' || voice.labels.gender === gender ? 0 : 2) + (ACCENTS[language].test(voice.labels.accent || '') || voice.labels.language === language ? 0 : 1)
    return [...(voices || [])].sort((a, b) => rank(a) - rank(b))
  }, [voices, gender, language])

  const listen = (voice) => {
    audio.current?.pause()
    if (playing === voice.voice_id) return setPlaying('')
    audio.current = new Audio(voice.preview_url)
    audio.current.onended = () => setPlaying('')
    audio.current.play().then(() => setPlaying(voice.voice_id), () => setError('The sample could not be played.'))
    return undefined
  }

  if (!voices) return <Working>Loading the voices in your ElevenLabs account</Working>
  return (
    <div className="space-y-2">
      <Problem>{error}</Problem>
      {!sorted.length && !error && <p className="text-[13px] text-ink2">Your ElevenLabs account has no voices yet. Add one from their Voice Library, then come back.</p>}
      <ul className="max-h-[280px] overflow-y-auto divide-y divide-line scroll-thin">
        {sorted.map((voice) => (
          <li key={voice.voice_id} className="flex items-center gap-2">
            <label className="flex-1 min-w-0 flex items-center gap-3 py-2.5 pl-1 cursor-pointer">
              <input type="radio" name="voice" checked={value === voice.voice_id} onChange={() => onChange(voice.voice_id)} className="w-4 h-4 shrink-0 accent-marker" />
              <span className="min-w-0">
                <span className="block text-[14px] truncate">{voice.name}</span>
                <span className="block text-[12px] text-ink3 truncate">{[voice.labels.gender, voice.labels.age, voice.labels.accent].filter(Boolean).join(', ').replaceAll('_', ' ')}</span>
              </span>
            </label>
            {voice.preview_url && (
              <button type="button" onClick={() => listen(voice)} aria-label={`${playing === voice.voice_id ? 'Stop' : 'Listen to'} ${voice.name}`} className="p-2.5 text-ink2 hover:text-ink">
                {playing === voice.voice_id ? <Square size={14} /> : <Play size={14} />}
              </button>
            )}
          </li>
        ))}
      </ul>
    </div>
  )
}
