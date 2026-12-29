import { useEffect, useState } from 'react'
import { api, getApiUrl } from '../../config'
import { useProfiles } from '../hooks'
import { CopyButton, Field, MissingKey, Problem, ProfileSelect, Working } from '../parts'

const LONGEST = 5000

export default function PublishStep({ work, update, keys, busy, error, run, onOpenSettings }) {
  const describe = () =>
    run('describe', async () => {
      const { description } = await api('/api/thumbnail/describe', { method: 'POST', json: { session_id: work.session, title: work.title } })
      update({ description })
    })
  return (
    <div className="grid md:grid-cols-[1fr_320px] gap-5 items-start">
      <section className="panel p-4 sm:p-5 space-y-4 min-w-0">
        <Field label="Title" maxLength={100} value={work.title} onChange={(e) => update({ title: e.target.value })} />
        <Field label="Description" rows={16} maxLength={LONGEST} value={work.description} onChange={(e) => update({ description: e.target.value })} help={`${work.description.length} of ${LONGEST} characters`} />
        <div className="flex flex-wrap items-center gap-2">
          {work.hasVideo && (
            <button type="button" onClick={describe} disabled={Boolean(busy) || !work.title.trim()} className="btn-quiet h-9">{work.description ? 'Write it again' : 'Write it with chapters'}</button>
          )}
          <CopyButton text={`${work.title}\n\n${work.description}`}>Copy text</CopyButton>
          {busy === 'describe' && <Working>Writing the description</Working>}
        </div>
        <Problem>{error}</Problem>
      </section>
      <section className="panel p-4 sm:p-5 space-y-4">
        <h2 className="text-[15px] font-medium">Publish on YouTube</h2>
        {work.thumbnail && <img src={getApiUrl(work.thumbnail)} alt="The chosen thumbnail" className="w-full aspect-video object-cover rounded-lg" />}
        {!work.hasVideo ? (
          <p className="text-[13px] text-ink2">There is no video in this project. Copy the text and upload the thumbnail on YouTube yourself.</p>
        ) : keys.uploadPost ? (
          <Publish work={work} keys={keys} disabled={Boolean(busy)} />
        ) : (
          <MissingKey service="Upload-Post" use="Publishing from here" onOpenSettings={onOpenSettings} />
        )}
      </section>
    </div>
  )
}

function Publish({ work, keys, disabled }) {
  const { profiles, error: loadError } = useProfiles(keys.uploadPost)
  const [user, setUser] = useState(keys.uploadUser)
  const [state, setState] = useState({ status: '', id: '', error: '' })
  const profile = profiles?.find((p) => p.username === user) || profiles?.[0]

  useEffect(() => {
    if (!state.id || state.status !== 'uploading') return undefined
    const timer = setInterval(async () => {
      try {
        const next = await api(`/api/thumbnail/publish/status/${state.id}`)
        if (next.status !== 'uploading') setState({ status: next.status, id: '', error: next.error || '' })
      } catch (e) {
        if (e.status === 404) setState({ status: 'failed', id: '', error: `${e.message}. Check your YouTube channel before you publish again.` })
      }
    }, 2000)
    return () => clearInterval(timer)
  }, [state.id, state.status])

  const publish = async () => {
    setState({ status: 'uploading', id: '', error: '' })
    const body = new FormData()
    Object.entries({ session_id: work.session, title: work.title, description: work.description, thumbnail_url: work.thumbnail, user_id: profile.username }).forEach(([name, value]) => body.append(name, value))
    try {
      const { publish_id: id } = await api('/api/thumbnail/publish', { method: 'POST', headers: { 'X-Upload-Post-Key': keys.uploadPost }, body })
      setState({ status: 'uploading', id, error: '' })
    } catch (e) {
      setState({ status: 'failed', id: '', error: e.message })
    }
  }

  if (!profiles) return <Working>Loading your profiles</Working>
  if (!profile) return loadError ? <Problem>{loadError}</Problem> : <p className="text-[13px] text-ink2">The key works, but it has no profiles yet. Make one on Upload-Post.</p>
  const connected = profile.connected.includes('youtube')
  return (
    <>
      {profiles.length > 1 && <ProfileSelect profiles={profiles} value={profile.username} onChange={setUser} />}
      {!connected && <p className="text-[13px] text-ink2">{profile.username} is not connected to YouTube. Connect it on Upload-Post.</p>}
      <p className="text-[13px] text-ink2">The video becomes public as soon as YouTube has processed it.</p>
      <button type="button" onClick={publish} disabled={disabled || !connected || !work.title.trim() || state.status === 'uploading'} className="btn-primary w-full">Publish now</button>
      {state.status === 'uploading' && <Working>Sending the video. Large files take several minutes.</Working>}
      {state.status === 'done' && <p role="status" className="text-[13px] text-positive">Sent. YouTube takes a few minutes to show it.</p>}
      <Problem>{state.error}</Problem>
    </>
  )
}
