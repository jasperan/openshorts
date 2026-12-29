import { ArrowRight, ChevronDown } from 'lucide-react'

const PARTS = { hook: 'Opening', problem: 'Problem', solution: 'Product', demo: 'Demo', cta: 'Call to action' }

export default function ScriptStep({ work, update, onPick }) {
  return (
    <div className="space-y-5">
      <Research analysis={work.analysis} research={work.research} />
      <fieldset>
        <legend className="text-[17px] font-semibold mb-3">Choose a script</legend>
        <div className="grid lg:grid-cols-2 gap-3">
          {work.scripts.map((script, i) => (
            <label
              key={i}
              className={`panel p-4 cursor-pointer transition-colors has-[:focus-visible]:outline has-[:focus-visible]:outline-2 has-[:focus-visible]:outline-ink2 ${
                work.picked === i ? 'border-ink3 bg-raised' : 'hover:border-ink3'
              }`}
            >
              <span className="flex items-start gap-3">
                <input type="radio" name="script" checked={work.picked === i} onChange={() => onPick(i)} className="mt-1 w-4 h-4 accent-marker" />
                <span className="min-w-0">
                  <span className="block text-[15px] font-medium">{script.title}</span>
                  {script.hook_text && <span className="block mt-0.5 text-[13px] text-ink2">On screen: {script.hook_text}</span>}
                </span>
              </span>
              <span className="mt-3 block space-y-2.5">
                {script.segments.map((segment, j) => (
                  <span key={j} className="grid sm:grid-cols-[92px_1fr] gap-x-3 text-[14px] leading-relaxed">
                    <span className="text-[12px] text-ink3 sm:pt-0.5">{PARTS[segment.type]}</span>
                    <span>
                      {segment.narration}
                      {segment.broll_prompt && <span className="block text-[12px] text-ink3">Picture: {segment.broll_prompt}</span>}
                    </span>
                  </span>
                ))}
              </span>
            </label>
          ))}
        </div>
      </fieldset>
      <div className="flex justify-end">
        <button type="button" onClick={() => update({ step: 2 })} className="btn-primary">Choose a presenter <ArrowRight size={16} /></button>
      </div>
    </div>
  )
}

function Research({ analysis, research }) {
  const lists = [
    ['Problems it solves', analysis.problems.map((p) => `${p.problem} (${p.source})`)],
    ['Features', analysis.features],
    ['Competitors', analysis.competitors.map((c) => `${c.name}: ${c.comparison}`)],
  ].filter(([, items]) => items.length)
  return (
    <details className="panel group">
      <summary className="px-4 py-3 flex items-start gap-2 cursor-pointer list-none [&::-webkit-details-marker]:hidden">
        <ChevronDown size={16} className="mt-1 shrink-0 text-ink3 -rotate-90 group-open:rotate-0 transition-transform" />
        <span className="min-w-0">
          <span className="block text-[15px] font-medium">{analysis.product_name}</span>
          <span className="block text-[13px] text-ink2">{analysis.one_liner}</span>
        </span>
      </summary>
      <div className="px-4 pb-4 space-y-4 text-[14px] leading-relaxed">
        <p className="text-[13px] text-ink3">Written by Gemini. Check facts before you publish them.</p>
        <div className="grid md:grid-cols-3 gap-5">
          {lists.map(([name, items]) => (
            <section key={name}>
              <h3 className="text-[13px] text-ink2 mb-1.5">{name}</h3>
              <ul className="space-y-1.5">{items.map((item, i) => <li key={i} className="break-words">{item}</li>)}</ul>
            </section>
          ))}
        </div>
        {research?.summary && (
          <section>
            <h3 className="text-[13px] text-ink2 mb-1.5">From the web search</h3>
            <p className="whitespace-pre-line max-w-[75ch] break-words">{research.summary}</p>
          </section>
        )}
        {research?.sources.length > 0 && (
          <section>
            <h3 className="text-[13px] text-ink2 mb-1.5">Sources</h3>
            <ul className="flex flex-wrap gap-x-4 gap-y-1">
              {research.sources.map((source, i) => (
                <li key={i} className="min-w-0 max-w-full truncate">
                  <a href={source.url} target="_blank" rel="noreferrer" className="underline underline-offset-2">{source.title || source.url}</a>
                </li>
              ))}
            </ul>
          </section>
        )}
      </div>
    </details>
  )
}
