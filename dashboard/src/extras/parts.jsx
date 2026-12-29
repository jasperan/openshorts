import { useEffect, useId, useRef, useState } from 'react'
import { Check as CheckIcon, Copy, Loader2, Upload, X } from 'lucide-react'

export function Page({ title, subtitle, action, children }) {
  return (
    <div className="flex-1 overflow-y-auto">
      <div className="max-w-5xl mx-auto px-4 sm:px-6 py-8">
        <div className="flex flex-wrap items-start justify-between gap-x-4 gap-y-2">
          <div>
            <h1 className="text-[22px] font-semibold tracking-[-0.01em]">{title}</h1>
            <p className="mt-1 text-[14px] text-ink2">{subtitle}</p>
          </div>
          {action}
        </div>
        {children}
      </div>
    </div>
  )
}

/** Where you are. Finished steps can be opened again. */
export function Steps({ names, current, onGo }) {
  return (
    <ol className="mt-6 mb-6 flex flex-wrap gap-1" aria-label="Steps">
      {names.map((name, i) => (
        <li key={name}>
          <button
            type="button"
            disabled={i >= current}
            onClick={() => onGo(i)}
            aria-current={i === current ? 'step' : undefined}
            className={`h-8 px-2.5 rounded-lg flex items-center gap-2 text-[13px] transition-colors ${
              i === current ? 'bg-raised text-ink' : i < current ? 'text-ink2 hover:text-ink' : 'text-ink3'
            }`}
          >
            <span className="timecode">{i + 1}</span>
            <span className={i === current ? '' : 'sr-only sm:not-sr-only'}>{name}</span>
          </button>
        </li>
      ))}
    </ol>
  )
}

export function MissingKey({ service, use, onOpenSettings }) {
  return (
    <p className="flex flex-wrap items-center gap-x-3 gap-y-2 text-[13px] text-ink2">
      {use} needs a key for {service}.
      <button type="button" onClick={onOpenSettings} className="btn-quiet h-8 px-3 text-[13px]">Open settings</button>
    </p>
  )
}

export function Problem({ children }) {
  return children ? <p role="alert" className="text-[13px] text-negative break-words">{children}</p> : null
}

export function Working({ children }) {
  return (
    <p role="status" className="flex items-center gap-2 text-[13px] text-ink2">
      <Loader2 size={14} className="animate-spin shrink-0" /> {children}
    </p>
  )
}

export function AiLabelNote() {
  return (
    <p className="text-[13px] text-ink2 leading-relaxed max-w-[70ch]">
      TikTok, Instagram and YouTube require a label on videos that show AI-generated people. Videos published from here
      get that label. If you upload the file yourself, turn the label on in the app.
    </p>
  )
}

export function Segmented({ label, options, value, onChange }) {
  const id = useId()
  return (
    <div>
      <span id={id} className="field-label">{label}</span>
      <div role="group" aria-labelledby={id} className="segmented">
        {options.map(([name, text]) => (
          <button key={name} type="button" aria-pressed={value === name} onClick={() => onChange(name)}>{text}</button>
        ))}
      </div>
    </div>
  )
}

/** A label with an input or a textarea. */
export function Field({ label, help, rows, className = '', ...props }) {
  const id = useId()
  const Tag = rows ? 'textarea' : 'input'
  return (
    <div>
      <label htmlFor={id} className="field-label">{label}</label>
      <Tag id={id} rows={rows} className={`input-field ${rows ? 'leading-relaxed' : 'h-10'} ${className}`} {...props} />
      {help && <p className="mt-1.5 text-[12px] text-ink3">{help}</p>}
    </div>
  )
}

export function CopyButton({ text, children, className = 'btn-quiet h-9' }) {
  const [state, setState] = useState('')
  const copy = async () => {
    try {
      await navigator.clipboard.writeText(text)
      setState('Copied')
    } catch {
      setState('Select the text and copy it')
    }
    setTimeout(() => setState(''), 2000)
  }
  return (
    <button type="button" onClick={copy} className={className}>
      {state === 'Copied' ? <CheckIcon size={14} /> : <Copy size={14} />} <span aria-live="polite">{state || children}</span>
    </button>
  )
}

/** Choose or drop one file. Shows its name, and a preview if it is a picture. */
export function FilePicker({ label, accept, file, onChange, disabled }) {
  const input = useRef(null)
  const [preview, setPreview] = useState('')
  const [over, setOver] = useState(false)
  useEffect(() => {
    if (!file?.type.startsWith('image/')) return undefined
    const url = URL.createObjectURL(file)
    setPreview(url)
    return () => {
      URL.revokeObjectURL(url)
      setPreview('')
    }
  }, [file])

  if (file) {
    return (
      <div className="flex items-center gap-3 rounded-lg border border-line bg-raised p-2.5">
        {preview && <img src={preview} alt="" className="w-12 h-12 rounded object-cover" />}
        <span className="min-w-0 flex-1">
          <span className="block text-[14px] truncate">{file.name}</span>
          <span className="timecode">{(file.size / 1e6).toFixed(1)} MB</span>
        </span>
        <button type="button" onClick={() => onChange(null)} aria-label={`Remove ${file.name}`} className="p-2 text-ink3 hover:text-ink">
          <X size={16} />
        </button>
      </div>
    )
  }
  return (
    <>
      <button
        type="button"
        disabled={disabled}
        onClick={() => input.current.click()}
        onDragOver={(e) => { e.preventDefault(); setOver(true) }}
        onDragLeave={() => setOver(false)}
        onDrop={(e) => { e.preventDefault(); setOver(false); if (e.dataTransfer.files[0]) onChange(e.dataTransfer.files[0]) }}
        className={`w-full min-h-[72px] px-3 rounded-lg border border-dashed flex items-center justify-center gap-2 text-[14px] text-ink2 transition-colors hover:text-ink hover:border-ink3 disabled:opacity-40 ${over ? 'border-ink' : 'border-[#3a3a40]'}`}
      >
        <Upload size={16} className="text-ink3 shrink-0" /> {label}
      </button>
      <input
        ref={input} type="file" accept={accept} hidden
        onChange={(e) => { if (e.target.files[0]) onChange(e.target.files[0]); e.target.value = '' }}
      />
    </>
  )
}

export function ProfileSelect({ profiles, value, onChange }) {
  const id = useId()
  return (
    <div>
      <label htmlFor={id} className="field-label">Upload-Post profile</label>
      <select id={id} value={value} onChange={(e) => onChange(e.target.value)} className="input-field h-10">
        {profiles.map((p) => <option key={p.username}>{p.username}</option>)}
      </select>
    </div>
  )
}
