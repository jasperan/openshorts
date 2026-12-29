import { useEffect, useState } from 'react'
import { Download } from 'lucide-react'
import { api, getApiUrl } from '../config'
import { CopyButton, Page, Problem, Working } from './parts'

export default function UGCGallery() {
  const mine = useList('/api/saasshorts/videos')
  const shared = useList('/api/saasshorts/gallery?limit=100')
  return (
    <Page
      title="Finished videos" subtitle="Videos made with AI Shorts. They stay on this computer unless you share them."
      action={<a href="#/ai-shorts" className="btn-quiet h-9">Back to AI Shorts</a>}
    >
      <section className="mt-6 space-y-3">
        <Problem>{mine.error}</Problem>
        {!mine.data && !mine.error && <Working>Loading</Working>}
        {mine.data?.videos.length === 0 && <p className="panel p-6 text-[14px] text-ink2">No videos yet. <a href="#/ai-shorts" className="underline text-ink">Make one</a></p>}
        <Grid videos={mine.data?.videos} />
      </section>
      {(shared.error || shared.data?.configured) && (
        <section className="mt-10 space-y-3">
          <div className="flex flex-wrap items-baseline justify-between gap-2">
            <h2 className="text-[17px] font-semibold">Public gallery</h2>
            <a href={getApiUrl('/gallery')} target="_blank" rel="noreferrer" className="text-[13px] underline text-ink2 hover:text-ink">Open the public page</a>
          </div>
          <Problem>{shared.error}</Problem>
          {shared.data?.videos.length === 0 && <p className="text-[14px] text-ink2">Nothing is shared.</p>}
          <Grid videos={shared.data?.videos} />
        </section>
      )}
    </Page>
  )
}

function useList(path) {
  const [state, setState] = useState({ data: null, error: '' })
  useEffect(() => {
    let stopped = false
    api(path).then(
      (data) => !stopped && setState({ data, error: '' }),
      (e) => !stopped && setState({ data: null, error: e.message }),
    )
    return () => { stopped = true }
  }, [path])
  return state
}

function Grid({ videos }) {
  if (!videos?.length) return null
  return (
    <ul className="grid grid-cols-2 sm:grid-cols-3 lg:grid-cols-4 gap-3 sm:gap-4">
      {videos.map((video) => (
        <li key={video.video_id} className="panel overflow-hidden flex flex-col">
          <video src={getApiUrl(video.video_url)} poster={getApiUrl(video.actor_url)} controls playsInline preload="none" aria-label={video.title} className="w-full aspect-[9/16] bg-black object-cover" />
          <div className="p-3 flex-1 flex flex-col gap-1">
            <h3 className="text-[14px] font-medium line-clamp-2 break-words">{video.title || 'Untitled'}</h3>
            <p className="timecode">{Math.round(video.duration)} s{video.shared ? ', shared' : ''}</p>
            <div className="mt-auto pt-2 flex flex-wrap gap-x-4 gap-y-1.5 text-[13px]">
              <a href={getApiUrl(video.video_url)} download={`${video.title || 'video'}.mp4`} className="flex items-center gap-1.5 text-ink2 hover:text-ink"><Download size={14} /> Download</a>
              {video.caption && <CopyButton text={[video.caption, video.hashtags.join(' ')].join('\n\n')} className="flex items-center gap-1.5 text-ink2 hover:text-ink">Caption</CopyButton>}
            </div>
          </div>
        </li>
      ))}
    </ul>
  )
}
