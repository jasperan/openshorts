import { lazy, Suspense, useCallback, useEffect, useState } from 'react'
import { Settings as SettingsIcon } from 'lucide-react'
import { api } from './config'
import { useKeys } from './useKeys'
import Home from './studio/Home'
import Project from './studio/Project'
import Settings from './studio/Settings'

const SaaShortsTab = lazy(() => import('./extras/SaaShortsTab'))
const ThumbnailStudio = lazy(() => import('./extras/ThumbnailStudio'))
const UGCGallery = lazy(() => import('./extras/UGCGallery'))

const NAV = [
  { path: '', label: 'Clips' },
  { path: 'ai-shorts', label: 'AI Shorts' },
  { path: 'youtube', label: 'YouTube' },
]

const readHash = () => window.location.hash.replace(/^#\/?/, '').split('/')

export default function App() {
  const [route, setRoute] = useState(readHash)
  const [system, setSystem] = useState(null)
  const [offline, setOffline] = useState('')
  const { keys, setKey } = useKeys()

  useEffect(() => {
    const onHash = () => setRoute(readHash())
    window.addEventListener('hashchange', onHash)
    return () => window.removeEventListener('hashchange', onHash)
  }, [])

  const loadSystem = useCallback(
    () => api('/api/system').then((data) => { setSystem(data); setOffline('') }, (error) => setOffline(error.message)),
    [],
  )
  useEffect(() => {
    loadSystem()
  }, [loadSystem, route])

  const go = useCallback((path) => { window.location.hash = `/${path}` }, [])
  const openSettings = useCallback(() => go('settings'), [go])
  const [page, id, clip] = route
  const section = page === 'p' ? '' : page === 'gallery' ? 'ai-shorts' : page

  return (
    <div className={`min-h-dvh flex flex-col ${page === 'p' ? 'lg:h-dvh lg:overflow-hidden' : ''}`}>
      <header className="h-14 shrink-0 border-b border-line flex items-center gap-2 sm:gap-6 px-3 sm:px-5">
        <a href="#/" className="flex items-center gap-2.5 text-[15px] font-semibold" aria-label="OpenShorts, all clips">
          <img src="/logo.svg" alt="" className="w-7 h-7" />
          <span className="hidden sm:inline">OpenShorts</span>
        </a>
        <nav className="flex items-center gap-0.5 sm:gap-1" aria-label="Main">
          {NAV.map((item) => (
            <a
              key={item.path}
              href={`#/${item.path}`}
              aria-current={section === item.path ? 'page' : undefined}
              className={`h-9 px-2.5 sm:px-3 rounded-lg flex items-center text-[13px] whitespace-nowrap transition-colors ${section === item.path ? 'bg-raised text-ink' : 'text-ink2 hover:text-ink'}`}
            >
              {item.label}
            </a>
          ))}
        </nav>
        <a
          href="#/settings"
          aria-label="Settings"
          aria-current={section === 'settings' ? 'page' : undefined}
          className={`ml-auto h-9 w-9 rounded-lg flex items-center justify-center transition-colors ${section === 'settings' ? 'bg-raised text-ink' : 'text-ink2 hover:text-ink'}`}
        >
          <SettingsIcon size={17} />
        </a>
      </header>

      {offline && <p role="alert" className="px-5 py-2.5 border-b border-line text-[13px] text-negative">{offline}</p>}

      <main className="flex-1 min-h-0 flex flex-col">
        <Suspense fallback={null}>
          {page === 'p' && id ? (
            <Project key={id} id={id} clipId={clip} system={system} keys={keys} go={go} />
          ) : page === 'settings' ? (
            <Settings system={system} keys={keys} setKey={setKey} onRefresh={loadSystem} />
          ) : page === 'ai-shorts' ? (
            <SaaShortsTab keys={keys} onOpenSettings={openSettings} />
          ) : page === 'gallery' ? (
            <UGCGallery keys={keys} onOpenSettings={openSettings} />
          ) : page === 'youtube' ? (
            <ThumbnailStudio keys={keys} onOpenSettings={openSettings} />
          ) : (
            <Home system={system} go={go} />
          )}
        </Suspense>
      </main>
    </div>
  )
}
