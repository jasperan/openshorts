import { useCallback, useEffect, useState } from 'react'
import { api, getApiUrl } from '../../config'
import { useTask } from '../hooks'
import { Field, FilePicker, MissingKey, Problem, Working } from '../parts'

const COUNT = 3

export default function ActorPicker({ value, onChange, description, onDescribe, falKey, hasKey, onOpenSettings }) {
  const [actors, setActors] = useState(null)
  const [note, setNote] = useState('')
  const { busy, error, run } = useTask()

  const load = useCallback(async () => {
    const { images, problem } = await api('/api/saasshorts/actor-gallery')
    setActors(images)
    setNote(problem || '')
  }, [])
  useEffect(() => {
    load().catch((e) => { setActors([]); setNote(e.message) })
  }, [load])

  const generate = () =>
    run('generate', async () => {
      const { failed } = await api('/api/saasshorts/actor-options', {
        method: 'POST', headers: { 'X-Fal-Key': falKey }, json: { actor_description: description, num_options: COUNT },
      })
      await load()
      if (failed) setNote(`${failed} of ${COUNT} pictures could not be made.`)
    })

  const upload = (file) =>
    file && run('upload', async () => {
      const body = new FormData()
      body.append('file', file)
      const { url } = await api('/api/saasshorts/actor-upload', { method: 'POST', body })
      await load()
      onChange(url)
    })

  return (
    <div className="space-y-4">
      {actors?.length > 0 && (
        <fieldset>
          <legend className="sr-only">Choose a presenter</legend>
          <div className="grid grid-cols-3 sm:grid-cols-5 gap-2 max-h-[340px] overflow-y-auto p-1 -m-1 scroll-thin">
            {actors.map((actor, i) => (
              <label key={actor.url} title={actor.description} className="relative cursor-pointer">
                <input type="radio" name="actor" checked={value === actor.url} onChange={() => onChange(actor.url)} className="peer sr-only" />
                <img
                  src={getApiUrl(actor.url)} alt={actor.description || `Presenter ${i + 1}`} loading="lazy"
                  className="w-full aspect-[9/16] object-cover rounded-lg border-2 border-transparent peer-checked:border-marker peer-hover:border-ink3 peer-focus-visible:outline peer-focus-visible:outline-2 peer-focus-visible:outline-ink"
                />
              </label>
            ))}
          </div>
        </fieldset>
      )}
      <Field label="Describe a new presenter" rows={2} maxLength={600} value={description} onChange={(e) => onDescribe(e.target.value)} placeholder="Age, hair, clothing" />
      <div className="grid sm:grid-cols-2 gap-3 items-center">
        {hasKey ? (
          <button type="button" onClick={generate} disabled={Boolean(busy) || description.trim().length < 3} className="btn-quiet min-h-[48px] h-auto whitespace-normal">
            Make {COUNT} pictures, about ${(COUNT * 0.03).toFixed(2)}
          </button>
        ) : (
          <MissingKey service="fal.ai" use="Making pictures and the video" onOpenSettings={onOpenSettings} />
        )}
        <FilePicker label="Use your own picture" accept="image/png,image/jpeg,image/webp" file={null} onChange={upload} disabled={Boolean(busy)} />
      </div>
      <p className="text-[12px] text-ink3">Only use a picture of a real person if they agreed to it.</p>
      {busy && <Working>{busy === 'upload' ? 'Checking the picture' : 'Making pictures'}</Working>}
      <Problem>{error || note}</Problem>
    </div>
  )
}
