import {
  ArrowLeftRight, Baby, Briefcase, Car, Check, ChevronDown, CircleDashed, GraduationCap, Gift, HeartPulse, Home as HomeIcon,
  Landmark, Plane, Search, ShoppingBag, TrendingUp, Utensils, X, Zap,
} from 'lucide-react'
import type { LucideIcon } from 'lucide-react'
import { createContext, useContext, useEffect, useMemo, useRef, useState } from 'react'
import type { ReactNode } from 'react'
import { createPortal } from 'react-dom'

export const GROUP_ICON: Record<string, LucideIcon> = {
  Income: TrendingUp, 'Gifts & Donations': Gift, 'Auto & Transport': Car, Housing: HomeIcon, 'Bills & Utilities': Zap,
  'Food & Dining': Utensils, 'Travel & Lifestyle': Plane, Shopping: ShoppingBag, Children: Baby, Education: GraduationCap,
  'Health & Wellness': HeartPulse, Financial: Landmark, Business: Briefcase, Transfers: ArrowLeftRight, Other: CircleDashed,
}

export function cx(...c: (string | false | null | undefined)[]) { return c.filter(Boolean).join(' ') }

export function Card({ children, className, title, action, pad = true }:
  { children: ReactNode; className?: string; title?: ReactNode; action?: ReactNode; pad?: boolean }) {
  return (
    <section className={cx('card fade-in', className)}>
      {title && (
        <header className="flex items-center justify-between px-5 pt-4 pb-1">
          <h2 className="text-[15px] font-semibold tracking-[-0.01em]">{title}</h2>
          {action}
        </header>
      )}
      <div className={pad ? 'px-5 pb-5 pt-2' : ''}>{children}</div>
    </section>
  )
}

export function Avatar({ group, name, size = 36 }: { group?: string | null; name?: string | null; size?: number }) {
  const Icon = GROUP_ICON[group ?? ''] ?? null
  return (
    <div className="grid shrink-0 place-items-center rounded-full bg-surface-2 text-ink-2" style={{ width: size, height: size }}>
      {Icon ? <Icon size={size * 0.45} strokeWidth={1.8} /> :
        <span className="text-[13px] font-semibold">{(name || '?').replace(/[^A-Za-z]/g, '').slice(0, 1).toUpperCase() || '?'}</span>}
    </div>
  )
}

export function Pill({ tone = 'neutral', children }: { tone?: 'neutral' | 'good' | 'warn' | 'crit' | 'accent'; children: ReactNode }) {
  const t = {
    neutral: 'bg-surface-2 text-ink-2', good: 'bg-good-soft text-good', warn: 'bg-warn-soft text-warn',
    crit: 'bg-crit-soft text-crit', accent: 'bg-accent-soft text-accent',
  }[tone]
  return <span className={cx('inline-flex items-center gap-1 rounded-full px-2 py-0.5 text-[11.5px] font-medium whitespace-nowrap', t)}>{children}</span>
}

/** Budget-style bar: fill = share used; tick = where you "should" be given the days elapsed. */
export function Meter({ value, max, pace, height = 8 }: { value: number; max: number; pace?: number; height?: number }) {
  const pct = max > 0 ? Math.min(value / max, 1) : value > 0 ? 1 : 0
  const over = max > 0 ? value > max : value > 0
  const ahead = pace !== undefined && max > 0 && value / max > pace + 0.1
  const color = over ? 'var(--crit)' : ahead ? 'var(--warn)' : 'var(--accent)'
  return (
    <div className="relative w-full rounded-full bg-surface-2" style={{ height }}>
      <div className="absolute inset-y-0 left-0 rounded-full transition-[width] duration-500" style={{ width: `${pct * 100}%`, background: color }} />
      {pace !== undefined && pace > 0 && pace < 1 && (
        <div className="absolute -top-[3px] w-[2px] rounded-full bg-ink-3" style={{ left: `${pace * 100}%`, height: height + 6 }} title="Today" />
      )}
    </div>
  )
}

export function Skeleton({ className }: { className?: string }) { return <div className={cx('skeleton', className)} /> }

export function Empty({ icon, title, body }: { icon: ReactNode; title: string; body?: ReactNode }) {
  return (
    <div className="flex flex-col items-center gap-2 px-6 py-14 text-center">
      <div className="grid h-12 w-12 place-items-center rounded-full bg-good-soft text-good">{icon}</div>
      <div className="text-[15px] font-semibold">{title}</div>
      {body && <div className="max-w-sm text-[13px] text-ink-3">{body}</div>}
    </div>
  )
}

// ------------------------------------------------------------------ toast

const ToastCtx = createContext<(msg: string, undo?: () => void) => void>(() => {})
export const useToast = () => useContext(ToastCtx)

export function ToastHost({ children }: { children: ReactNode }) {
  const [t, setT] = useState<{ msg: string; undo?: () => void; id: number } | null>(null)
  useEffect(() => { if (t) { const h = setTimeout(() => setT(null), 4000); return () => clearTimeout(h) } }, [t])
  return (
    <ToastCtx.Provider value={(msg, undo) => setT({ msg, undo, id: Date.now() })}>
      {children}
      {t && createPortal(
        <div key={t.id} className="fade-in fixed bottom-24 left-1/2 z-50 flex -translate-x-1/2 items-center gap-3 rounded-xl bg-ink px-4 py-2.5 text-[13px] text-surface shadow-lg md:bottom-6">
          <Check size={15} /> {t.msg}
          {t.undo && <button className="font-semibold text-accent-soft underline-offset-2 hover:underline" onClick={() => { t.undo!(); setT(null) }}>Undo</button>}
        </div>, document.body)}
    </ToastCtx.Provider>
  )
}

// ------------------------------------------------------------------ sheet (side panel on desktop, bottom sheet on phone)

export function Sheet({ open, onClose, title, children }: { open: boolean; onClose: () => void; title: ReactNode; children: ReactNode }) {
  useEffect(() => {
    if (!open) return
    const f = (e: KeyboardEvent) => e.key === 'Escape' && onClose()
    window.addEventListener('keydown', f)
    return () => window.removeEventListener('keydown', f)
  }, [open, onClose])
  if (!open) return null
  return createPortal(
    <div className="fixed inset-0 z-40">
      <div className="absolute inset-0 bg-black/25 backdrop-blur-[1px]" onClick={onClose} />
      <div className="fade-in absolute inset-x-0 bottom-0 max-h-[88vh] overflow-y-auto rounded-t-2xl bg-surface shadow-2xl safe-bottom
                      md:inset-y-0 md:right-0 md:left-auto md:max-h-none md:w-[440px] md:rounded-none md:rounded-l-2xl">
        <div className="sticky top-0 z-10 flex items-center justify-between border-b border-line bg-surface px-5 py-4">
          <div className="text-[15px] font-semibold">{title}</div>
          <button className="rounded-lg p-1 text-ink-3 hover:bg-surface-2" onClick={onClose} aria-label="Close"><X size={18} /></button>
        </div>
        <div className="p-5">{children}</div>
      </div>
    </div>, document.body)
}

// ------------------------------------------------------------------ category picker

export type Category = { name: string; group_name: string; kind: string }

export function CategoryPicker({ categories, value, onChange, suggested, autoFocus, compact }:
  { categories: Category[]; value: string | null; onChange: (c: string) => void; suggested?: string | null; autoFocus?: boolean; compact?: boolean }) {
  const [open, setOpen] = useState(!!autoFocus)
  const [q, setQ] = useState('')
  const [hi, setHi] = useState(0)
  const ref = useRef<HTMLDivElement>(null)
  const list = useMemo(() => {
    const s = q.toLowerCase()
    return categories.filter(c => !s || c.name.toLowerCase().includes(s) || c.group_name.toLowerCase().includes(s))
  }, [categories, q])
  useEffect(() => setHi(0), [q])
  useEffect(() => {
    if (!open) return
    const f = (e: MouseEvent) => ref.current && !ref.current.contains(e.target as Node) && setOpen(false)
    document.addEventListener('mousedown', f)
    return () => document.removeEventListener('mousedown', f)
  }, [open])
  const pick = (c: string) => { onChange(c); setOpen(false); setQ('') }
  const groupOf = (n: string | null) => categories.find(c => c.name === n)?.group_name
  return (
    <div ref={ref} className="relative">
      <button type="button" onClick={() => setOpen(o => !o)}
        className={cx('flex w-full items-center gap-2 rounded-lg border border-transparent text-left hover:border-line hover:bg-surface-2',
          compact ? 'h-8 px-2 text-[13px]' : 'h-10 px-3 text-[14px] border-line')}>
        {value ? <><Avatar group={groupOf(value)} size={20} /><span className="truncate">{value}</span></>
          : <span className="text-crit">Uncategorized</span>}
        <ChevronDown size={14} className="ml-auto shrink-0 text-ink-3" />
      </button>
      {open && (
        <div className="fade-in absolute left-0 z-30 mt-1 w-72 overflow-hidden rounded-xl border border-line bg-surface shadow-xl">
          <div className="flex items-center gap-2 border-b border-line px-3">
            <Search size={14} className="text-ink-3" />
            <input autoFocus className="h-10 w-full bg-transparent text-[14px] outline-none" placeholder="Search categories"
              value={q} onChange={e => setQ(e.target.value)}
              onKeyDown={e => {
                if (e.key === 'ArrowDown') { e.preventDefault(); setHi(h => Math.min(h + 1, list.length - 1)) }
                if (e.key === 'ArrowUp') { e.preventDefault(); setHi(h => Math.max(h - 1, 0)) }
                if (e.key === 'Enter' && list[hi]) { e.preventDefault(); pick(list[hi].name) }
                if (e.key === 'Escape') setOpen(false)
                e.stopPropagation()
              }} />
          </div>
          <div className="max-h-72 overflow-y-auto py-1">
            {suggested && !q && (
              <button className="flex w-full items-center gap-2 px-3 py-2 text-left text-[13px] hover:bg-surface-2" onClick={() => pick(suggested)}>
                <Avatar group={groupOf(suggested)} size={22} /> {suggested} <Pill tone="accent">suggested</Pill>
              </button>
            )}
            {list.map((c, i) => (
              <button key={c.name} onMouseEnter={() => setHi(i)} onClick={() => pick(c.name)}
                className={cx('flex w-full items-center gap-2 px-3 py-1.5 text-left text-[13px]', i === hi && 'bg-surface-2')}>
                <Avatar group={c.group_name} size={22} />
                <span className="truncate">{c.name}</span>
                <span className="ml-auto truncate text-[11px] text-ink-3">{c.group_name}</span>
                {c.name === value && <Check size={14} className="text-accent" />}
              </button>
            ))}
          </div>
        </div>
      )}
    </div>
  )
}
