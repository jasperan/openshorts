import { useCallback, useEffect, useMemo, useState } from 'react'
import { ArrowLeft, Check as CheckIcon, Download, Loader2 } from 'lucide-react'
import { api, clock, getApiUrl } from '../config'
import { Progress } from './Home'
import LookPanel from './LookPanel'
import Player from './Player'
import PostPanel from './PostPanel'
import TranscriptPanel from './TranscriptPanel'

const TABS = [['words', 'Transcript'], ['look', 'Look'], ['post', 'Post']]
const isBusy = (clip) => clip.state === 'queued' || clip.state === 'rendering'

export default function Project({ id, clipId, system, keys, go }) {
  const [project, setProject] = useState(null)
  const [transcript, setTranscript] = useState(null)
  const [error, setError] = useState('')
  const [tab, setTab] = useState('words')
  const [sourceTime, setSourceTime] = useState(null)
  const [seek, setSeek] = useState(null)

  const load = useCallback(() => api(`/api/projects/${id}`).then(setProject, (e) => setError(e.message)), [id])
  const working = project?.state === 'queued' || project?.state === 'working'
  const active = !project || working || project.clips.some(isBusy)
  useEffect(() => {
    load()
    if (!active) return undefined
    const timer = setInterval(load, 1000)
    return () => clearInterval(timer)
  }, [load, active])

  const hasClips = Boolean(project?.clips.length)
  const loadTranscript = useCallback(() => api(`/api/projects/${id}/transcript`).then(setTranscript, () => {}), [id])
  useEffect(() => {
    if (hasClips) loadTranscript()
  }, [hasClips, loadTranscript])

  const clip = project?.clips.find((c) => c.id === clipId) || project?.clips[0]

  const change = useCallback(
    async (changes) => {
      setError('')
      setProject((p) => ({ ...p, clips: p.clips.map((c) => (c.id === clip.id ? { ...c, ...changes } : c)) }))
      try {
        setProject(await api(`/api/projects/${id}/clips/${clip.id}`, { method: 'PATCH', json: changes }))
      } catch (e) {
        setError(e.message)
        load()
      }
    },
    [id, clip?.id, load],
  )

  const act = useCallback(
    async (path, options) => {
      setError('')
      try {
        const result = await api(`/api/projects/${id}${path}`, options)
        await load()
        return result
      } catch (e) {
        setError(e.message)
        return null
      }
    },
    [id, load],
  )

  const fixWord = async (index, text) => {
    await act('/transcript', { method: 'PATCH', json: { words: { [index]: text } } })
    loadTranscript()
  }
  const addClip = async (start, end) => {
    const made = await act('/clips', { method: 'POST', json: { start, end } })
    if (made) go(`p/${id}/${made.id}`)
  }
  const removeClip = async () => {
    if (!window.confirm('Delete this clip?')) return
    await act(`/clips/${clip.id}`, { method: 'DELETE' })
    go(`p/${id}`)
  }

  if (!project) {
    return (
      <div className="p-6 text-[14px]">
        {error ? <><p className="text-negative">{error}</p><a href="#/" className="inline-block mt-3 text-ink2 underline">All videos</a></> : <Loader2 className="animate-spin text-ink3" size={18} />}
      </div>
    )
  }

  return (
    <div className="flex-1 min-h-0 flex flex-col">
      <div className="min-h-12 border-b border-line flex items-center gap-3 px-3 sm:px-5 py-2">
        <a href="#/" aria-label="All videos" className="p-1.5 -ml-1.5 text-ink2 hover:text-ink"><ArrowLeft size={17} /></a>
        <h1 className="text-[14px] font-medium truncate">{project.title}</h1>
        {project.duration > 0 && <span className="timecode hidden sm:inline">{clock(project.duration)}</span>}
        {working && hasClips && (
          <span className="ml-auto flex items-center gap-3 text-[12px] text-ink2 whitespace-nowrap">
            {project.stage}
            <span className="w-24 hidden sm:block"><Progress value={project.progress} /></span>
            <button onClick={() => act('/cancel', { method: 'POST' })} className="hover:text-ink">Stop</button>
          </span>
        )}
      </div>

      {[...project.notes, error].filter(Boolean).map((note) => (
        <p key={note} role={note === error ? 'alert' : undefined} className={`px-5 py-2 border-b border-line text-[13px] ${note === error ? 'text-negative' : 'text-ink2'}`}>{note}</p>
      ))}

      {!hasClips ? (
        <Waiting project={project} working={working} onStop={() => act('/cancel', { method: 'POST' })} onRetry={() => act('/retry', { method: 'POST' })} />
      ) : (
        <div className="flex-1 min-h-0 flex flex-col lg:grid lg:grid-rows-[minmax(0,1fr)] lg:grid-cols-[264px_minmax(0,1fr)_minmax(360px,420px)]">
          <Rail project={project} selected={clip.id} onRetry={!working && project.state !== 'ready' ? () => act('/retry', { method: 'POST' }) : null} />

          <section className="min-h-0 flex flex-col items-center justify-center gap-3 p-4 lg:border-x border-line order-first lg:order-none" aria-label="Preview">
            <Player clip={clip} projectId={id} styles={system?.styles} seek={seek} onTime={setSourceTime} />
            <div className="w-full max-w-[420px] flex items-center gap-2">
              <Status clip={clip} onRetry={() => act(`/clips/${clip.id}/render`, { method: 'POST' })} />
              {clip.urls.video && (
                <a
                  href={isBusy(clip) ? undefined : `${getApiUrl(clip.urls.video)}?download=${encodeURIComponent(clip.title || 'clip')}`}
                  aria-disabled={isBusy(clip)}
                  className={`btn-primary ml-auto h-9 ${isBusy(clip) ? 'opacity-40 pointer-events-none' : ''}`}
                >
                  <Download size={15} /> Download
                </a>
              )}
            </div>
          </section>

          <section className="min-h-0 flex flex-col border-t lg:border-t-0 border-line">
            <div className="flex border-b border-line px-3 shrink-0" role="tablist">
              {TABS.map(([key, label]) => (
                <button
                  key={key} role="tab" aria-selected={tab === key} onClick={() => setTab(key)}
                  className={`h-11 px-3 text-[13px] border-b-2 -mb-px transition-colors ${tab === key ? 'border-ink text-ink' : 'border-transparent text-ink2 hover:text-ink'}`}
                >
                  {label}
                </button>
              ))}
            </div>
            <div className="flex-1 min-h-0 overflow-y-auto scroll-thin" role="tabpanel">
              {tab === 'words' && transcript && (
                <TranscriptPanel key={clip.id} transcript={transcript} clip={clip} time={sourceTime} onSeek={(t) => setSeek({ t })} onChange={change} onFix={fixWord} onAdd={addClip} />
              )}
              {tab === 'look' && system && <LookPanel key={clip.id} clip={clip} system={system} onChange={change} />}
              {tab === 'post' && <PostPanel key={clip.id} clip={clip} projectId={id} keys={keys} onChange={change} onDelete={removeClip} />}
            </div>
          </section>
        </div>
      )}
    </div>
  )
}

function Status({ clip, onRetry }) {
  if (clip.state === 'failed') {
    return <span role="alert" className="text-[13px] text-negative">{clip.error} <button onClick={onRetry} className="underline text-ink">Try again</button></span>
  }
  if (isBusy(clip)) {
    return (
      <span className="flex-1 flex items-center gap-3 text-[13px] text-ink2" role="status">
        {clip.state === 'queued' ? 'Waiting' : clip.revision ? 'Updating the file' : 'Rendering'}
        <Progress value={clip.progress} className="max-w-[140px]" />
      </span>
    )
  }
  return <span className="flex items-center gap-1.5 text-[13px] text-ink2"><CheckIcon size={14} className="text-positive" /> Ready, 1080 × 1920</span>
}

function Rail({ project, selected, onRetry }) {
  return (
    <nav className="min-h-0 lg:overflow-y-auto scroll-thin border-t lg:border-t-0 border-line" aria-label="Clips">
      <ul className="flex lg:block overflow-x-auto lg:overflow-visible p-2 gap-1">
        {project.clips.map((clip) => (
          <li key={clip.id} className="shrink-0 w-[230px] lg:w-auto">
            <a
              href={`#/p/${project.id}/${clip.id}`}
              aria-current={selected === clip.id ? 'true' : undefined}
              className={`flex gap-3 p-2 rounded-lg transition-colors ${selected === clip.id ? 'bg-raised' : 'hover:bg-surface'}`}
            >
              <span className="relative w-[54px] h-24 rounded overflow-hidden bg-raised border border-line shrink-0 flex items-center justify-center">
                {clip.urls.poster ? <img src={getApiUrl(clip.urls.poster)} alt="" className="w-full h-full object-cover" /> : clip.state === 'failed' ? <span className="text-negative text-[11px]">Failed</span> : <span className="timecode">{Math.round(clip.progress * 100)}%</span>}
              </span>
              <span className="min-w-0 py-0.5">
                <span className="block text-[13px] leading-snug line-clamp-3">{clip.title}</span>
                <span className="mt-1.5 flex items-center gap-2 timecode">
                  {clock(clip.length || clip.end - clip.start)}
                  {clip.score > 0 && <span title={clip.reason}>score {clip.score}</span>}
                </span>
              </span>
            </a>
          </li>
        ))}
      </ul>
      {onRetry && (
        <p className="px-4 pb-4 text-[13px] text-ink2">{project.error || 'Stopped before every clip was made.'} <button onClick={onRetry} className="text-ink underline">Make the rest</button></p>
      )}
    </nav>
  )
}

const STEPS = ['Downloading', 'Transcribing', 'Choosing moments', 'Making clip']

function Waiting({ project, working, onStop, onRetry }) {
  const steps = useMemo(() => (project.url ? STEPS : STEPS.slice(1)), [project.url])
  const current = steps.findIndex((step) => project.stage.startsWith(step))
  if (!working) {
    return (
      <div className="max-w-5xl w-full mx-auto px-5 sm:px-6 py-12">
        <p className="text-[17px] max-w-[60ch]">{project.state === 'cancelled' ? 'Stopped.' : project.error}</p>
        <div className="mt-5 flex gap-2">
          <button onClick={onRetry} className="btn-primary">Try again</button>
          <a href="#/" className="btn-quiet">All videos</a>
        </div>
      </div>
    )
  }
  return (
    <div className="max-w-5xl w-full mx-auto px-5 sm:px-6 py-10 sm:py-14 grid md:grid-cols-2 gap-8 md:gap-12 items-center">
      <div className="aspect-video rounded-lg overflow-hidden bg-surface border border-line">
        {project.source_url && <video src={`${getApiUrl(project.source_url)}#t=${Math.min(20, project.duration / 3)}`} preload="metadata" muted playsInline controls className="w-full h-full object-contain" />}
      </div>
      <div role="status">
      <ol className="space-y-4">
        {steps.map((step, i) => (
          <li key={step} className={`flex items-center gap-3 text-[17px] ${i === current ? 'text-ink' : i < current ? 'text-ink2' : 'text-ink3'}`}>
            <span className="w-5 flex justify-center">{i < current ? <CheckIcon size={16} className="text-positive" /> : i === current ? <Loader2 size={16} className="animate-spin" /> : <span className="w-1 h-1 rounded-full bg-ink3" />}</span>
            {step === 'Making clip' ? 'Making the clips' : step}
          </li>
        ))}
      </ol>
      <Progress value={project.progress} className="mt-8" />
      <p className="mt-4 text-[13px] text-ink2">
        {current < 0 ? 'Another video is being processed first. ' : ''}You can leave this page. The work goes on while OpenShorts is running.
        {' '}<button onClick={onStop} className="underline text-ink">Stop</button>
      </p>
      </div>
    </div>
  )
}
