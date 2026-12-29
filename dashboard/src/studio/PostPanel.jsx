import { useEffect, useState } from 'react'
import { Copy, Download, Trash2 } from 'lucide-react'
import { api, getApiUrl } from '../config'
import { DelayedField } from './LookPanel'
import { Check } from './Home'

const PLATFORMS = [['tiktok', 'TikTok'], ['instagram', 'Instagram Reels'], ['youtube', 'YouTube Shorts']]

export default function PostPanel({ clip, projectId, keys, onChange, onDelete }) {
  const [copied, setCopied] = useState(false)
  const text = [clip.title, clip.description, clip.hashtags.map((t) => `#${t}`).join(' ')].filter(Boolean).join('\n\n')
  const copy = async () => {
    await navigator.clipboard.writeText(text)
    setCopied(true)
    setTimeout(() => setCopied(false), 1500)
  }
  return (
    <div className="p-4 space-y-5">
      <DelayedField label="Title" value={clip.title} maxLength={200} onSave={(title) => onChange({ title })} />
      <DelayedField label="Description" value={clip.description} rows={4} maxLength={5000} onSave={(description) => onChange({ description })} />
      <DelayedField
        label="Hashtags" value={clip.hashtags.map((t) => `#${t}`).join(' ')}
        onSave={(value) => onChange({ hashtags: value.split(/[\s,]+/).map((t) => t.replace(/^#+/, '')).filter(Boolean).slice(0, 30) })}
      />
      <div className="flex flex-wrap gap-2">
        <button onClick={copy} className="btn-quiet h-9"><Copy size={14} /> {copied ? 'Copied' : 'Copy text'}</button>
        {clip.urls.subtitles && <a href={`${getApiUrl(clip.urls.subtitles)}?download=${encodeURIComponent(clip.title || 'clip')}`} className="btn-quiet h-9"><Download size={14} /> Subtitles (.srt)</a>}
      </div>
      <Publish clip={clip} projectId={projectId} keys={keys} />
      <div className="pt-4 border-t border-line">
        <button onClick={onDelete} className="flex items-center gap-2 text-[13px] text-ink2 hover:text-negative"><Trash2 size={14} /> Delete this clip</button>
      </div>
    </div>
  )
}

function Publish({ clip, projectId, keys }) {
  const [profiles, setProfiles] = useState(null)
  const [user, setUser] = useState(keys.uploadUser)
  const [platforms, setPlatforms] = useState([])
  const [when, setWhen] = useState('')
  const [state, setState] = useState({})

  useEffect(() => {
    if (!keys.uploadPost) return
    api('/api/social/user', { headers: { 'X-Upload-Post-Key': keys.uploadPost } }).then(
      ({ profiles: found }) => {
        setProfiles(found)
        const chosen = found.find((p) => p.username === keys.uploadUser) || found[0]
        if (chosen) { setUser(chosen.username); setPlatforms(chosen.connected) }
      },
      (e) => setState({ error: e.message }),
    )
  }, [keys.uploadPost, keys.uploadUser])

  if (!keys.uploadPost) {
    return <p className="pt-4 border-t border-line text-[13px] text-ink3 leading-relaxed">To publish from here, add an Upload-Post key in <a href="#/settings" className="underline text-ink2">Settings</a>. Without one, download the clip and copy the text.</p>
  }

  const connected = profiles?.find((p) => p.username === user)?.connected || []
  const send = async () => {
    setState({ busy: true })
    try {
      await api(`/api/projects/${projectId}/clips/${clip.id}/publish`, {
        method: 'POST',
        headers: { 'X-Upload-Post-Key': keys.uploadPost },
        json: {
          user, platforms, title: clip.title, description: [clip.description, clip.hashtags.map((t) => `#${t}`).join(' ')].filter(Boolean).join('\n\n'),
          scheduled: when ? new Date(when).toISOString() : null, timezone: Intl.DateTimeFormat().resolvedOptions().timeZone,
        },
      })
      setState({ done: when ? 'Scheduled.' : 'Sent. The platforms take a few minutes to show it.' })
    } catch (e) {
      setState({ error: e.message })
    }
  }

  return (
    <div className="pt-4 border-t border-line space-y-3">
      <h3 className="text-[14px] font-medium">Publish</h3>
      {profiles?.length > 1 && (
        <select value={user} onChange={(e) => { setUser(e.target.value); setPlatforms(profiles.find((p) => p.username === e.target.value).connected) }} aria-label="Profile" className="input-field h-10">
          {profiles.map((p) => <option key={p.username}>{p.username}</option>)}
        </select>
      )}
      {PLATFORMS.filter(([id]) => connected.includes(id)).map(([id, label]) => (
        <Check key={id} label={label} checked={platforms.includes(id)} onChange={(on) => setPlatforms((list) => (on ? [...list, id] : list.filter((p) => p !== id)))} />
      ))}
      {profiles && !connected.length && <p className="text-[13px] text-ink3">This profile has no connected accounts. Connect them on Upload-Post.</p>}
      <label className="block">
        <span className="field-label">When</span>
        <input type="datetime-local" value={when} onChange={(e) => setWhen(e.target.value)} className="input-field h-10" />
        <span className="block mt-1.5 text-[12px] text-ink3">Empty means now.</span>
      </label>
      <button onClick={send} disabled={!platforms.length || state.busy || clip.state !== 'ready'} className="btn-primary w-full">{state.busy ? 'Sending' : when ? 'Schedule' : 'Publish now'}</button>
      {state.done && <p role="status" className="text-[13px] text-positive">{state.done}</p>}
      {state.error && <p role="alert" className="text-[13px] text-negative">{state.error}</p>}
    </div>
  )
}
