import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { Pause, Play, Volume2, VolumeX } from 'lucide-react'
import { api, clock, getApiUrl } from '../config'
import { CaptionLine } from './captions'

const HOOK_SECONDS = 3.5

/** Position in the clip for a time in the source, or null if that moment was cut. */
function toClip(kept, time) {
  let passed = 0
  for (const [a, b] of kept) {
    if (time < a) return passed
    if (time <= b) return passed + time - a
    passed += b - a
  }
  return passed
}

function toSource(kept, time) {
  let left = time
  for (const [a, b] of kept) {
    if (left <= b - a) return a + left
    left -= b - a
  }
  return kept.at(-1)?.[1] ?? 0
}

/** Plays the clip without text and draws the captions on top, so a new style shows before the file is rendered. */
export default function Player({ clip, projectId, styles, seek, onTime }) {
  const video = useRef(null)
  const position = useRef({ id: null, time: 0 })
  const [time, setTime] = useState(0)
  const [playing, setPlaying] = useState(false)
  const [muted, setMuted] = useState(false)
  const [data, setData] = useState(null)

  useEffect(() => {
    if (!clip.revision) return undefined
    const stop = new AbortController()
    api(`/api/projects/${projectId}/clips/${clip.id}/captions`, { signal: stop.signal }).then((d) => setData({ id: clip.id, ...d }), () => {})
    return () => stop.abort()
  }, [projectId, clip.id, clip.revision])

  const kept = useMemo(() => clip.kept || [], [clip.kept])
  const pending = clip.state !== 'ready' // the picture is still the last version of the clip
  const report = useCallback((t) => {
    // What was just cut is skipped at once, before the new file exists.
    const at = toSource(kept, t)
    const hidden = pending && clip.cuts.find(([from, to]) => from <= at && at < to - 0.05)
    if (hidden && video.current && !video.current.paused) {
      const next = toClip(kept, hidden[1])
      if (next !== null && next > t) video.current.currentTime = next
    }
    setTime(t)
    position.current = { id: clip.id, time: t }
    if (kept.length) onTime(toSource(kept, t))
  }, [clip.id, clip.cuts, pending, kept, onTime])

  // Follow the picture frame by frame while it plays: timeupdate fires only four times a second.
  useEffect(() => {
    if (!playing) return undefined
    let frame
    const tick = () => {
      if (video.current) report(video.current.currentTime)
      frame = requestAnimationFrame(tick)
    }
    frame = requestAnimationFrame(tick)
    return () => cancelAnimationFrame(frame)
  }, [playing, report])

  useEffect(() => {
    if (seek && video.current && kept.length) video.current.currentTime = toClip(kept, seek.t + 0.03)
  }, [seek, kept])

  const toggle = () => (video.current?.paused ? video.current.play() : video.current?.pause())
  useEffect(() => {
    const onKey = (event) => {
      if (event.key !== ' ' || event.target.closest('input, textarea, select, button, a, video, [role=radio]')) return
      event.preventDefault()
      toggle()
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [])
  const src = clip.urls.preview && getApiUrl(clip.urls.preview)
  const style = styles?.find((s) => s.id === clip.style)
  const length = clip.length || 0

  const pages = data?.id === clip.id ? data.pages[clip.style] : null
  const page = pages?.find(([start, end]) => start <= time && time < end)
  const spoken = page ? page[2].filter(([, start]) => start <= time).length - 1 : -1
  // A dubbed clip shows its opening line in the new language, which is known once the file is ready.
  const drawn = data?.id === clip.id ? data.hook : null
  const hook = clip.dub && !pending && clip.hook && drawn ? drawn.text : clip.hook
  const hookLines = drawn?.text === hook ? drawn.lines : [hook]
  const split = data?.id === clip.id && data.scenes.findLast(([start]) => start <= time + 0.01)?.[1] === 'split'

  return (
    <div className="w-full flex flex-col items-center gap-2.5 min-h-0 flex-1 justify-center">
      <div
        className="relative aspect-[9/16] w-auto h-[36dvh] lg:h-auto lg:flex-1 lg:min-h-0 max-h-[820px] rounded-lg overflow-hidden bg-surface"
        style={{ containerType: 'inline-size' }}
        onClick={src ? toggle : undefined}
      >
        {src ? (
          <video
            key={clip.id} ref={video} src={src} poster={undefined} playsInline preload="auto" muted={muted} className="w-full h-full object-cover"
            onLoadedMetadata={(e) => {
              // A finished edit swaps the file. Stay where the user was.
              const back = position.current.id === clip.id ? Math.min(position.current.time, e.target.duration - 0.1) : 0
              e.target.currentTime = back
              report(back)
              if (playing) e.target.play().catch(() => setPlaying(false))
            }}
            onSeeked={(e) => report(e.target.currentTime)}
            onPlay={() => setPlaying(true)}
            onPause={(e) => { if (e.target.readyState > 0) setPlaying(false) }}
            onEnded={() => setPlaying(false)}
          />
        ) : (
          <div className="h-full flex items-center justify-center text-[13px] text-ink3">{clip.state === 'failed' ? 'No preview' : 'The preview appears here'}</div>
        )}
        {src && (
          <div className="absolute inset-0 pointer-events-none" style={{ '--u': 'calc(100cqw / 1080)' }} aria-hidden="true">
            {hook && time < HOOK_SECONDS && (
              <div className="absolute text-center -translate-y-1/2 text-balance" style={{ top: `${(drawn?.y ?? 0.14) * 100}%`, insetInline: 'calc(80 * var(--u))', font: '750 calc(62 * var(--u))/1.42 "Inter Tight"' }}>
                <span
                  style={{
                    whiteSpace: drawn?.text === hook ? 'nowrap' : undefined, color: '#111113', background: '#fff', padding: 'calc(9 * var(--u)) calc(30 * var(--u))',
                    borderRadius: 'calc(20 * var(--u))', boxDecorationBreak: 'clone', WebkitBoxDecorationBreak: 'clone', filter: 'drop-shadow(0 0 calc(14 * var(--u)) rgba(0,0,0,.35))',
                  }}
                >
                  {hookLines.map((line, i) => <span key={i}>{i > 0 && <br />}{line}</span>)}
                </span>
              </div>
            )}
            {page && style?.font && (
              <div className="absolute inset-x-0 text-center -translate-y-1/2" style={{ top: split ? '50%' : '70%' }}>
                <CaptionLine words={page[2].map(([text]) => text)} spoken={spoken} style={style} language={data.language} size={page[3]} lines={page[4]} />
              </div>
            )}
          </div>
        )}
      </div>
      {src && (
        <div className="w-full max-w-[420px] flex items-center gap-3">
          <button onClick={toggle} aria-label={playing ? 'Pause' : 'Play'} className="p-1.5 text-ink2 hover:text-ink">{playing ? <Pause size={17} /> : <Play size={17} />}</button>
          <input
            type="range" min={0} max={length || 1} step={0.01} value={Math.min(time, length)} aria-label="Position"
            onChange={(e) => { video.current.currentTime = Number(e.target.value); report(Number(e.target.value)) }}
            className="flex-1 h-1 accent-ink cursor-pointer"
          />
          <span className="timecode w-[74px] text-right">{clock(time)} / {clock(length)}</span>
          <button onClick={() => setMuted(!muted)} aria-label={muted ? 'Sound on' : 'Sound off'} className="p-1.5 text-ink2 hover:text-ink">{muted ? <VolumeX size={16} /> : <Volume2 size={16} />}</button>
        </div>
      )}
    </div>
  )
}
