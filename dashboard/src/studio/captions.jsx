import { useEffect, useRef, useState } from 'react'

const FAMILY = {
  'InterTight.ttf': 'Inter Tight',
  'Montserrat.ttf': 'Montserrat',
  'InstrumentSerif.ttf': 'Instrument Serif',
  'JetBrainsMono.ttf': 'JetBrains Mono',
}

const RIGHT_TO_LEFT = ['ar', 'fa', 'he', 'ur', 'yi']
const UNSPACED = ['ja', 'zh', 'yue', 'th', 'lo', 'km', 'my']

const u = (pixels) => `calc(${pixels} * var(--u))`

/**
 * One caption drawn with the measurements the renderer uses. `--u` is the size of one output pixel (1080 wide).
 * `lines` and `size` come from the renderer, so the preview breaks lines where the file does.
 */
export function CaptionLine({ words, spoken, style, language, lines = [words.map((_, i) => i)], size = style.size }) {
  const space = UNSPACED.includes(language) ? '' : ' '
  return (
    <span
      lang={language}
      dir={RIGHT_TO_LEFT.includes(language) ? 'rtl' : undefined}
      style={{
        fontFamily: `"${FAMILY[style.font]}"`,
        fontWeight: style.weight,
        fontSize: u(size),
        lineHeight: 1.3,
        color: style.color,
        display: 'inline-block',
        whiteSpace: 'nowrap',
        paintOrder: 'stroke fill',
        WebkitTextStroke: style.stroke ? `${u(style.stroke * 2)} #000` : undefined,
        filter: style.plate ? undefined : `drop-shadow(0 ${u(4)} ${u(8)} rgba(0,0,0,.75))`,
      }}
    >
      {lines.map((line) => (
        <span key={line[0]} style={{ display: 'block' }}>
          {style.plate ? <Plate words={line.map((i) => words[i])} shown={spoken - line[0] + 1} color={style.plate} space={space} /> : line.map((i) => (
            <span key={i}>
              {i > line[0] && space}
              <span style={{ display: 'inline-block', opacity: i > spoken ? style.ahead : 1, ...(i === spoken && highlight(style)) }}>{words[i]}</span>
            </span>
          ))}
        </span>
      ))}
    </span>
  )
}

function highlight(style) {
  if (!style.box) return { color: style.active || undefined }
  return { WebkitTextStroke: '0', background: style.box, borderRadius: u(14), margin: `0 ${u(-12)}`, padding: `0 ${u(12)}` }
}

function Plate({ words, shown, color, space }) {
  return (
    <>
      {shown > 0 && <span style={{ background: color, borderRadius: u(14), padding: `${u(5)} ${u(22)}`, margin: `0 ${u(-22)}` }}>{words.slice(0, shown).join(space)}</span>}
      <span style={{ visibility: 'hidden' }}>{shown > 0 && space}{words.slice(Math.max(0, shown)).join(space)}</span>
    </>
  )
}

/** A small animated sample for the style picker. */
export function StyleSample({ style }) {
  const words = style.upper ? ['SAY', 'IT', 'ONCE'] : ['Say', 'it', 'once']
  const [spoken, setSpoken] = useState(1)
  const timer = useRef(0)
  useEffect(() => () => clearInterval(timer.current), [])
  return (
    <span
      className="flex items-center justify-center h-full w-full overflow-hidden"
      style={{ '--u': '0.235px' }}
      onMouseEnter={() => { timer.current = setInterval(() => setSpoken((n) => (n + 1) % 3), 320) }}
      onMouseLeave={() => { clearInterval(timer.current); setSpoken(1) }}
    >
      {style.id === 'none' ? <span className="text-[13px] text-ink3">No captions</span> : <CaptionLine words={words} spoken={spoken} style={style} />}
    </span>
  )
}

export function StylePicker({ styles, value, onChange }) {
  return (
    <div className="grid grid-cols-2 gap-2" role="radiogroup" aria-label="Caption style">
      {styles.map((style) => (
        <button
          key={style.id}
          type="button"
          role="radio"
          aria-checked={value === style.id}
          onClick={() => onChange(style.id)}
          className={`rounded-lg border overflow-hidden text-left transition-colors ${value === style.id ? 'border-ink' : 'border-line hover:border-ink3'}`}
        >
          <span className="block h-14 bg-[linear-gradient(160deg,#3b4048,#23262b)]"><StyleSample style={style} /></span>
          <span className="block px-2.5 py-1.5 text-[12px] text-ink2 bg-raised">{style.label}</span>
        </button>
      ))}
    </div>
  )
}
