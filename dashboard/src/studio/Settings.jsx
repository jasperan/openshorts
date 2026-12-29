import { useState } from 'react'
import { api } from '../config'

export default function Settings({ system, keys, setKey, onRefresh }) {
  return (
    <div className="flex-1 overflow-y-auto">
      <div className="max-w-2xl mx-auto px-4 sm:px-6 py-10 space-y-12">
        <section>
          <h1 className="text-[22px] font-semibold tracking-[-0.01em]">This computer</h1>
          {system && (
            <dl className="mt-4 divide-y divide-line border-y border-line">
              <Fact name="Video tools" ok={Boolean(system.ffmpeg)} value={system.ffmpeg ? `FFmpeg ${system.ffmpeg}` : 'FFmpeg is missing. Install it from ffmpeg.org, then restart.'} />
              <Fact name="Transcription" ok value={`Whisper ${system.whisper.model}, on the ${system.whisper.device}`} />
              <Fact name="Moment picker" ok={system.ollama.ready} value={<Ollama state={system.ollama} />} />
              <Fact name="Storage" ok={system.free_gb > 5} value={<>{system.free_gb.toFixed(0)} GB free. Videos stay in <code className="font-mono text-[12px] break-all">{system.home}</code>{system.retention_hours ? ` for ${system.retention_hours} hours.` : ' until you delete them.'}</>} />
            </dl>
          )}
          <button onClick={onRefresh} className="btn-quiet h-9 mt-4">Check again</button>
        </section>

        <section>
          <h2 className="text-[22px] font-semibold tracking-[-0.01em]">Keys for optional services</h2>
          <p className="mt-2 text-[14px] text-ink2 leading-relaxed max-w-[62ch]">
            Making clips needs none of these. They are kept as plain text in this browser and sent only with the request that uses them.
          </p>
          <div className="mt-6 space-y-7">
            <Key name="uploadPost" label="Upload-Post" use="Publish clips to TikTok, Instagram and YouTube." href="https://app.upload-post.com/api-keys" value={keys.uploadPost} onSave={setKey} />
            <Key name="gemini" label="Google Gemini" use="Scripts for AI Shorts, thumbnail images for YouTube." href="https://aistudio.google.com/app/apikey" value={keys.gemini} onSave={setKey} />
            <Key name="fal" label="fal.ai" use="Actors and video for AI Shorts. Billed per video." href="https://fal.ai/dashboard/keys" value={keys.fal} onSave={setKey} />
            <Key name="elevenlabs" label="ElevenLabs" use="The voice in AI Shorts." href="https://elevenlabs.io/app/settings/api-keys" value={keys.elevenlabs} onSave={setKey} />
          </div>
        </section>
      </div>
    </div>
  )
}

function Fact({ name, ok, value }) {
  return (
    <div className="py-3 grid sm:grid-cols-[150px_1fr] gap-x-4 gap-y-1 text-[14px]">
      <dt className="text-ink2">{name}</dt>
      <dd className={ok ? 'text-ink' : 'text-[#f0b45b]'}>{value}</dd>
    </div>
  )
}

function Ollama({ state }) {
  if (state.ready) return `${state.model} in Ollama`
  return (
    <span className="block space-y-2">
      <span className="block">{state.running ? 'The model is not downloaded, so simple rules pick the moments.' : `Ollama does not answer at ${state.host}, so simple rules pick the moments.`}</span>
      <span className="block text-ink2">
        {!state.running && <>Install it from <a href="https://ollama.com/download" target="_blank" rel="noreferrer" className="underline">ollama.com</a>, then run </>}
        {state.running && 'Run '}
        <code className="font-mono text-[12px] bg-raised px-1.5 py-0.5 rounded">ollama pull {state.model}</code>
      </span>
    </span>
  )
}

function Key({ name, label, use, href, value, onSave }) {
  const [text, setText] = useState(value)
  const [message, setMessage] = useState('')
  const save = async (event) => {
    event.preventDefault()
    onSave(name, text)
    setMessage(text ? 'Saved.' : 'Removed.')
    if (name === 'uploadPost' && text) {
      try {
        const { profiles } = await api('/api/social/user', { headers: { 'X-Upload-Post-Key': text.trim() } })
        setMessage(profiles.length ? `Connected. Profiles: ${profiles.map((p) => p.username).join(', ')}` : 'The key works, but it has no profiles yet.')
      } catch (e) {
        setMessage(e.message)
      }
    }
  }
  return (
    <form onSubmit={save}>
      <label htmlFor={`key-${name}`} className="text-[15px] font-medium">{label}</label>
      <p className="mt-0.5 mb-2 text-[13px] text-ink2">{use} <a href={href} target="_blank" rel="noreferrer" className="underline underline-offset-2">Get a key</a></p>
      <div className="flex gap-2">
        <input id={`key-${name}`} type="password" autoComplete="off" value={text} onChange={(e) => setText(e.target.value)} placeholder="Not set" className="input-field h-10" />
        <button disabled={text.trim() === value} className="btn-quiet">{value && !text ? 'Remove' : 'Save'}</button>
      </div>
      {message && <p role="status" className="mt-2 text-[13px] text-ink2">{message}</p>}
    </form>
  )
}
