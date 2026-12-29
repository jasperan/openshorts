import { useEffect, useState } from 'react'
import { Check, Download, Loader2 } from 'lucide-react'
import { api, getApiUrl } from '../../config'
import { CopyButton, Problem } from '../parts'
import PublishForm from './PublishForm'

const STAGES = [['assets', 'Presenter and voice'], ['head', 'Talking head, 2 to 5 minutes'], ['broll', 'Pictures'], ['compose', 'Captions and final video']]

export default function VideoStep({ work, update, keys, busy, error, onRetry, onOpenSettings }) {
  const [job, setJob] = useState(null)
  const [problem, setProblem] = useState('')
  const { jobId } = work

  useEffect(() => {
    let timer
    let stopped = false
    const poll = async () => {
      try {
        const next = await api(`/api/saasshorts/status/${jobId}`)
        if (stopped) return
        setJob(next)
        setProblem('')
        if (next.status !== 'processing') return
      } catch (e) {
        if (stopped) return
        setProblem(e.message)
        if (e.status === 404) return
      }
      timer = setTimeout(poll, 2000)
    }
    poll()
    return () => {
      stopped = true
      clearTimeout(timer)
    }
  }, [jobId])

  if (job?.status === 'completed') return <Result job={job} jobId={jobId} keys={keys} onOpenSettings={onOpenSettings} />

  const at = STAGES.findIndex(([id]) => id === job?.stage)
  const failed = job?.status === 'failed'
  return (
    <div className="panel p-4 sm:p-6 max-w-2xl">
      <h2 className="text-[15px] font-medium">{failed ? 'The video could not be finished' : 'Making the video'}</h2>
      {!failed && <p className="mt-1 text-[13px] text-ink2">You can close this page. The work goes on, and the video appears under Finished videos.</p>}
      <ol className="mt-4 space-y-2.5">
        {STAGES.map(([id, label], i) => (
          <li key={id} aria-current={i === at ? 'step' : undefined} className={`flex items-center gap-3 text-[14px] ${i <= at ? 'text-ink' : 'text-ink3'}`}>
            <span className="w-4 h-4 flex items-center justify-center">
              {i < at ? <Check size={15} className="text-positive" /> : i === at && !failed ? <Loader2 size={15} className="animate-spin" /> : <span className="w-1.5 h-1.5 rounded-full bg-ink3" />}
            </span>
            {label}
          </li>
        ))}
      </ol>
      {job && !failed && <p role="status" className="mt-4 text-[13px] text-ink2 break-words">{job.logs.at(-1)}</p>}
      <div className="mt-4 space-y-3">
        <Problem>{error || problem || job?.error}</Problem>
        {failed && (
          <>
            <p className="text-[13px] text-ink2">Trying again keeps the finished parts, so you do not pay for them twice.</p>
            <div className="flex flex-wrap gap-2">
              <button type="button" onClick={onRetry} disabled={Boolean(busy)} className="btn-primary">Try again</button>
              <button type="button" onClick={() => update({ step: 2 })} className="btn-quiet">Change the presenter or voice</button>
            </div>
          </>
        )}
      </div>
    </div>
  )
}

function Result({ job, jobId, keys, onOpenSettings }) {
  const { script, duration, cost_estimate: cost, video_url: video, gallery_video_id: shared } = job.result
  const caption = [script.caption, script.hashtags.join(' ')].filter(Boolean).join('\n\n')
  return (
    <div className="grid md:grid-cols-[minmax(0,320px)_1fr] gap-6 items-start">
      <video src={getApiUrl(video)} poster={getApiUrl(job.result.actor_url)} controls playsInline className="w-full max-w-[320px] mx-auto aspect-[9/16] rounded-xl bg-black" />
      <div className="space-y-5 min-w-0">
        <div>
          <h2 className="text-[17px] font-semibold break-words">{script.title}</h2>
          <p className="mt-1 text-[13px] text-ink2">{Math.round(duration)} seconds. Estimated cost ${cost.total.toFixed(2)} at list prices.</p>
          {shared && <p className="mt-1 text-[13px] text-ink2">Shared: <a href={getApiUrl(`/video/${shared}`)} target="_blank" rel="noreferrer" className="underline text-ink">public page</a></p>}
        </div>
        {caption && <p className="text-[14px] leading-relaxed whitespace-pre-line break-words">{caption}</p>}
        <div className="flex flex-wrap gap-2">
          <a href={getApiUrl(video)} download={`${script.title}.mp4`} className="btn-primary"><Download size={16} /> Download</a>
          {caption && <CopyButton text={caption} className="btn-quiet">Copy caption</CopyButton>}
        </div>
        <PublishForm jobId={jobId} title={script.title} description={caption} keys={keys} onOpenSettings={onOpenSettings} />
      </div>
    </div>
  )
}
