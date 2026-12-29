import { useState } from 'react'
import { Field, FilePicker, Problem, Working } from '../parts'

export default function VideoSource({ work, update, busy, error, onSource, onSuggest }) {
  const [file, setFile] = useState(null)
  const [link, setLink] = useState('')
  const choose = (next) => {
    setFile(next)
    onSource(next)
  }
  return (
    <div className="grid md:grid-cols-[1.4fr_1fr] gap-5 items-start">
      <section className="panel p-4 sm:p-6 space-y-4">
        <h2 className="text-[15px] font-medium">Start from the video</h2>
        <p className="text-[13px] text-ink2 leading-relaxed">It is transcribed on this computer, and the local model suggests titles from what is said. No key needed.</p>
        <FilePicker label="Choose or drop a video" accept="video/*,.mkv" file={file} onChange={choose} disabled={busy === 'titles'} />
        {!file && (
          <form className="flex items-end gap-2" onSubmit={(e) => { e.preventDefault(); onSource(link.trim()) }}>
            <div className="flex-1 min-w-0">
              <Field label="Or paste a link" inputMode="url" autoComplete="off" maxLength={2000} placeholder="https://" value={link} onChange={(e) => setLink(e.target.value)} />
            </div>
            <button disabled={!link.trim() || Boolean(busy)} className="btn-quiet">Use link</button>
          </form>
        )}
        <Problem>{error}</Problem>
        {busy === 'upload' && <Working>Copying the video</Working>}
        {busy === 'titles' && <Working>Transcribing and writing titles. A long video takes a few minutes.</Working>}
        <button type="button" onClick={onSuggest} disabled={!work.hasVideo || Boolean(busy)} className="btn-primary">Suggest titles</button>
      </section>
      <section className="panel p-4 sm:p-6 space-y-4">
        <h2 className="text-[15px] font-medium">Only make a thumbnail</h2>
        <p className="text-[13px] text-ink2 leading-relaxed">Write the title yourself. Without the video there are no suggestions, no chapters and no publishing.</p>
        <button type="button" onClick={() => update({ step: 1, session: '', hasVideo: false, titles: [] })} disabled={Boolean(busy)} className="btn-quiet">Continue without a video</button>
      </section>
    </div>
  )
}
