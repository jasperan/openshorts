import { useState } from 'react'
import { ArrowRight, Download } from 'lucide-react'
import { api, getApiUrl } from '../../config'
import { Field, FilePicker, MissingKey, Problem, Segmented, Working } from '../parts'

const PICTURES = 'image/png,image/jpeg,image/webp'

export default function ThumbnailStep({ work, update, keys, hasKey, busy, error, run, onOpenSettings }) {
  const [face, setFace] = useState(null)
  const [background, setBackground] = useState(null)
  const [wishes, setWishes] = useState('')
  const [count, setCount] = useState(3)
  const [note, setNote] = useState('')

  const generate = () =>
    run('thumbnails', async () => {
      setNote('')
      const body = new FormData()
      Object.entries({ session_id: work.session, title: work.title, extra_prompt: wishes, count, face, background }).forEach(([name, value]) => value && body.append(name, value))
      const { thumbnails, failed } = await api('/api/thumbnail/generate', { method: 'POST', headers: { 'X-Gemini-Key': keys.gemini }, body })
      update({ thumbnails: [...thumbnails, ...work.thumbnails], thumbnail: thumbnails[0] })
      if (failed) setNote(`${failed} of ${count} could not be made.`)
    })

  return (
    <div className="grid md:grid-cols-[320px_1fr] gap-5 items-start">
      <section className="panel p-4 sm:p-5 space-y-4">
        <p className="text-[15px] font-medium break-words">{work.title}</p>
        <div>
          <span className="field-label">Person to show, optional</span>
          <FilePicker label="Choose a photo" accept={PICTURES} file={face} onChange={setFace} />
        </div>
        <div>
          <span className="field-label">Background, optional</span>
          <FilePicker label="Choose a picture" accept={PICTURES} file={background} onChange={setBackground} />
        </div>
        <Field label="Instructions, optional" rows={3} maxLength={1000} value={wishes} onChange={(e) => setWishes(e.target.value)} placeholder="Dark background, red text" />
        <Segmented label="How many" options={[1, 2, 3, 4].map((n) => [n, String(n)])} value={count} onChange={setCount} />
        {hasKey ? (
          <button type="button" onClick={generate} disabled={Boolean(busy)} className="btn-primary w-full">{work.thumbnails.length ? 'Make more' : 'Make thumbnails'}</button>
        ) : (
          <MissingKey service="Google Gemini" use="Making thumbnails" onOpenSettings={onOpenSettings} />
        )}
        <p className="text-[12px] text-ink3">Google bills your key for every picture.</p>
      </section>
      <section className="space-y-4 min-w-0">
        <Problem>{error || note}</Problem>
        {busy === 'thumbnails' && <Working>Making thumbnails. This can take a minute.</Working>}
        {work.thumbnails.length > 0 ? (
          <fieldset>
            <legend className="field-label">Choose one</legend>
            <div className="grid sm:grid-cols-2 gap-4">
              {work.thumbnails.map((url, i) => (
                <div key={url}>
                  <label className="block cursor-pointer">
                    <input type="radio" name="thumbnail" checked={work.thumbnail === url} onChange={() => update({ thumbnail: url })} className="peer sr-only" />
                    <img
                      src={getApiUrl(url)} alt={`Thumbnail ${i + 1}`}
                      className="w-full aspect-video object-cover rounded-lg border-2 border-line peer-checked:border-marker peer-focus-visible:outline peer-focus-visible:outline-2 peer-focus-visible:outline-ink"
                    />
                  </label>
                  <a href={getApiUrl(url)} download={`thumbnail-${i + 1}.jpg`} className="mt-1.5 inline-flex items-center gap-1.5 text-[13px] text-ink2 hover:text-ink"><Download size={14} /> Download</a>
                </div>
              ))}
            </div>
          </fieldset>
        ) : (
          !busy && <p className="panel p-6 text-[14px] text-ink2">Thumbnails appear here. You can also continue without one.</p>
        )}
        <button type="button" onClick={() => update({ step: 3 })} disabled={Boolean(busy)} className={work.thumbnail ? 'btn-primary' : 'btn-quiet'}>
          {work.thumbnail ? 'Use this thumbnail' : 'Continue without a thumbnail'} <ArrowRight size={16} />
        </button>
      </section>
    </div>
  )
}
