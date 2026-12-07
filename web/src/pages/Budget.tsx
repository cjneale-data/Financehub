import { ChevronLeft, ChevronRight, Pencil, Receipt, Save } from 'lucide-react'
import { useMemo, useState } from 'react'
import { PageHeader, useShared } from '../App'
import { Avatar, Card, Meter, Pill, Sheet, Skeleton, cx, useToast } from '../components/ui'
import { fmtDate, money, monthLabel, send } from '../lib/api'
import { useApi } from '../lib/hooks'

export default function Budget() {
  const { categories } = useShared()
  const [month, setMonth] = useState<string | null>(null)
  const { data, reload } = useApi(`budget${month ? `?month=${month}` : ''}`)
  const [editing, setEditing] = useState(false)
  const [draft, setDraft] = useState<Record<string, string>>({})
  const [drill, setDrill] = useState<string | null>(null)
  const toast = useToast()
  const groupOf = (c: string) => categories.find(x => x.name === c)?.group_name ?? 'Other'

  const rows: any[] = data?.rows ?? []
  const months: string[] = data?.months ?? []
  const idx = data ? months.indexOf(data.month) : -1
  const budgeted = rows.filter(r => r.variability !== 'unbudgeted')
  const unbudgeted = rows.filter(r => r.variability === 'unbudgeted' && r.actual > 0)
  const totAvail = budgeted.reduce((s, r) => s + Math.max(r.available, 0), 0)
  const totSpent = rows.reduce((s, r) => s + r.actual, 0)
  const groups = useMemo(() => {
    const g = new Map<string, any[]>()
    for (const r of budgeted) (g.get(groupOf(r.category)) ?? g.set(groupOf(r.category), []).get(groupOf(r.category))!).push(r)
    return [...g.entries()].sort((a, b) => b[1].reduce((s, r) => s + r.available, 0) - a[1].reduce((s, r) => s + r.available, 0))
  }, [data, categories])

  const startEdit = () => {
    const d: Record<string, string> = {}
    for (const c of categories.filter(c => c.kind === 'expense')) {
      const r = rows.find(x => x.category === c.name)
      d[c.name] = r && r.variability !== 'unbudgeted' ? String(r.budget) : ''
    }
    setDraft(d); setEditing(true)
  }
  const save = async () => {
    const lines = Object.entries(draft).map(([category, amount]) => ({ category, amount: +amount || 0 }))
    await send('PUT', 'budget', lines); setEditing(false); reload(); toast('Budget saved')
  }

  return (
    <>
      <PageHeader title="Budget"
        sub={data && <span className="inline-flex items-center gap-1">
          <button className="rounded p-0.5 hover:bg-surface-2 disabled:opacity-30" disabled={idx >= months.length - 1} onClick={() => setMonth(months[idx + 1])}><ChevronLeft size={16} /></button>
          <span className="font-medium text-ink-2">{monthLabel(data.month, true)}</span>
          <button className="rounded p-0.5 hover:bg-surface-2 disabled:opacity-30" disabled={idx <= 0} onClick={() => setMonth(months[idx - 1])}><ChevronRight size={16} /></button>
        </span>}
        right={editing ? <div className="flex gap-2"><button className="btn" onClick={() => setEditing(false)}>Cancel</button>
          <button className="btn btn-primary" onClick={save}><Save size={15} /> Save budget</button></div>
          : <button className="btn" onClick={startEdit}><Pencil size={14} /> Edit budget</button>} />

      {!data ? <Skeleton className="h-64" /> : editing ? <EditTable draft={draft} setDraft={setDraft} rows={rows} /> : <>
        <section className="card fade-in mb-4 p-5">
          <div className="grid grid-cols-2 gap-4">
            <div className="min-w-0">
              <div className="label">Spent</div>
              <div className="num mt-1 text-[28px] font-semibold tracking-[-0.03em] sm:text-[34px]">{money(totSpent)}</div>
            </div>
            <div className="min-w-0 text-right">
              <div className="label">Left</div>
              <div className={cx('num mt-1 text-[28px] font-semibold tracking-[-0.03em] sm:text-[34px]', totAvail - totSpent < 0 && 'text-crit')}>{money(totAvail - totSpent)}</div>
            </div>
          </div>
          <div className="mt-1 text-[12.5px] text-ink-3">of {money(totAvail)} available, incl. rollover balances
            {data.elapsed > 0 && data.elapsed < 1 && <> · {Math.round(data.elapsed * 100)}% of the month gone</>}</div>
          <div className="mt-4"><Meter value={totSpent} max={totAvail} pace={data.elapsed > 0 && data.elapsed < 1 ? data.elapsed : undefined} height={12} /></div>
        </section>

        <div className="grid gap-4 lg:grid-cols-2">
          {groups.map(([g, rs]) => (
            <Card key={g} title={<span className="flex items-center gap-2"><Avatar group={g} size={24} />{g}</span>}
              action={<span className="num text-[12.5px] text-ink-3">{money(rs.reduce((s, r) => s + r.actual, 0))} / {money(rs.reduce((s, r) => s + r.available, 0))}</span>}>
              <ul className="space-y-3.5">
                {rs.map(r => (
                  <li key={r.category} className="-mx-2 cursor-pointer rounded-lg px-2 py-1 hover:bg-surface-2" onClick={() => setDrill(r.category)}>
                    <div className="mb-1.5 flex items-baseline justify-between gap-2 text-[13.5px]">
                      <span className="min-w-0 truncate font-medium">{r.category}</span>
                      <span className="num shrink-0 text-ink-2">{money(r.actual)} <span className="text-ink-3">/ {money(r.available)}</span></span>
                    </div>
                    <Meter value={r.actual} max={r.available} pace={data.elapsed > 0 && data.elapsed < 1 && r.variability !== 'non_monthly' ? data.elapsed : undefined} />
                    <div className="num mt-1 flex flex-wrap items-center justify-between gap-x-3 gap-y-1 text-[11.5px] text-ink-3">
                      <span className="flex flex-wrap items-center gap-1.5">
                        {r.remaining < 0 ? <span className="font-medium text-crit">{money(-r.remaining)} over</span> : <span>{money(r.remaining)} left</span>}
                        {r.rollover !== 0 && <Pill tone="neutral">{r.rollover > 0 ? '+' : ''}{money(r.rollover)} carried</Pill>}
                        {r.variability === 'non_monthly' && <Pill tone="accent">saves up</Pill>}
                      </span>
                      <span>avg {money(r.avg_6mo)}/mo</span>
                    </div>
                  </li>))}
              </ul>
            </Card>))}
          {unbudgeted.length > 0 && (
            <Card title="Not budgeted" action={<span className="num text-[12.5px] text-warn">{money(unbudgeted.reduce((s, r) => s + r.actual, 0))}</span>}>
              <ul className="space-y-2">
                {unbudgeted.map(r => (
                  <li key={r.category} className="flex cursor-pointer items-center gap-3 text-[13.5px]" onClick={() => setDrill(r.category)}>
                    <Avatar group={groupOf(r.category)} size={26} /><span className="min-w-0 flex-1 truncate">{r.category}</span>
                    <span className="num">{money(r.actual)}</span>
                  </li>))}
              </ul>
              <button className="btn mt-4 h-8" onClick={startEdit}>Add budgets</button>
            </Card>)}
        </div>
      </>}
      <Sheet open={!!drill} onClose={() => setDrill(null)} title={drill ?? ''}>
        {drill && data && <CategoryDetail category={drill} month={data.month} />}
      </Sheet>
    </>
  )
}

function EditTable({ draft, setDraft, rows }: { draft: Record<string, string>; setDraft: (d: any) => void; rows: any[] }) {
  const { categories } = useShared()
  const expense = categories.filter(c => c.kind === 'expense')
  const total = Object.values(draft).reduce((s, v) => s + (+v || 0), 0)
  const avg = (c: string) => rows.find(r => r.category === c)?.avg_6mo ?? 0
  return (
    <section className="card fade-in">
      <div className="flex items-center justify-between gap-3 border-b border-line px-4 py-3 text-[13px] sm:px-5">
        <span className="text-ink-3">Monthly amounts. Leave blank for no budget.</span>
        <span className="num font-semibold">{money(total)}/mo</span>
      </div>
      <div className="grid grid-cols-[1fr_64px_88px] gap-x-3 px-4 py-2 sm:grid-cols-[1fr_110px_120px] sm:gap-x-4 sm:px-5 text-[11.5px] font-medium text-ink-3"><span>Category</span><span className="text-right">6-mo avg</span><span className="text-right">Budget</span></div>
      <ul className="md:max-h-[65vh] md:overflow-y-auto">
        {expense.map(c => (
          <li key={c.name} className="grid grid-cols-[1fr_64px_88px] items-center gap-x-3 border-t border-line px-4 py-1.5 sm:grid-cols-[1fr_110px_120px] sm:gap-x-4 sm:px-5">
            <span className="flex min-w-0 items-center gap-2 text-[13.5px]"><span className="hidden sm:inline-flex"><Avatar group={c.group_name} size={24} /></span><span className="truncate">{c.name}</span></span>
            <button className="num text-right text-[13px] text-ink-3 hover:text-accent" title="Use the average" onClick={() => setDraft({ ...draft, [c.name]: String(Math.round(avg(c.name))) })}>{money(avg(c.name))}</button>
            <input className="input num h-8 text-right" inputMode="decimal" value={draft[c.name] ?? ''} placeholder="–"
              onChange={e => setDraft({ ...draft, [c.name]: e.target.value })} />
          </li>))}
      </ul>
    </section>
  )
}

function CategoryDetail({ category, month }: { category: string; month: string }) {
  const { go } = useShared()
  const items = useApi<any>(`items?category=${encodeURIComponent(category)}&month=${month}`)
  const txs = useApi<any[]>(`transactions?category=${encodeURIComponent(category)}&month=${month}&limit=300`)
  const spent = (txs.data ?? []).filter(t => !t.is_transfer).reduce((s, t) => s - t.amount, 0)
  const it = items.data
  // merge repeat purchases of the same thing
  const merged = useMemo(() => {
    const m = new Map<string, { name: string; amount: number; n: number; merchant: string }>()
    for (const i of it?.items ?? []) {
      const k = i.name.toLowerCase()
      const cur = m.get(k) ?? { name: i.name, amount: 0, n: 0, merchant: i.merchant }
      cur.amount += i.amount; cur.n += 1; m.set(k, cur)
    }
    return [...m.values()].sort((a, b) => b.amount - a.amount)
  }, [it])
  const pct = spent > 0 && it ? Math.min(100, Math.round(100 * it.itemized / spent)) : 0
  return (
    <div className="space-y-5">
      <div>
        <div className="label">{monthLabel(month, true)}</div>
        <div className="num mt-1 text-[28px] font-semibold tracking-[-0.03em]">{money(spent)}</div>
        {it && <div className="mt-2"><Meter value={it.itemized} max={Math.max(spent, 0.01)} height={6} />
          <div className="mt-1 text-[12px] text-ink-3">{pct}% itemized from receipts and Amazon orders</div></div>}
      </div>
      {merged.length > 0 && <div>
        <div className="label mb-1.5">What you bought</div>
        <ul className="divide-y divide-line rounded-xl border border-line">
          {merged.slice(0, 40).map(m => (
            <li key={m.name} className="flex items-center gap-3 px-3 py-2">
              <div className="min-w-0 flex-1"><div className="truncate text-[13.5px]">{m.name}</div>
                <div className="truncate text-[11.5px] text-ink-3">{m.merchant}{m.n > 1 ? ` · ${m.n}×` : ''}</div></div>
              <span className="num text-[13.5px] font-medium">{money(m.amount, true)}</span>
            </li>))}
        </ul>
      </div>}
      <div>
        <div className="label mb-1.5">Charges</div>
        {!txs.data ? <Skeleton className="h-24" /> : !txs.data.length ? <div className="text-[13px] text-ink-3">Nothing this month.</div> :
          <ul className="divide-y divide-line rounded-xl border border-line">
            {txs.data.map(t => (
              <li key={t.id} className="flex items-center gap-3 px-3 py-2">
                <div className="min-w-0 flex-1"><div className="flex items-center gap-1.5 truncate text-[13.5px]">{t.payee || t.raw_description}
                  {t.receipt_id ? <Receipt size={12} className="shrink-0 text-ink-3" /> : null}</div>
                  <div className="truncate text-[11.5px] text-ink-3">{fmtDate(t.date)}{t.notes ? ` · ${t.notes}` : ''}</div></div>
                <span className="num text-[13.5px]">{money(t.amount, true)}</span>
              </li>))}
          </ul>}
      </div>
      <button className="btn w-full justify-center" onClick={() => go('receipts')}><Receipt size={15} /> Add receipts or Amazon orders</button>
    </div>)
}
