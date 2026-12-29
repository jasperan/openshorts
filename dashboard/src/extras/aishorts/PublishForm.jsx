import { useEffect, useState } from 'react'
import { api } from '../../config'
import { useProfiles, useTask } from '../hooks'
import { AiLabelNote, Field, MissingKey, Problem, ProfileSelect, Working } from '../parts'

const PLATFORMS = [['tiktok', 'TikTok'], ['instagram', 'Instagram Reels'], ['youtube', 'YouTube Shorts']]

export default function PublishForm({ jobId, title, description, keys, onOpenSettings }) {
  const { profiles, error: loadError } = useProfiles(keys.uploadPost)
  const [user, setUser] = useState(keys.uploadUser)
  const [platforms, setPlatforms] = useState([])
  const [when, setWhen] = useState('')
  const [done, setDone] = useState('')
  const { busy, error, run } = useTask()
  const profile = profiles?.find((p) => p.username === user) || profiles?.[0]

  useEffect(() => {
    if (profile) setPlatforms(profile.connected)
  }, [profile])

  const send = (event) => {
    event.preventDefault()
    setDone('')
    run('send', async () => {
      await api('/api/saasshorts/post', {
        method: 'POST',
        headers: { 'X-Upload-Post-Key': keys.uploadPost },
        json: {
          job_id: jobId, user_id: profile.username, platforms, title, description,
          scheduled_date: when || null, timezone: Intl.DateTimeFormat().resolvedOptions().timeZone,
        },
      })
      setDone(when ? 'Scheduled.' : 'Sent. The platforms take a few minutes to show it.')
    })
  }

  return (
    <form onSubmit={send} className="border-t border-line pt-5 space-y-4">
      <h3 className="text-[15px] font-medium">Publish</h3>
      <AiLabelNote />
      {!keys.uploadPost && <MissingKey service="Upload-Post" use="Publishing from here" onOpenSettings={onOpenSettings} />}
      {keys.uploadPost && !profiles && <Working>Loading your profiles</Working>}
      <Problem>{loadError}</Problem>
      {profile && (
        <>
          {profiles.length > 1 && <ProfileSelect profiles={profiles} value={profile.username} onChange={setUser} />}
          <fieldset className="flex flex-wrap gap-x-5 gap-y-2">
            <legend className="field-label">Where</legend>
            {PLATFORMS.filter(([id]) => profile.connected.includes(id)).map(([id, label]) => (
              <label key={id} className="flex items-center gap-2.5 text-[14px] cursor-pointer">
                <input
                  type="checkbox" checked={platforms.includes(id)} className="w-4 h-4 accent-marker"
                  onChange={(e) => setPlatforms((list) => (e.target.checked ? [...list, id] : list.filter((p) => p !== id)))}
                />
                {label}
              </label>
            ))}
            {!profile.connected.length && <p className="text-[13px] text-ink2">This profile has no connected accounts. Connect them on Upload-Post.</p>}
          </fieldset>
          <Field label="When" type="datetime-local" value={when} onChange={(e) => setWhen(e.target.value)} help="Empty means now." />
          <button disabled={!platforms.length || Boolean(busy)} className="btn-primary">{when ? 'Schedule' : 'Publish now'}</button>
          {busy && <Working>Sending the video</Working>}
        </>
      )}
      {profiles?.length === 0 && !loadError && <p className="text-[13px] text-ink2">The key works, but it has no profiles yet. Make one on Upload-Post.</p>}
      <Problem>{error}</Problem>
      {done && <p role="status" className="text-[13px] text-positive">{done}</p>}
    </form>
  )
}
