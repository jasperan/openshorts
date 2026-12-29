import { useRef, useState } from 'react'
import { RotateCcw } from 'lucide-react'
import { api } from '../config'
import { Page, Steps } from './parts'
import { useServer, useTask } from './hooks'
import VideoSource from './youtube/VideoSource'
import TitleStep from './youtube/TitleStep'
import ThumbnailStep from './youtube/ThumbnailStep'
import PublishStep from './youtube/PublishStep'

const EMPTY = { step: 0, session: '', hasVideo: false, titles: [], recommended: [], title: '', thumbnails: [], thumbnail: '', description: '' }

export default function ThumbnailStudio({ keys, onOpenSettings }) {
  const [work, setWork] = useState(EMPTY)
  const server = useServer()
  const { busy, error, run } = useTask()
  const update = (changes) => setWork((current) => ({ ...current, ...changes }))

  // Choosing a file sends it at once, so it is transcribed while the user reads on.
  const upload = useRef(null)
  const sendVideo = (source) => {
    upload.current?.abort()
    upload.current = null
    update(EMPTY)
    if (!source) return
    const abort = new AbortController()
    upload.current = abort
    const body = new FormData()
    body.append(typeof source === 'string' ? 'url' : 'file', source)
    run('upload', async () => {
      try {
        const { session_id: session } = await api('/api/thumbnail/upload', { method: 'POST', body, signal: abort.signal })
        if (upload.current === abort) update({ session, hasVideo: true })
      } catch (e) {
        if (e.name !== 'AbortError') throw e
      }
    })
  }

  const suggest = () =>
    run('titles', async () => {
      const body = new FormData()
      body.append('session_id', work.session)
      const { titles, recommended } = await api('/api/thumbnail/analyze', { method: 'POST', body })
      update({ step: 1, titles, recommended, title: titles[recommended[0]?.index ?? 0] })
    })

  const confirmTitle = () =>
    run('session', async () => {
      if (work.session) return update({ step: 2 })
      const { session_id: session } = await api('/api/thumbnail/titles', { method: 'POST', json: { title: work.title } })
      return update({ session, step: 2 })
    })

  const shared = { work, update, keys, busy, error, run, onOpenSettings }
  return (
    <Page
      title="YouTube Studio" subtitle="Titles, a thumbnail and a description for a long video."
      action={work.step > 0 && (
        <button type="button" onClick={() => setWork(EMPTY)} disabled={Boolean(busy)} className="btn-quiet h-9"><RotateCcw size={14} /> Start over</button>
      )}
    >
      <Steps names={['Video', 'Title', 'Thumbnail', 'Publish']} current={work.step} onGo={(step) => update({ step })} />
      {work.step === 0 && <VideoSource {...shared} onSource={sendVideo} onSuggest={suggest} />}
      {work.step === 1 && <TitleStep {...shared} onNext={confirmTitle} />}
      {work.step === 2 && <ThumbnailStep {...shared} hasKey={Boolean(keys.gemini || server.keys.gemini)} />}
      {work.step === 3 && <PublishStep {...shared} />}
    </Page>
  )
}
