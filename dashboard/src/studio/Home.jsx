import { useCallback, useEffect, useRef, useState } from 'react'
import { ArrowRight, ChevronDown, FileVideo, Trash2, Upload, X } from 'lucide-react'
import { api, clock, getApiUrl } from '../config'
import { StylePicker } from './captions'

const LENGTHS = [
  { label: 'Under 30s', min: 10, max: 30 },
  { label: '15 to 60s', min: 15, max: 60 },
  { label: '1 to 3 min', min: 60, max: 180 },
]
const DEFAULTS = { count: 0, length: 1, topic: '', language: '', layout: 'auto', style: 'marker', hooks: true, keep_pauses: false }
const LAYOUT_LABELS = { auto: 'Automatic', speaker: 'Follow the speaker', split: 'Two people stacked', fit: 'Whole picture' }

function savedOptions() {
  try {
    return { ...DEFAULTS, ...JSON.parse(localStorage.getItem('openshorts.options')), topic: '' }
  } catch {
    return DEFAULTS
  }
}

export default function Home({ system, go }) {
  const [url, setUrl] = useState('')
  const [files, setFiles] = useState([])
  const [options, setOptions] = useState(savedOptions)
  const [projects, setProjects] = useState(null)
  const [dragging, setDragging] = useState(false)
  const [upload, setUpload] = useState(null)
  const [error, setError] = useState('')
  const picker = useRef(null)
  const request = useRef(null)

  const load = useCallback(() => api('/api/projects').then(setProjects, () => {}), [])
  const busy = projects?.some((p) => p.state === 'queued' || p.state === 'working')
  useEffect(() => {
    load()
    const timer = setInterval(load, busy ? 1500 : 10000)
    return () => clearInterval(timer)
  }, [load, busy])

  const set = (name, value) => setOptions((current) => ({ ...current, [name]: value }))
  const choose = (list) => {
    const videos = [...list].filter((file) => file.type.startsWith('video/') || /\.(mp4|mov|mkv|webm|m4v|avi)$/i.test(file.name))
    setError(videos.length ? '' : 'That is not a video file.')
    if (videos.length) setFiles(videos)
  }

  const links = url.split(/[\s,]+/).filter(Boolean)
  const ready = files.length > 0 || links.length > 0

  const send = (fields) =>
    new Promise((resolve, reject) => {
      const { length, ...rest } = options
      const form = new FormData()
      Object.entries({ ...rest, min_length: LENGTHS[length].min, max_length: LENGTHS[length].max, ...fields }).forEach(([k, v]) => form.append(k, v))
      // fetch cannot report upload progress, and these files are large.
      const xhr = new XMLHttpRequest()
      request.current = xhr
      xhr.open('POST', getApiUrl('/api/projects'))
      xhr.upload.onprogress = (e) => e.lengthComputable && setUpload((u) => ({ ...u, fraction: e.loaded / e.total }))
      xhr.onload = () => {
        let data = {}
        try { data = JSON.parse(xhr.responseText) } catch { /* not JSON: the status says enough */ }
        if (xhr.status < 300) resolve(data)
        else reject(new Error(typeof data.detail === 'string' ? data.detail : `The server answered ${xhr.status}`))
      }
      xhr.onerror = () => reject(new Error('The upload was interrupted.'))
      xhr.onabort = () => reject(new Error(''))
      xhr.send(form)
    })

  const submit = async (event) => {
    event.preventDefault()
    if (!ready || upload) return
    setError('')
    localStorage.setItem('openshorts.options', JSON.stringify(options))
    const jobs = files.length ? files.map((file) => ({ file })) : links.map((link) => ({ url: link }))
    try {
      let last
      for (const [i, job] of jobs.entries()) {
        setUpload({ name: job.file?.name || job.url, index: i + 1, total: jobs.length, fraction: 0, file: Boolean(job.file) })
        last = await send(job)
      }
      setFiles([])
      setUrl('')
      if (jobs.length === 1) go(`p/${last.id}`)
      else load()
    } catch (e) {
      setError(e.message)
    } finally {
      setUpload(null)
    }
  }

  const remove = async (project) => {
    if (!window.confirm(`Delete "${project.title}" and its clips from this computer?`)) return
    await api(`/api/projects/${project.id}`, { method: 'DELETE' }).catch((e) => setError(e.message))
    load()
  }

  return (
    <div
      className="flex-1 overflow-y-auto"
      onDragOver={(e) => { e.preventDefault(); setDragging(true) }}
      onDragLeave={(e) => { if (!e.currentTarget.contains(e.relatedTarget)) setDragging(false) }}
      onDrop={(e) => { e.preventDefault(); setDragging(false); if (e.dataTransfer.files.length) choose(e.dataTransfer.files); else setUrl(e.dataTransfer.getData('text')) }}
    >
      <div className="max-w-5xl mx-auto px-4 sm:px-6 py-8 sm:py-14">
        <h1 className="text-[28px] sm:text-[40px] font-semibold leading-[1.08] tracking-[-0.02em] text-balance">Long video in, vertical clips out</h1>
        <p className="mt-3 text-[15px] text-ink2 max-w-[56ch] leading-relaxed">
          It finds the good parts, keeps the speaker in frame and writes the captions. All of it runs on this computer.
        </p>

        <form onSubmit={submit} className={`panel mt-7 transition-colors ${dragging ? 'border-ink' : ''}`}>
          <div className="p-3 sm:p-4">
            {upload ? (
              <div className="h-[104px] flex flex-col justify-center px-2" role="status">
                <div className="flex items-center gap-3 text-[13px]">
                  <span className="truncate">{upload.file ? 'Copying' : 'Adding'} {upload.name}</span>
                  {upload.total > 1 && <span className="timecode">{upload.index} of {upload.total}</span>}
                  <button type="button" onClick={() => request.current?.abort()} className="ml-auto text-ink2 hover:text-ink">Cancel</button>
                </div>
                <Progress value={upload.fraction} className="mt-3" />
              </div>
            ) : files.length ? (
              <div className="h-[104px] flex items-center gap-3 px-2">
                <FileVideo size={20} className="text-ink3 shrink-0" />
                <div className="min-w-0">
                  <p className="text-[15px] truncate">{files.length === 1 ? files[0].name : `${files.length} videos`}</p>
                  <p className="timecode mt-1">{(files.reduce((sum, f) => sum + f.size, 0) / 1e6).toFixed(0)} MB</p>
                </div>
                <button type="button" onClick={() => setFiles([])} aria-label="Remove file" className="p-2 text-ink3 hover:text-ink"><X size={16} /></button>
              </div>
            ) : (
              <div className="grid sm:grid-cols-[1fr_auto_1fr] items-center gap-3 sm:gap-5">
                <button
                  type="button"
                  onClick={() => picker.current.click()}
                  className="h-[104px] rounded-lg border border-dashed border-[#3a3a40] hover:border-ink3 flex flex-col items-center justify-center gap-2 text-[14px] transition-colors"
                >
                  <Upload size={18} className="text-ink3" />
                  {dragging ? 'Drop it here' : 'Drop a video or choose a file'}
                </button>
                <span className="text-[13px] text-ink3 text-center">or</span>
                <div>
                  <label htmlFor="link" className="field-label">Paste a link</label>
                  <input
                    id="link" type="text" inputMode="url" autoComplete="off" value={url} onChange={(e) => setUrl(e.target.value)}
                    placeholder="https://www.youtube.com/watch?v=…" className="input-field h-11"
                  />
                  <p className="mt-1.5 text-[12px] text-ink3">{links.length > 1 ? `${links.length} videos` : 'YouTube and most video sites. Several links work too.'}</p>
                </div>
              </div>
            )}
            <input ref={picker} type="file" accept="video/*,.mkv" multiple hidden onChange={(e) => { choose(e.target.files); e.target.value = '' }} />
          </div>

          <details className="group border-t border-line">
            <summary className="h-11 px-4 sm:px-5 flex items-center gap-2 text-[13px] text-ink2 hover:text-ink cursor-pointer list-none [&::-webkit-details-marker]:hidden">
              <ChevronDown size={15} className="-rotate-90 group-open:rotate-0 transition-transform" />
              Options
              <span className="text-ink3 truncate">
                {[options.count ? `${options.count} clips` : null, LENGTHS[options.length].label, options.topic || null, options.layout !== 'auto' ? LAYOUT_LABELS[options.layout] : null].filter(Boolean).join(', ')}
              </span>
            </summary>
            <div className="px-4 sm:px-5 pb-5 pt-1 grid md:grid-cols-2 gap-x-8 gap-y-5">
              <div className="space-y-5">
                <div>
                  <span className="field-label">Length of each clip</span>
                  <div className="segmented">
                    {LENGTHS.map((length, i) => (
                      <button key={length.label} type="button" aria-pressed={options.length === i} onClick={() => set('length', i)}>{length.label}</button>
                    ))}
                  </div>
                </div>
                <div className="grid grid-cols-2 gap-3">
                  <div>
                    <label htmlFor="count" className="field-label">Number of clips</label>
                    <select id="count" value={options.count} onChange={(e) => set('count', Number(e.target.value))} className="input-field h-10">
                      <option value={0}>Automatic</option>
                      {[1, 2, 3, 5, 8, 10, 15, 20].map((n) => <option key={n} value={n}>{n}</option>)}
                    </select>
                  </div>
                  <div>
                    <label htmlFor="language" className="field-label">Spoken language</label>
                    <select id="language" value={options.language} onChange={(e) => set('language', e.target.value)} className="input-field h-10">
                      <option value="">Detect</option>
                      {Object.entries(system?.languages || {}).map(([code, name]) => <option key={code} value={code}>{name}</option>)}
                    </select>
                  </div>
                </div>
                <div>
                  <label htmlFor="topic" className="field-label">Only moments about</label>
                  <input id="topic" value={options.topic} onChange={(e) => set('topic', e.target.value)} maxLength={300} placeholder="Anything" className="input-field h-10" />
                </div>
                <div>
                  <label htmlFor="layout" className="field-label">Framing</label>
                  <select id="layout" value={options.layout} onChange={(e) => set('layout', e.target.value)} className="input-field h-10">
                    {Object.entries(LAYOUT_LABELS).map(([id, label]) => <option key={id} value={id}>{label}</option>)}
                  </select>
                </div>
                <Check checked={options.hooks} onChange={(v) => set('hooks', v)} label="Show an opening line on screen" />
                <Check checked={!options.keep_pauses} onChange={(v) => set('keep_pauses', !v)} label="Cut long pauses" />
              </div>
              <div>
                <span className="field-label">Captions</span>
                {system && <StylePicker styles={system.styles} value={options.style} onChange={(v) => set('style', v)} />}
              </div>
            </div>
          </details>

          <div className="border-t border-line p-3 sm:px-5 flex flex-wrap items-center gap-3">
            <SystemNote system={system} />
            <button type="submit" disabled={!ready || Boolean(upload)} className="btn-primary ml-auto w-full sm:w-auto">
              Make clips <ArrowRight size={16} />
            </button>
          </div>
        </form>
        {error && <p role="alert" className="mt-3 text-[13px] text-negative">{error}</p>}

        {projects?.length > 0 && (
          <section className="mt-12">
            <h2 className="text-[17px] font-semibold">Your videos</h2>
            <ul className="mt-3 divide-y divide-line border-y border-line">
              {projects.map((project) => <Row key={project.id} project={project} onDelete={() => remove(project)} />)}
            </ul>
          </section>
        )}
      </div>
    </div>
  )
}

function Row({ project, onDelete }) {
  const working = project.state === 'queued' || project.state === 'working'
  return (
    <li className="relative flex items-center gap-4 py-3 group">
      <span className="flex shrink-0 w-[104px]">
        {project.posters.length ? (
          project.posters.map((src, i) => (
            <img key={src} src={getApiUrl(src)} alt="" className="w-10 h-[71px] object-cover rounded border border-background" style={{ marginLeft: i ? -18 : 0, zIndex: 4 - i }} />
          ))
        ) : (
          <span className="w-10 h-[71px] rounded bg-raised border border-line" />
        )}
      </span>
      <span className="min-w-0 flex-1">
        <a href={`#/p/${project.id}`} className="block text-[15px] truncate after:absolute after:inset-0">{project.title}</a>
        {working ? (
          <span className="mt-1.5 flex items-center gap-3">
            <Progress value={project.progress} className="max-w-[200px]" />
            <span className="text-[12px] text-ink2 truncate">{project.stage}</span>
          </span>
        ) : (
          <span className={`block mt-0.5 text-[13px] ${project.state === 'failed' ? 'text-negative' : 'text-ink3'}`}>
            {project.state === 'failed' ? project.error : `${project.clips} clip${project.clips === 1 ? '' : 's'} from ${clock(project.duration)}${project.state === 'cancelled' ? ', stopped' : ''}`}
          </span>
        )}
      </span>
      <button onClick={onDelete} aria-label={`Delete ${project.title}`} className="relative z-10 p-2.5 text-ink3 hover:text-ink sm:opacity-0 group-hover:opacity-100 focus-visible:opacity-100 transition-opacity">
        <Trash2 size={16} />
      </button>
    </li>
  )
}

/** Only speaks up when something would make the result worse, and says how to fix it. */
function SystemNote({ system }) {
  if (!system) return null
  if (!system.ffmpeg) return <p className="text-[13px] text-negative">FFmpeg is missing, so nothing can be made yet. <a className="underline" href="#/settings">See how to fix it</a></p>
  if (!system.ollama.ready) {
    return (
      <p className="text-[13px] text-ink2 max-w-[60ch]">
        {system.ollama.running ? 'The language model is not downloaded' : 'Ollama is not running'}, so moments are picked by simple rules. <a className="underline underline-offset-2 text-ink" href="#/settings">Get better picks</a>
      </p>
    )
  }
  return <p className="text-[13px] text-ink3">{system.ollama.model} picks the moments, Whisper {system.whisper.model} writes the words.</p>
}

export function Check({ checked, onChange, label }) {
  return (
    <label className="flex items-center gap-2.5 text-[14px] cursor-pointer select-none">
      <input type="checkbox" checked={checked} onChange={(e) => onChange(e.target.checked)} className="w-4 h-4 accent-marker" />
      {label}
    </label>
  )
}

export function Progress({ value, className = '' }) {
  return (
    <span className={`block h-1 w-full rounded-full bg-line overflow-hidden ${className}`} role="progressbar" aria-valuenow={Math.round(value * 100)} aria-valuemin={0} aria-valuemax={100}>
      <span className="block h-full bg-ink rounded-full transition-[width] duration-500" style={{ width: `${Math.max(2, value * 100)}%` }} />
    </span>
  )
}
