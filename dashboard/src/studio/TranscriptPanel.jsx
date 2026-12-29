import { useEffect, useMemo, useRef, useState } from 'react'
import { clock } from '../config'

const wide = () => window.matchMedia('(min-width: 1024px)').matches

/** The clip as text. Selecting words is how it is trimmed, cut and corrected. */
export default function TranscriptPanel({ transcript, clip, time, onSeek, onChange, onFix, onAdd }) {
  const [selection, setSelection] = useState(null) // [anchor, head] word indexes
  const [fixing, setFixing] = useState(null)
  // Seconds of transcript around the clip. On a phone the panel is part of the page, so it starts at the clip.
  const [context, setContext] = useState(() => (wide() ? 60 : 3))
  const dragging = useRef(false)
  const first = useRef(null)
  const { words, sentences } = transcript

  const middle = (i) => (words[i][1] + words[i][2]) / 2
  const inside = (i) => middle(i) >= clip.start && middle(i) <= clip.end
  const isCut = (i) => clip.cuts.some(([a, b]) => middle(i) >= a && middle(i) < b)

  const groups = useMemo(() => {
    const result = []
    sentences.forEach((begin, n) => {
      const end = sentences[n + 1] ?? words.length
      if (words[end - 1][2] >= clip.start - context && words[begin][1] <= clip.end + context) result.push([begin, end])
    })
    return result
  }, [sentences, words, clip.start, clip.end, context])

  useEffect(() => {
    if (wide()) first.current?.scrollIntoView({ block: 'center' })
  }, [])

  useEffect(() => {
    const stop = () => { dragging.current = false }
    window.addEventListener('pointerup', stop)
    return () => window.removeEventListener('pointerup', stop)
  }, [])

  const [from, to] = selection ? [Math.min(...selection), Math.max(...selection)] : [-1, -1]
  const count = selection ? to - from + 1 : 0
  const allCut = selection && Array.from({ length: count }, (_, i) => isCut(from + i)).every(Boolean)
  // A cut runs from the end of the word before to the start of the word after, so no breath is left behind.
  const span = () => [
    from > 0 ? Math.max(words[from - 1][2], words[from][1] - 0.15) : words[from][1],
    to + 1 < words.length ? Math.min(words[to + 1][1], words[to][2] + 0.15) : words[to][2],
  ]

  const apply = (changes) => {
    onChange(changes)
    setSelection(null)
  }
  const cut = () => apply({ cuts: [...clip.cuts, span()] })
  const restore = () => {
    const [a, b] = span()
    apply({
      cuts: clip.cuts.flatMap(([x, y]) => {
        if (y <= a || x >= b) return [[x, y]]
        return [[x, a], [b, y]].filter(([p, q]) => q - p > 0.05)
      }),
    })
  }

  const onKey = (event) => {
    if (event.target.tagName === 'INPUT') return
    if (event.key === 'Escape') setSelection(null)
    if (selection && (event.key === 'Backspace' || event.key === 'Delete')) { event.preventDefault(); if (allCut) restore(); else if (inside(from) && inside(to)) cut() }
    if (event.key === 'ArrowRight' || event.key === 'ArrowLeft') {
      const current = selection ? selection[1] : Number(event.target.dataset.i)
      if (Number.isNaN(current)) return
      event.preventDefault()
      const next = Math.max(0, Math.min(words.length - 1, current + (event.key === 'ArrowRight' ? 1 : -1)))
      setSelection(event.shiftKey && selection ? [selection[0], next] : [next, next])
      event.currentTarget.querySelector(`[data-i="${next}"]`)?.focus()
    }
  }

  const tabbable = selection ? selection[1] : words.findIndex((_, i) => inside(i)) // the one word Tab lands on
  let marked = false
  return (
    <div className="flex flex-col min-h-full" onKeyDown={onKey}>
      {clip.reason && clip.picked_by !== 'you' && <Why clip={clip} />}
      <div className="px-4 py-4 text-[15px] leading-[1.75] select-none flex-1" style={{ touchAction: 'pan-y' }}>
        {context < 60 && <button onClick={() => setContext(60)} className="text-[13px] text-ink2 underline mb-3">Show what is said before and after</button>}
        {groups.map(([begin, end]) => {
          const live = inside(begin) || inside(end - 1)
          const mark = live && !marked
          if (live) marked = true
          return (
            <p key={begin} ref={mark ? first : undefined} className="grid grid-cols-[42px_1fr] items-start mb-1.5">
              <button onClick={() => onSeek(words[begin][1])} tabIndex={-1} className="timecode text-left pt-[5px] !text-ink3 hover:!text-ink">{clock(words[begin][1])}</button>
              <span dir="auto">
                {words.slice(begin, end).map(([text, start, stop], k) => {
                  const i = begin + k
                  const chosen = i >= from && i <= to
                  const now = time !== null && time >= start && time < Math.min(stop + 0.05, words[i + 1]?.[1] ?? Infinity) && inside(i)
                  return (
                    <span
                      key={i} data-i={i} tabIndex={i === tabbable ? 0 : -1} role="button"
                      onPointerDown={(e) => {
                        if (e.button) return
                        e.target.releasePointerCapture?.(e.pointerId)
                        dragging.current = true
                        setFixing(null)
                        setSelection((s) => (e.shiftKey && s ? [s[0], i] : [i, i]))
                        if (inside(i) && !e.shiftKey) onSeek(start)
                      }}
                      onPointerEnter={() => dragging.current && setSelection((s) => (s ? [s[0], i] : [i, i]))}
                      onKeyDown={(e) => { if (e.key === 'Enter') { e.preventDefault(); setSelection((s) => (e.shiftKey && s ? [s[0], i] : [i, i])); if (inside(i)) onSeek(start) } }}
                      onDoubleClick={() => setFixing(i)}
                      className={`cursor-pointer rounded-[3px] py-0.5 ${chosen ? 'bg-ink text-background' : now ? 'bg-marker text-white' : inside(i) ? 'text-ink hover:bg-raised' : 'text-ink3 hover:text-ink2'} ${isCut(i) && inside(i) ? 'line-through decoration-2 decoration-marker !text-ink3' : ''}`}
                    >
                      {text}
                    </span>
                  )
                })}
              </span>
            </p>
          )
        })}
      </div>

      <div className="sticky bottom-0 bg-surface border-t border-line px-3 py-2.5 min-h-[56px] flex flex-wrap items-center gap-1.5">
        {fixing !== null ? (
          <Fix key={fixing} word={words[fixing][0].trim()} onCancel={() => setFixing(null)} onSave={(text) => { onFix(fixing, text); setFixing(null); setSelection(null) }} />
        ) : selection ? (
          <>
            <Action onClick={() => apply({ start: words[from][1] })} disabled={words[from][1] >= clip.end - 1}>Start here</Action>
            <Action onClick={() => apply({ end: words[to][2] })} disabled={words[to][2] <= clip.start + 1}>End here</Action>
            {allCut ? <Action onClick={restore}>Restore</Action> : <Action onClick={cut} disabled={!inside(from) || !inside(to)}>Cut</Action>}
            {count === 1 && <Action onClick={() => setFixing(from)}>Fix word</Action>}
            {count > 1 && words[to][2] - words[from][1] >= 3 && <Action onClick={() => { onAdd(words[from][1], words[to][2]); setSelection(null) }}>New clip</Action>}
          </>
        ) : (
          <p className="text-[13px] text-ink3 px-1">Select words to trim, cut or correct them.</p>
        )}
      </div>
    </div>
  )
}

function Action({ children, ...props }) {
  return <button {...props} className="h-9 px-3 rounded-lg bg-raised border border-line text-[13px] text-ink hover:border-ink3 disabled:opacity-40 disabled:cursor-not-allowed">{children}</button>
}

function Fix({ word, onSave, onCancel }) {
  const [text, setText] = useState(word)
  return (
    <form className="flex gap-1.5 w-full" onSubmit={(e) => { e.preventDefault(); if (text.trim() && text.trim() !== word) onSave(text.trim()); else onCancel() }}>
      <input autoFocus value={text} onChange={(e) => setText(e.target.value)} onKeyDown={(e) => e.key === 'Escape' && onCancel()} aria-label="Correct word" className="input-field h-9 flex-1" />
      <button className="btn-primary h-9">Save</button>
    </form>
  )
}

const NAMES = { hook: 'Opening', payoff: 'Ending', standalone: 'Clear alone' }

function Why({ clip }) {
  return (
    <div className="px-4 py-3.5 border-b border-line">
      <p className="text-[13px] text-ink2 leading-relaxed">{clip.reason}</p>
      {Object.keys(clip.criteria).length > 0 && (
        <dl className="mt-2.5 grid grid-cols-3 gap-4">
          {Object.entries(clip.criteria).map(([key, value]) => (
            <div key={key}>
              <dt className="flex justify-between text-[12px] text-ink3">{NAMES[key] || key}<span className="text-ink2">{value}</span></dt>
              <dd className="mt-1 h-0.5 bg-line"><span className="block h-full bg-ink2" style={{ width: `${value * 10}%` }} /></dd>
            </div>
          ))}
        </dl>
      )}
    </div>
  )
}
