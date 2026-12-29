import { useEffect, useRef, useState } from 'react'
import { StylePicker } from './captions'
import { Check } from './Home'

const LAYOUTS = [['auto', 'Auto'], ['speaker', 'Speaker'], ['split', 'Split'], ['fit', 'Whole']]
const LAYOUT_HELP = {
  auto: 'Stacks two people when both talk, otherwise follows whoever is speaking.',
  speaker: 'One person fills the screen. Cuts to whoever is speaking.',
  split: 'Two people, one above the other. Needs two faces in the picture.',
  fit: 'The whole picture over a blurred copy. Good for slides and wide shots.',
}

export default function LookPanel({ clip, system, onChange }) {
  return (
    <div className="p-4 space-y-6">
      <div>
        <span className="field-label">Framing</span>
        <div className="segmented">
          {LAYOUTS.map(([id, label]) => <button key={id} aria-pressed={clip.layout === id} onClick={() => onChange({ layout: id })}>{label}</button>)}
        </div>
        <p className="mt-2 text-[13px] text-ink3">{LAYOUT_HELP[clip.layout]}</p>
      </div>

      <div>
        <span className="field-label">Captions</span>
        <StylePicker styles={system.styles} value={clip.style} onChange={(style) => onChange({ style })} />
      </div>

      <DelayedField
        label="Opening line" value={clip.hook} maxLength={120} placeholder="Nothing on screen"
        help="Shown for the first three and a half seconds. Leave it empty for none." onSave={(hook) => onChange({ hook })}
      />

      <Check checked={!clip.keep_pauses} onChange={(on) => onChange({ keep_pauses: !on })} label="Cut long pauses" />

      <Dub clip={clip} system={system} onChange={onChange} />
    </div>
  )
}

function Dub({ clip, system, onChange }) {
  const [language, setLanguage] = useState(clip.dub?.language || '')
  const [voice, setVoice] = useState(clip.dub?.voice || 'female')
  const changed = language !== (clip.dub?.language || '') || (language && voice !== clip.dub?.voice)
  return (
    <div>
      <span className="field-label">Voice</span>
      <div className="flex gap-2">
        <select value={language} onChange={(e) => setLanguage(e.target.value)} aria-label="Dubbing language" className="input-field h-10">
          <option value="">Original</option>
          {Object.entries(system.dub_languages).sort((a, b) => a[1].localeCompare(b[1])).map(([code, name]) => <option key={code} value={code}>{name}</option>)}
        </select>
        {language && (
          <select value={voice} onChange={(e) => setVoice(e.target.value)} aria-label="Dubbing voice" className="input-field h-10 !w-28">
            <option value="female">Female</option>
            <option value="male">Male</option>
          </select>
        )}
        {changed && <button onClick={() => onChange({ dub: language ? { language, voice } : null })} className="btn-primary">Apply</button>}
      </div>
      <p className="mt-2 text-[13px] text-ink3 leading-relaxed">
        {language ? 'One voice speaks for everyone. Your model translates here. The translated text goes to Microsoft, which returns the voice.' : 'Dub the clip into another language, captions included.'}
      </p>
    </div>
  )
}

/** Saves when the user stops typing, or leaves the field. */
export function DelayedField({ label, value, onSave, help, rows, ...props }) {
  const [text, setText] = useState(value)
  const saved = useRef(value)
  const save = useRef(onSave)
  const latest = useRef(value)
  useEffect(() => { save.current = onSave }, [onSave])
  const flush = () => {
    if (latest.current !== saved.current) {
      saved.current = latest.current
      save.current(latest.current)
    }
  }
  const timer = useRef(0)
  useEffect(() => () => { clearTimeout(timer.current); flush() }, [])
  const change = (e) => {
    latest.current = e.target.value
    setText(e.target.value)
    clearTimeout(timer.current)
    timer.current = setTimeout(flush, 800)
  }
  const Field = rows ? 'textarea' : 'input'
  return (
    <label className="block">
      <span className="field-label">{label}</span>
      <Field {...props} rows={rows} value={text} onChange={change} onBlur={flush} className={`input-field ${rows ? 'leading-relaxed resize-y' : 'h-10'}`} />
      {help && <span className="block mt-2 text-[13px] text-ink3">{help}</span>}
    </label>
  )
}
