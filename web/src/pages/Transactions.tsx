import { Plus, Receipt, Scissors, Search, Trash2, Undo2 } from 'lucide-react'
import { useEffect, useMemo, useState } from 'react'
import { PageHeader, useShared } from '../App'
import { Avatar, CategoryPicker, Empty, Pill, Sheet, Skeleton, cx, useToast } from '../components/ui'
import { fmtDate, money, relDay, send } from '../lib/api'
import { ReceiptById, ReceiptEditor, ReceiptUpload } from '../components/receipts'
import { useApi } from '../lib/hooks'

const PERIODS = [{ d: 30, l: '30 days' }, { d: 90, l: '90 days' }, { d: 365, l: '1 year' }, { d: 4000, l: 'All' }]

export default function Transactions() {
  const { categories, go } = useShared()
  const accounts = useApi<any[]>('accounts')
  const [q, setQ] = useState('')
  const [dq, setDq] = useState('')
  const [cat, setCat] = useState('')
  const [acct, setAcct] = useState('')
  const [days, setDays] = useState(90)
  const [hidden, setHidden] = useState(false)
  const [open, setOpen] = useState<any | null>(null)
  useEffect(() => { const h = setTimeout(() => setDq(q), 220); return () => clearTimeout(h) }, [q])
  const qs = new URLSearchParams({ q: dq, category: cat, account: acct, days: String(days), hidden: String(hidden), limit: '1500' })
  const { data, set, reload } = useApi<any[]>(`transactions?${qs}`)
  const groupOf = (c: string | null) => categories.find(x => x.name === c)?.group_name

  const byDay = useMemo(() => {
    const m = new Map<string, any[]>()
    for (const t of data ?? []) (m.get(t.date) ?? m.set(t.date, []).get(t.date)!).push(t)
    return [...m.entries()]
  }, [data])
  const inflow = (data ?? []).filter(t => t.amount > 0 && !t.is_transfer).reduce((s, t) => s + t.amount, 0)
  const outflow = (data ?? []).filter(t => t.amount < 0 && !t.is_transfer).reduce((s, t) => s + t.amount, 0)
  const txAccounts = (accounts.data ?? []).filter(a => ['depository', 'credit', 'investment'].includes(a.type))

  const update = (t: any) => { set(cur => (cur ?? []).map(x => x.id === t.id ? t : x)); setOpen(t) }

  return (
    <>
      <PageHeader title="Activity" sub={data ? <>{data.length} transactions · <span className="text-good num">+{money(inflow)}</span> in · <span className="num">{money(outflow)}</span> out</> : ' '}
        right={<button className="btn" onClick={() => go('receipts')}><Receipt size={15} /> Receipts & Amazon</button>} />

      <div className="mb-4 flex flex-wrap items-center gap-2">
        <div className="relative min-w-[220px] flex-1">
          <Search size={15} className="pointer-events-none absolute top-1/2 left-3 -translate-y-1/2 text-ink-3" />
          <input className="input pl-9" placeholder="Search merchant, notes, category" value={q} onChange={e => setQ(e.target.value)} />
        </div>
        <select className="input w-auto" value={cat} onChange={e => setCat(e.target.value)}>
          <option value="">All categories</option>
          <option value="__none__">Uncategorized</option>
          {categories.map(c => <option key={c.name} value={c.name}>{c.name}</option>)}
        </select>
        <select className="input w-auto" value={acct} onChange={e => setAcct(e.target.value)}>
          <option value="">All accounts</option>
          {txAccounts.map(a => <option key={a.id} value={a.id}>{a.name.replace(/\s*\(\d+\)$/, '')}</option>)}
        </select>
        <div className="flex rounded-[10px] border border-line bg-surface p-0.5">
          {PERIODS.map(p => (
            <button key={p.d} onClick={() => setDays(p.d)}
              className={cx('rounded-lg px-2.5 py-1 text-[12.5px] font-medium', days === p.d ? 'bg-surface-2 text-ink' : 'text-ink-3')}>{p.l}</button>))}
        </div>
        <label className="flex items-center gap-1.5 text-[13px] text-ink-2"><input type="checkbox" checked={hidden} onChange={e => setHidden(e.target.checked)} /> Show hidden</label>
      </div>

      <section className="card overflow-hidden">
        {!data ? <div className="space-y-3 p-5">{[0, 1, 2, 3, 4].map(i => <Skeleton key={i} className="h-12" />)}</div>
          : data.length === 0 ? <Empty icon={<Search size={20} />} title="No matches" body="Try a different search or a longer period." />
          : byDay.map(([d, txs]) => (
            <div key={d}>
              <div className="sticky top-0 z-10 flex justify-between border-b border-line bg-surface-2/80 px-5 py-1.5 text-[12px] font-medium text-ink-3 backdrop-blur">
                <span>{relDay(d)}{relDay(d) !== fmtDate(d) && ` · ${fmtDate(d)}`}</span>
                <span className="num">{money(txs.filter(t => !t.is_transfer).reduce((s, t) => s + t.amount, 0), true)}</span>
              </div>
              {txs.map(t => (
                <button key={t.id} onClick={() => setOpen(t)}
                  className={cx('flex w-full items-center gap-3 border-b border-line px-5 py-2.5 text-left last:border-0 hover:bg-surface-2', t.excluded && 'opacity-50')}>
                  <Avatar group={t.is_transfer ? 'Transfers' : groupOf(t.category)} name={t.payee || t.raw_description} size={34} />
                  <div className="min-w-0 flex-1">
                    <div className="truncate text-[14px] font-medium">{t.payee || t.raw_description}</div>
                    <div className="truncate text-[12px] text-ink-3">
                      {t.category ? t.category : t.is_transfer ? 'Transfer' : <span className="text-crit">Uncategorized</span>}
                      <span className="hidden sm:inline"> · {t.account.replace(/\s*\(\d+\)$/, '')}</span>
                      {t.notes && <> · {t.notes}</>}
                    </div>
                  </div>
                  <div className="flex items-center gap-2">
                    {t.pending ? <Pill>pending</Pill> : null}
                    {t.receipt_id ? <Receipt size={14} className="text-ink-3" aria-label="Has receipt" /> : t.split_of ? <Pill>split</Pill> : null}
                    {!t.reviewed && !t.pending ? <span className="h-2 w-2 rounded-full bg-accent" title="Not reviewed" /> : null}
                    <span className={cx('num text-[14px] font-medium', t.amount > 0 && !t.is_transfer && 'text-good', t.is_transfer && 'text-ink-3')}>
                      {t.amount > 0 && '+'}{money(t.amount, true)}
                    </span>
                  </div>
                </button>))}
            </div>))}
      </section>

      <Sheet open={!!open} onClose={() => setOpen(null)} title="Transaction">
        {open && <TxDetail t={open} onChange={update} onRemoved={() => { set(cur => (cur ?? []).filter(x => x.id !== open.id)); setOpen(null); reload() }} />}
      </Sheet>
    </>
  )
}

function TxDetail({ t, onChange, onRemoved }: { t: any; onChange: (t: any) => void; onRemoved: () => void }) {
  const { categories } = useShared()
  const toast = useToast()
  const [payee, setPayee] = useState(t.payee ?? '')
  const [notes, setNotes] = useState(t.notes ?? '')
  const [splitting, setSplitting] = useState(false)
  const [receipt, setReceipt] = useState<any | null>(null)
  const [showReceipt, setShowReceipt] = useState(false)
  useEffect(() => { setPayee(t.payee ?? ''); setNotes(t.notes ?? ''); setReceipt(null); setShowReceipt(false) }, [t.id])
  const patch = async (body: any) => { onChange(await send('PATCH', `transactions/${t.id}`, { ...body, reviewed: true })) }

  return (
    <div className="space-y-5">
      <div className="text-center">
        <Avatar group={categories.find(c => c.name === t.category)?.group_name} name={t.payee} size={52} />
        <div className={cx('num mt-3 text-[32px] font-semibold tracking-[-0.03em]', t.amount > 0 && 'text-good')}>{t.amount > 0 && '+'}{money(t.amount, true)}</div>
        <div className="text-[13px] text-ink-3">{fmtDate(t.date, { weekday: 'short', month: 'long', day: 'numeric', year: 'numeric' })} · {t.account}</div>
      </div>

      <Field label="Merchant">
        <input className="input" value={payee} onChange={e => setPayee(e.target.value)} onBlur={() => payee !== (t.payee ?? '') && patch({ payee })} />
      </Field>
      <Field label="Category">
        <CategoryPicker categories={categories} value={t.category} onChange={c => { patch({ category: c }); toast(`Categorized as ${c}`) }} />
      </Field>
      <Field label="Notes">
        <textarea className="input h-20 py-2" value={notes} onChange={e => setNotes(e.target.value)} onBlur={() => notes !== (t.notes ?? '') && patch({ notes })} placeholder="Add a note" />
      </Field>

      <div className="divide-y divide-line rounded-xl border border-line">
        <Toggle label="Transfer between my accounts" hint="Not counted as income or spending" on={!!t.is_transfer} set={v => patch({ is_transfer: v })} />
        <Toggle label="Hide from budgets & reports" hint="Use for duplicates or reimbursed items" on={!!t.excluded} set={v => patch({ excluded: v })} />
      </div>

      {receipt
        ? <ReceiptEditor receipt={receipt} onSaved={() => onRemoved()} onDeleted={() => setReceipt(null)} />
        : t.receipt_id
        ? (showReceipt ? <ReceiptById id={t.receipt_id} onSaved={() => onRemoved()} onDeleted={() => onRemoved()} />
            : <button className="btn w-full justify-center" onClick={() => setShowReceipt(true)}><Receipt size={15} /> View receipt & items</button>)
        : t.split_of
        ? <div className="rounded-xl bg-surface-2 p-3 text-[13px] text-ink-2">Part of a split transaction.
            <button className="ml-2 inline-flex items-center gap-1 font-medium text-accent" onClick={async () => {
              await send('DELETE', `transactions/${t.split_of}/split`); toast('Split undone'); onRemoved()
            }}><Undo2 size={13} /> Undo split</button></div>
        : !splitting ? <div className="grid grid-cols-2 gap-2">
            {t.amount < 0 && !t.pending ? <ReceiptUpload txId={t.id} onDone={setReceipt} /> : <span />}
            <button className="btn justify-center" onClick={() => setSplitting(true)}><Scissors size={15} /> Split</button></div>
        : <SplitEditor t={t} onDone={() => { toast('Split saved'); onRemoved() }} />}

      <div className="rounded-xl bg-surface-2 p-3 font-mono text-[11px] leading-relaxed break-words text-ink-3">
        {t.raw_description}<br />source: {t.category_source ?? 'none'} · id {t.id}
      </div>
    </div>
  )
}

function SplitEditor({ t, onDone }: { t: any; onDone: () => void }) {
  const { categories } = useShared()
  const [parts, setParts] = useState<{ amount: string; category: string | null }[]>([
    { amount: (t.amount / 2).toFixed(2), category: t.category }, { amount: (t.amount - +(t.amount / 2).toFixed(2)).toFixed(2), category: null }])
  const total = parts.reduce((s, p) => s + (+p.amount || 0), 0)
  const off = Math.round((total - t.amount) * 100) / 100
  const ok = off === 0 && parts.every(p => p.category && +p.amount)
  return (
    <div className="space-y-2 rounded-xl border border-line p-3">
      {parts.map((p, i) => (
        <div key={i} className="flex items-center gap-2">
          <input className="input num w-28" value={p.amount} onChange={e => setParts(ps => ps.map((x, j) => j === i ? { ...x, amount: e.target.value } : x))} />
          <div className="flex-1"><CategoryPicker compact categories={categories} value={p.category} onChange={c => setParts(ps => ps.map((x, j) => j === i ? { ...x, category: c } : x))} /></div>
          {parts.length > 2 && <button className="p-1 text-ink-3" onClick={() => setParts(ps => ps.filter((_, j) => j !== i))}><Trash2 size={15} /></button>}
        </div>))}
      <div className="flex items-center justify-between pt-1">
        <button className="inline-flex items-center gap-1 text-[13px] font-medium text-accent" onClick={() => setParts(ps => [...ps, { amount: '0', category: null }])}><Plus size={14} /> Add part</button>
        <span className={cx('num text-[12px]', off ? 'text-crit' : 'text-good')}>{off ? `${money(off, true)} off` : 'Adds up ✓'}</span>
      </div>
      <button className="btn btn-primary w-full justify-center" disabled={!ok}
        onClick={async () => { await send('POST', `transactions/${t.id}/split`, parts.map(p => ({ amount: +p.amount, category: p.category }))); onDone() }}>Save split</button>
    </div>
  )
}

function Field({ label, children }: { label: string; children: React.ReactNode }) {
  return <div><div className="label mb-1.5">{label}</div>{children}</div>
}

function Toggle({ label, hint, on, set }: { label: string; hint: string; on: boolean; set: (v: boolean) => void }) {
  return (
    <button className="flex w-full items-center gap-3 px-3 py-2.5 text-left" onClick={() => set(!on)}>
      <div className="flex-1"><div className="text-[13.5px] font-medium">{label}</div><div className="text-[12px] text-ink-3">{hint}</div></div>
      <span className={cx('relative h-5 w-9 rounded-full transition-colors', on ? 'bg-accent' : 'bg-line-strong')}>
        <span className={cx('absolute top-0.5 h-4 w-4 rounded-full bg-white shadow transition-[left]', on ? 'left-[18px]' : 'left-0.5')} />
      </span>
    </button>
  )
}
