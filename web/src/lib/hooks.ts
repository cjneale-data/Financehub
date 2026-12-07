import { useCallback, useEffect, useState } from 'react'
import { get } from './api'

/** Fetch JSON from the local API. `reload()` refetches; `set` lets callers update optimistically. */
export function useApi<T = any>(path: string | null) {
  const [data, setData] = useState<T | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [tick, setTick] = useState(0)
  useEffect(() => {
    if (!path) return
    let live = true
    get<T>(path).then(d => live && (setData(d), setError(null))).catch(e => live && setError(String(e)))
    return () => { live = false }
  }, [path, tick])
  const reload = useCallback(() => setTick(t => t + 1), [])
  return { data, error, reload, set: setData }
}

export function useMedia(q: string) {
  const [m, setM] = useState(() => window.matchMedia(q).matches)
  useEffect(() => {
    const mq = window.matchMedia(q)
    const f = () => setM(mq.matches)
    mq.addEventListener('change', f)
    return () => mq.removeEventListener('change', f)
  }, [q])
  return m
}

export function useHashRoute(): [string, (r: string) => void] {
  const read = () => window.location.hash.replace(/^#\/?/, '') || 'home'
  const [r, setR] = useState(read)
  useEffect(() => {
    const f = () => setR(read())
    window.addEventListener('hashchange', f)
    return () => window.removeEventListener('hashchange', f)
  }, [])
  return [r, (to: string) => { window.location.hash = '/' + to }]
}
