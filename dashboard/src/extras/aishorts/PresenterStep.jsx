import { useEffect, useState } from 'react'
import { api } from '../../config'
import { Field, MissingKey, Problem, Segmented, Working } from '../parts'
import ActorPicker from './ActorPicker'
import VoicePicker from './VoicePicker'

const LONGEST = 1500

export default function PresenterStep({ work, update, keys, has, gallery, busy, error, onOpenSettings, onSubmit }) {
  const { narration, mode, actor, voice, product, share } = work
  const script = work.scripts[work.picked]
  const pictures = script.segments.filter((segment) => segment.broll_prompt).length
  const cost = useEstimate(Math.min(LONGEST, narration.trim().length), mode, pictures)
  return (
    <div className="grid lg:grid-cols-[1fr_340px] gap-5 items-start">
      <div className="space-y-5 min-w-0">
        <section className="panel p-4 sm:p-5">
          <h2 className="text-[15px] font-medium mb-3">Presenter</h2>
          <ActorPicker
            value={actor} onChange={(url) => update({ actor: url })} description={work.actorDescription}
            onDescribe={(text) => update({ actorDescription: text })} falKey={keys.fal} hasKey={has('fal')} onOpenSettings={onOpenSettings}
          />
        </section>
        <section className="panel p-4 sm:p-5">
          <h2 className="text-[15px] font-medium mb-3">Voice</h2>
          {has('elevenlabs') ? (
            <VoicePicker apiKey={keys.elevenlabs} language={product.language} gender={product.actor_gender} value={voice} onChange={(id) => update({ voice: id })} />
          ) : (
            <MissingKey service="ElevenLabs" use="The voice" onOpenSettings={onOpenSettings} />
          )}
        </section>
      </div>
      <section className="panel p-4 sm:p-5 space-y-5 lg:sticky lg:top-4">
        <Field
          label="What the presenter says" rows={9} maxLength={LONGEST} value={narration} onChange={(e) => update({ narration: e.target.value })}
          help="The presenter is not a customer. Do not let them claim that they used the product."
        />
        <Segmented label="Quality" options={[['lowcost', 'Lower cost'], ['premium', 'Premium']]} value={mode} onChange={(v) => update({ mode: v })} />
        <p className="!mt-2 text-[12px] text-ink3">
          {mode === 'premium' ? 'Kling Avatar v2. The whole head moves with the speech.' : 'Hailuo 2.3 Fast with VEED lip sync. Movement repeats every six seconds.'}
        </p>
        {cost && <Cost cost={cost} />}
        <label className={`flex items-start gap-2.5 text-[14px] ${gallery ? 'cursor-pointer' : 'text-ink3'}`}>
          <input type="checkbox" checked={share && gallery} disabled={!gallery} onChange={(e) => update({ share: e.target.checked })} className="mt-1 w-4 h-4 accent-marker" />
          <span>
            Share in the public gallery
            <span className="block text-[12px] text-ink3">
              {gallery ? 'The video, the presenter and the script become public. Anyone can watch them.' : 'Off, because the server has no public bucket (AWS_S3_PUBLIC_BUCKET).'}
            </span>
          </span>
        </label>
        <Problem>{error}</Problem>
        <button type="button" onClick={onSubmit} disabled={!actor || !voice || !narration.trim() || !has('fal') || !has('elevenlabs') || Boolean(busy)} className="btn-primary w-full">
          Make the video
        </button>
        {busy ? <Working>Starting</Working> : (!actor || !voice) && <p className="text-[12px] text-ink3">Choose a presenter and a voice first.</p>}
      </section>
    </div>
  )
}

function Cost({ cost }) {
  return (
    <div className="border-t border-line pt-4 text-[13px]">
      <p className="flex justify-between"><span>Estimated cost</span><span className="font-mono">${cost.total.toFixed(2)}</span></p>
      <ul className="mt-2 space-y-1 text-ink3">
        {cost.items.map((item) => (
          <li key={item.label} className="flex justify-between gap-3"><span>{item.label}</span><span className="font-mono">${item.usd.toFixed(2)}</span></li>
        ))}
      </ul>
      <p className="mt-2 text-[12px] text-ink3">List prices for about {Math.round(cost.seconds)} seconds. Your plan decides the real amount.</p>
    </div>
  )
}

function useEstimate(characters, mode, broll) {
  const [cost, setCost] = useState(null)
  useEffect(() => {
    const abort = new AbortController()
    const timer = setTimeout(() => {
      api(`/api/saasshorts/estimate?characters=${characters}&mode=${mode}&broll=${broll}`, { signal: abort.signal }).then(setCost, () => {})
    }, 250)
    return () => {
      clearTimeout(timer)
      abort.abort()
    }
  }, [characters, mode, broll])
  return cost
}
