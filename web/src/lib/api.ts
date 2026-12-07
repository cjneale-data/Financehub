// Thin client for the local API. Writes carry X-CFO so other websites can't trigger them.
export async function get<T = any>(path: string): Promise<T> {
  const r = await fetch(`/api/${path}`)
  if (!r.ok) throw new Error(`${r.status} ${await r.text()}`)
  return r.json()
}

export async function send<T = any>(method: 'POST' | 'PUT' | 'PATCH' | 'DELETE', path: string, body?: unknown): Promise<T> {
  const r = await fetch(`/api/${path}`, {
    method,
    headers: { 'Content-Type': 'application/json', 'X-CFO': '1' },
    body: body === undefined ? undefined : JSON.stringify(body),
  })
  if (!r.ok) throw new Error((await r.json().catch(() => ({}))).detail ?? `${r.status}`)
  return r.json()
}

const usd0 = new Intl.NumberFormat('en-US', { style: 'currency', currency: 'USD', maximumFractionDigits: 0 })
const usd2 = new Intl.NumberFormat('en-US', { style: 'currency', currency: 'USD', minimumFractionDigits: 2 })

export const money = (x: number | null | undefined, cents = false) =>
  x === null || x === undefined || Number.isNaN(x) ? '–' : (cents ? usd2 : usd0).format(x)

export const compact = (x: number) =>
  (x < 0 ? '-' : '') + '$' + new Intl.NumberFormat('en-US', { notation: 'compact', maximumFractionDigits: 1 }).format(Math.abs(x))

export const fmtDate = (iso: string, opts: Intl.DateTimeFormatOptions = { month: 'short', day: 'numeric' }) =>
  new Date(iso.slice(0, 10) + 'T12:00:00').toLocaleDateString('en-US', opts)

export const monthLabel = (ym: string, long = false) =>
  new Date(ym + '-15T12:00:00').toLocaleDateString('en-US', { month: long ? 'long' : 'short', year: long ? 'numeric' : '2-digit' })

export const relDay = (iso: string) => {
  const d = Math.round((new Date(iso.slice(0, 10) + 'T12:00:00').getTime() - new Date(new Date().toDateString() + ' 12:00').getTime()) / 864e5)
  return d === 0 ? 'Today' : d === 1 ? 'Tomorrow' : d === -1 ? 'Yesterday' : d > 0 && d < 7 ? fmtDate(iso, { weekday: 'long' }) : fmtDate(iso)
}

/** Multipart upload (receipts, Amazon CSV). Same X-CFO guard as other writes. */
export async function upload<T = any>(path: string, file: File, fields: Record<string, string | number | undefined> = {}): Promise<T> {
  const fd = new FormData()
  fd.append('file', file)
  for (const [k, v] of Object.entries(fields)) if (v !== undefined && v !== '') fd.append(k, String(v))
  const r = await fetch(`/api/${path}`, { method: 'POST', headers: { 'X-CFO': '1' }, body: fd })
  if (!r.ok) throw new Error((await r.json().catch(() => ({}))).detail ?? `${r.status}`)
  return r.json()
}
