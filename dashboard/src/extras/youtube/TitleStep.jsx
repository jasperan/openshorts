import { useState } from 'react'
import { ArrowRight } from 'lucide-react'
import { api } from '../../config'
import { Field, Problem, Working } from '../parts'

const LONGEST = 100

export default function TitleStep({ work, update, busy, error, run, onNext }) {
  const [wish, setWish] = useState('')
  const refine = (event) => {
    event.preventDefault()
    run('refine', async () => {
      const { titles } = await api('/api/thumbnail/titles', { method: 'POST', json: { session_id: work.session, message: wish } })
      update({ titles, recommended: [] })
      setWish('')
    })
  }
  return (
    <div className="space-y-5 max-w-3xl">
      {work.titles.length > 0 && (
        <>
          <fieldset>
            <legend className="text-[15px] font-medium mb-3">Suggestions</legend>
            <div className="panel divide-y divide-line">
              {work.titles.map((title, i) => {
                const reason = work.recommended.find((r) => r.index === i)?.reason
                return (
                  <label key={title} className="flex items-start gap-3 px-4 py-3 cursor-pointer hover:bg-raised">
                    <input type="radio" name="title" checked={work.title === title} onChange={() => update({ title })} className="mt-1 w-4 h-4 shrink-0 accent-marker" />
                    <span className="min-w-0">
                      <span className="block text-[15px] break-words">{title}</span>
                      {reason && <span className="block mt-0.5 text-[13px] text-ink2">Suggested: {reason}</span>}
                    </span>
                  </label>
                )
              })}
            </div>
          </fieldset>
          <form onSubmit={refine} className="flex items-end gap-2">
            <div className="flex-1 min-w-0">
              <Field label="Ask for a change" maxLength={1000} placeholder="Shorter, and name the tool" value={wish} onChange={(e) => setWish(e.target.value)} />
            </div>
            <button disabled={!wish.trim() || Boolean(busy)} className="btn-quiet">Rewrite</button>
          </form>
          {busy === 'refine' && <Working>Writing new titles</Working>}
        </>
      )}
      <Field
        label="Title" maxLength={LONGEST} value={work.title} onChange={(e) => update({ title: e.target.value })}
        help={`${work.title.length} of ${LONGEST} characters. Many screens cut titles after about 70.`}
      />
      <Problem>{error}</Problem>
      <button type="button" onClick={onNext} disabled={!work.title.trim() || Boolean(busy)} className="btn-primary">Use this title <ArrowRight size={16} /></button>
    </div>
  )
}
