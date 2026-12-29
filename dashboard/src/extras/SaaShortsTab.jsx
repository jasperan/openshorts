import { useEffect, useState } from 'react'
import { RotateCcw } from 'lucide-react'
import { api } from '../config'
import { Page, Steps } from './parts'
import { useServer, useTask } from './hooks'
import ProductStep from './aishorts/ProductStep'
import ScriptStep from './aishorts/ScriptStep'
import PresenterStep from './aishorts/PresenterStep'
import VideoStep from './aishorts/VideoStep'

const STORAGE = 'openshorts.aishorts'
const EMPTY = {
  step: 0,
  product: { url: '', description: '', style: 'ugc', language: 'en', actor_gender: 'any', num_scripts: 3 },
  analysis: null,
  research: null,
  scripts: [],
  picked: 0,
  narration: '',
  actorDescription: '',
  actor: '',
  voice: '',
  mode: 'lowcost',
  share: false,
  jobId: '',
}

/** The work so far survives a reload: scripts cost a request and a video takes minutes. */
function saved() {
  try {
    return { ...EMPTY, ...JSON.parse(localStorage.getItem(STORAGE)) }
  } catch {
    return EMPTY
  }
}

export default function SaaShortsTab({ keys, onOpenSettings }) {
  const [work, setWork] = useState(saved)
  const server = useServer()
  const { busy, error, run } = useTask()
  const update = (changes) => setWork((current) => ({ ...current, ...changes }))

  useEffect(() => {
    localStorage.setItem(STORAGE, JSON.stringify(work))
  }, [work])

  const pick = (index, scripts = work.scripts) => ({
    picked: index,
    narration: scripts[index].full_narration,
    actorDescription: scripts[index].actor_description,
  })

  const analyze = () =>
    run('analyze', async () => {
      const { analysis, scripts, web_research: research } = await api('/api/saasshorts/analyze', {
        method: 'POST', headers: { 'X-Gemini-Key': keys.gemini }, json: work.product,
      })
      update({ step: 1, analysis, scripts, research, ...pick(0, scripts) })
    })

  const generate = (body) =>
    run('generate', async () => {
      const { job_id: jobId } = await api('/api/saasshorts/generate', {
        method: 'POST', headers: { 'X-Fal-Key': keys.fal, 'X-ElevenLabs-Key': keys.elevenlabs }, json: body,
      })
      update({ step: 3, jobId })
    })

  const start = () =>
    generate({
      script: { ...work.scripts[work.picked], full_narration: work.narration.trim() },
      voice_id: work.voice,
      actor_description: work.actorDescription,
      selected_actor_url: work.actor,
      video_mode: work.mode,
      share_to_gallery: work.share && server.gallery,
      product_name: work.analysis.product_name,
      product_url: work.product.url,
    })

  const has = (name) => Boolean(keys[name] || server.keys[name])
  const shared = { work, update, keys, has, busy, error, onOpenSettings }

  return (
    <Page
      title="AI Shorts"
      subtitle="A short product video with an AI-generated presenter. It uses paid services with your own keys."
      action={
        <div className="flex gap-2">
          <a href="#/gallery" className="btn-quiet h-9">Finished videos</a>
          {work.step > 0 && (
            <button type="button" onClick={() => setWork(EMPTY)} disabled={Boolean(busy)} className="btn-quiet h-9">
              <RotateCcw size={14} /> Start over
            </button>
          )}
        </div>
      }
    >
      <Steps names={['Product', 'Script', 'Presenter', 'Video']} current={work.step} onGo={(step) => update({ step })} />
      {work.step === 0 && <ProductStep {...shared} onSubmit={analyze} />}
      {work.step === 1 && <ScriptStep {...shared} onPick={(index) => update(pick(index))} />}
      {work.step === 2 && <PresenterStep {...shared} gallery={server.gallery} onSubmit={start} />}
      {work.step === 3 && (
        <VideoStep key={`${work.jobId}${busy}`} {...shared} onRetry={() => generate({ retry_job_id: work.jobId })} />
      )}
    </Page>
  )
}
