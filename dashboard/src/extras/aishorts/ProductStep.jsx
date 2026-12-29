import { AiLabelNote, Field, MissingKey, Problem, Segmented, Working } from '../parts'

const STYLES = [['ugc', 'Casual'], ['educational', 'Explainer'], ['shock', 'Surprising fact'], ['story', 'Story'], ['comparison', 'Before and after']]

export default function ProductStep({ work, update, has, busy, error, onOpenSettings, onSubmit }) {
  const { product } = work
  const set = (name, value) => update({ product: { ...product, [name]: value } })
  const ready = product.url.trim() || product.description.trim()
  return (
    <form className="panel p-4 sm:p-6 space-y-5" onSubmit={(e) => { e.preventDefault(); onSubmit() }}>
      <div className="grid md:grid-cols-2 gap-5">
        <Field
          label="Product page" inputMode="url" autoComplete="off" maxLength={2000} placeholder="https://" value={product.url}
          onChange={(e) => set('url', e.target.value)} help="Reads the page and searches the web for the product. A description alone works too."
        />
        <Field
          label={product.url.trim() ? 'Anything to add' : 'Or describe the product'} rows={3} maxLength={4000} value={product.description}
          onChange={(e) => set('description', e.target.value)} placeholder="What it does, who it is for, what it costs"
        />
      </div>
      <div className="grid md:grid-cols-2 gap-5">
        <Segmented label="Language" options={[['en', 'English'], ['es', 'Spanish']]} value={product.language} onChange={(v) => set('language', v)} />
        <Segmented label="Presenter" options={[['any', 'Vary'], ['female', 'Woman'], ['male', 'Man']]} value={product.actor_gender} onChange={(v) => set('actor_gender', v)} />
        <div>
          <label htmlFor="ai-style" className="field-label">Style</label>
          <select id="ai-style" value={product.style} onChange={(e) => set('style', e.target.value)} className="input-field h-10">
            {STYLES.map(([id, label]) => <option key={id} value={id}>{label}</option>)}
          </select>
        </div>
        <Segmented label="Scripts to write" options={[[1, '1'], [2, '2'], [3, '3'], [5, '5']]} value={product.num_scripts} onChange={(v) => set('num_scripts', v)} />
      </div>
      <AiLabelNote />
      <Problem>{error}</Problem>
      {has('gemini') ? (
        <div className="flex flex-wrap items-center gap-3">
          <button disabled={!ready || Boolean(busy)} className="btn-primary">Write scripts</button>
          {busy && <Working>{product.url.trim() ? 'Reading the page, searching the web and writing' : 'Writing'}</Working>}
        </div>
      ) : (
        <MissingKey service="Google Gemini" use="Writing scripts" onOpenSettings={onOpenSettings} />
      )}
    </form>
  )
}
