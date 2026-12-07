import { Check, CheckCheck, EyeOff, Wand2 } from 'lucide-react'
import { useCallback, useEffect, useState } from 'react'
import { PageHeader, useShared } from '../App'
import { Avatar, CategoryPicker, Empty, Pill, Skeleton, cx, useToast } from '../components/ui'
import { fmtDate, money, send } from '../lib/api'
import { useApi } from '../lib/hooks'

/** Inbox for new bank transactions. Keyboard: J/K move · Enter accept · C category · H hide · R make a rule. */
export default function Review() {
  const { categories, refresh } = useShared()
  const { data, set } = useApi<any[]>('transactions?review=true')
  const [sel, setSel] = useState(0)
  const [picking, setPicking] = useState<number | null>(null)
  const [ruleFor, setRuleFor] = useState<any | null>(null)
  const toast = useToast()
  const groupOf = (c: string | null) => categories.find(x => x.name === c)?.group_name
  const items = data ?? []

  const remove = useCallback((id: number) => {
    set(cur => (cur ?? []).filter(t => t.id !== id))
    refresh()
  }, [set, refresh])

  const accept = useCallback(async (t: any, category?: string) => {
    const cat = category ?? t.category ?? t.suggested
    if (!cat && !t.is_transfer) { setPicking(t.id); return }
    remove(t.id)
    await send('PATCH', `transactions/${t.id}`, { ...(cat && cat !== t.category ? { category: cat } : {}), reviewed: true })
    toast(`${t.payee || 'Transaction'} → ${cat ?? 'transfer'}`, async () => {
      await send('PATCH', `transactions/${t.id}`, { reviewed: false }); set(cur => [t, ...(cur ?? [])]); refresh()
    })
  }, [remove, toast, set, refresh])

  const hide = useCallback(async (t: any) => {
    remove(t.id)
    await send('PATCH', `transactions/${t.id}`, { excluded: true, reviewed: true })
    toast('Hidden from budgets and reports', async () => {
      await send('PATCH', `transactions/${t.id}`, { excluded: false, reviewed: false }); set(cur => [t, ...(cur ?? [])]); refresh()
    })
  }, [remove, toast, set, refresh])

  const acceptAll = async () => {
    const ready = items.filter(t => t.category || t.suggested)
    for (const t of ready.filter(t => !t.category && t.suggested)) await send('PATCH', `transactions/${t.id}`, { category: t.suggested })
    await send('POST', 'transactions/mark-reviewed', { ids: ready.map(t => t.id) })
    set(cur => (cur ?? []).filter(t => !ready.includes(t))); refresh()
    toast(`${ready.length} transactions marked reviewed`)
  }

  useEffect(() => { if (sel >= items.length) setSel(Math.max(items.length - 1, 0)) }, [items.length, sel])
  useEffect(() => {
    const f = (e: KeyboardEvent) => {
      if (picking !== null || ruleFor || (e.target as HTMLElement).closest('input,textarea')) return
      const t = items[sel]
      if (e.key === 'j' || e.key === 'ArrowDown') { e.preventDefault(); setSel(s => Math.min(s + 1, items.length - 1)) }
      else if (e.key === 'k' || e.key === 'ArrowUp') { e.preventDefault(); setSel(s => Math.max(s - 1, 0)) }
      else if (t && e.key === 'Enter') { e.preventDefault(); accept(t) }
      else if (t && e.key === 'c') { e.preventDefault(); setPicking(t.id) }
      else if (t && e.key === 'h') hide(t)
      else if (t && e.key === 'r') setRuleFor(t)
    }
    window.addEventListener('keydown', f)
    return () => window.removeEventListener('keydown', f)
  }, [items, sel, picking, ruleFor, accept, hide])
  useEffect(() => { document.getElementById(`rv-${items[sel]?.id}`)?.scrollIntoView({ block: 'nearest' }) }, [sel, items])

  const readyCount = items.filter(t => t.category || t.suggested).length

  return (
    <>
      <PageHeader title="Review" sub={data ? (items.length ? `${items.length} new since you last looked` : 'Inbox zero') : ' '}
        right={items.length > 0 && <button className="btn btn-primary" onClick={acceptAll} disabled={!readyCount}>
          <CheckCheck size={15} /> Accept {readyCount} categorized</button>} />

      {items.length > 0 && (
        <div className="mb-3 hidden items-center gap-3 text-[12px] text-ink-3 md:flex">
          <span><span className="kbd">J</span> <span className="kbd">K</span> move</span>
          <span><span className="kbd">Enter</span> accept</span>
          <span><span className="kbd">C</span> category</span>
          <span><span className="kbd">H</span> hide</span>
          <span><span className="kbd">R</span> always categorize this merchant</span>
        </div>
      )}

      <section className="card overflow-visible">
        {!data ? <div className="space-y-3 p-5">{[0, 1, 2, 3].map(i => <Skeleton key={i} className="h-14" />)}</div>
          : items.length === 0 ? <Empty icon={<Check size={22} />} title="All caught up" body="New bank transactions will show up here after the next sync." />
          : <ul>
            {items.map((t, i) => {
              const cat = t.category ?? null
              return (
                <li key={t.id} id={`rv-${t.id}`} onClick={() => setSel(i)}
                  className={cx('group grid grid-cols-[auto_1fr_auto] items-center gap-x-3 gap-y-2 border-b border-line px-4 py-3 last:border-0 md:grid-cols-[auto_1fr_220px_110px_auto] md:px-5',
                    i === sel && 'bg-accent-soft/50 md:shadow-[inset_3px_0_0_var(--accent)]')}>
                  <Avatar group={groupOf(cat ?? t.suggested)} name={t.payee || t.raw_description} />
                  <div className="min-w-0">
                    <div className="truncate text-[14px] font-medium">{t.payee || t.raw_description}</div>
                    <div className="truncate text-[12px] text-ink-3">{fmtDate(t.date)} · {t.account.replace(/\s*\(\d+\)$/, '')}</div>
                  </div>
                  <div className={cx('num text-right text-[14px] font-medium md:order-4', t.amount > 0 && 'text-good')}>
                    {t.amount > 0 && '+'}{money(t.amount, true)}
                  </div>
                  <div className="col-span-2 md:order-3 md:col-span-1" onClick={e => e.stopPropagation()}>
                    {picking === t.id
                      ? <CategoryPicker categories={categories} value={cat} suggested={t.suggested} autoFocus compact
                          onChange={c => { setPicking(null); accept(t, c) }} />
                      : <button className="flex h-8 w-full items-center gap-2 rounded-lg px-2 text-left text-[13px] hover:bg-surface-2" onClick={() => setPicking(t.id)}>
                          {cat ? <span className="truncate">{cat}</span>
                            : t.suggested ? <><span className="truncate text-ink-2">{t.suggested}</span><Pill tone="accent">suggested</Pill></>
                            : t.is_transfer ? <span className="text-ink-3">Transfer</span>
                            : <span className="text-crit">Choose category</span>}
                          {t.category_source && cat && <span className="ml-auto text-[11px] text-ink-3">{t.category_source === 'history' ? 'from history' : t.category_source}</span>}
                        </button>}
                  </div>
                  <div className="flex items-center justify-end gap-1 md:order-5" onClick={e => e.stopPropagation()}>
                    <button className="rounded-lg p-2 text-ink-3 hover:bg-surface-2 hover:text-ink" title="Always categorize this merchant (R)" onClick={() => setRuleFor(t)}><Wand2 size={16} /></button>
                    <button className="rounded-lg p-2 text-ink-3 hover:bg-surface-2 hover:text-ink" title="Hide (H)" onClick={() => hide(t)}><EyeOff size={16} /></button>
                    <button className="btn h-8 px-2.5" onClick={() => accept(t)} title="Accept (Enter)"><Check size={15} /><span className="hidden sm:inline">Looks good</span></button>
                  </div>
                </li>)
            })}
          </ul>}
      </section>
      {ruleFor && <RuleDialog t={ruleFor} onClose={() => setRuleFor(null)} onDone={() => { setRuleFor(null); remove(ruleFor.id) }} />}
    </>
  )
}

function RuleDialog({ t, onClose, onDone }: { t: any; onClose: () => void; onDone: () => void }) {
  const { categories } = useShared()
  const toast = useToast()
  const [contains, setContains] = useState((t.payee || t.raw_description || '').trim())
  const [cat, setCat] = useState<string | null>(t.category ?? t.suggested ?? null)
  const [rename, setRename] = useState(t.payee ?? '')
  const save = async () => {
    const r = await send('POST', 'rules', { contains, category: cat, payee: rename || null, apply_past: true })
    await send('PATCH', `transactions/${t.id}`, { category: cat, reviewed: true })
    toast(`Rule saved · ${r.stats?.rule ?? 0} past transactions updated`)
    onDone()
  }
  return (
    <div className="fixed inset-0 z-40 grid place-items-center bg-black/25 p-4" onClick={onClose}>
      <div className="card fade-in w-full max-w-md p-5" onClick={e => e.stopPropagation()}>
        <div className="text-[16px] font-semibold">Always categorize this merchant</div>
        <div className="mt-1 text-[13px] text-ink-3">Applies to new transactions and re-checks past ones that were auto-categorized.</div>
        <label className="label mt-4 block">When the description contains</label>
        <input className="input mt-1" value={contains} onChange={e => setContains(e.target.value)} />
        <label className="label mt-3 block">Set category</label>
        <div className="mt-1"><CategoryPicker categories={categories} value={cat} onChange={setCat} /></div>
        <label className="label mt-3 block">Show merchant as (optional)</label>
        <input className="input mt-1" value={rename} onChange={e => setRename(e.target.value)} />
        <div className="mt-5 flex justify-end gap-2">
          <button className="btn" onClick={onClose}>Cancel</button>
          <button className="btn btn-primary" disabled={!contains.trim() || !cat} onClick={save}>Save rule</button>
        </div>
      </div>
    </div>
  )
}
