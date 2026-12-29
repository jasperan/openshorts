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

/** One caption drawn with the measurements the renderer uses. `--u` is the size of one output pixel (1080 wide). */
export function CaptionLine({ words, spoken, style, language }) {
  const space = UNSPACED.includes(language) ? '' : ' '
  return (
    <span
      lang={language}
      dir={RIGHT_TO_LEFT.includes(language) ? 'rtl' : undefined}
      style={{
        fontFamily: `"${FAMILY[style.font]}"`,
        fontWeight: style.weight,
        fontSize: u(style.size),
        lineHeight: 1.3,
        color: style.color,
        display: 'inline-block',
        maxWidth: u(900),
        textWrap: 'balance',
        paintOrder: 'stroke fill',
        WebkitTextStroke: style.stroke ? `${u(style.stroke * 2)} #000` : undefined,
        filter: style.plate ? undefined : `drop-shadow(0 ${u(4)} ${u(8)} rgba(0,0,0,.75))`,
      }}
    >
      {style.plate && (
        <span style={{ background: style.plate, borderRadius: u(14), padding: `${u(5)} ${u(22)}`, margin: `0 ${u(-22)}`, boxDecorationBreak: 'clone', WebkitBoxDecorationBreak: 'clone' }}>
          {words.slice(0, spoken + 1).join(space)}
        </span>
      )}
      {style.plate && <span style={{ visibility: 'hidden' }}>{space}{words.slice(spoken + 1).join(space)}</span>}
      {!style.plate && words.map((word, i) => {
        const active = i === spoken
        return (
          <span key={i}>
            {i > 0 && space}
            <span
              style={{
                display: 'inline-block',
                opacity: i > spoken ? style.ahead : 1,
                color: active && style.active ? style.active : undefined,
                WebkitTextStroke: active && style.box ? '0' : undefined,
                background: active && style.box ? style.box : undefined,
                borderRadius: style.box ? u(14) : undefined,
                margin: active && style.box ? `0 ${u(-12)}` : undefined,
                padding: active && style.box ? `0 ${u(12)}` : undefined,
              }}
            >
              {word}
            </span>
          </span>
        )
      })}
    </span>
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
