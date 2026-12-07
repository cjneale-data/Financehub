import { Camera, Check, FileText, Loader2, Plus, Trash2, Undo2 } from 'lucide-react'
import { useEffect, useRef, useState } from 'react'
import { useShared } from '../App'
import { CategoryPicker, Pill, cx, useToast } from './ui'
import { fmtDate, get, money, send, upload } from '../lib/api'

type Item = { name: string; amount: string; category: string | null; qty?: number | null }

/** Button that opens the camera / file picker and uploads a receipt. */
export function ReceiptUpload({ txId, onDone, label = 'Add receipt', className }:
  { txId?: number; onDone: (r: any) => void; label?: string; className?: string }) {
  const ref = useRef<HTMLInputElement>(null)
  const [busy, setBusy] = useState(false)
  const toast = useToast()
  return (
    <>
      <input ref={ref} type="file" accept="image/*,application/pdf" className="hidden"
        onChange={async e => {
          const f = e.target.files?.[0]; e.target.value = ''
          if (!f) return
          setBusy(true)
          try { onDone(await upload('receipts', f, { tx_id: txId })) }
          catch (err) { toast(String((err as Error).message || err)) }
          finally { setBusy(false) }
        }} />
      <button className={cx('btn justify-center', className)} disabled={busy} onClick={() => ref.current?.click()}>
        {busy ? <><Loader2 size={15} className="animate-spin" /> Reading receipt…</> : <><Camera size={15} /> {label}</>}
      </button>
    </>)
}

/** Review a receipt's items, pick the charge it paid for, then save: the charge is split by item category. */
export function ReceiptEditor({ receipt, onSaved, onDeleted }: { receipt: any; onSaved?: (r: any) => void; onDeleted?: () => void }) {
  const { categories } = useShared()
  const toast = useToast()
  const [r, setR] = useState<any>(receipt)
  const [items, setItems] = useState<Item[]>([])
  const [txId, setTxId] = useState<number | null>(receipt.tx_id)
  const [busy, setBusy] = useState(false)
  const [dirty, setDirty] = useState(false)
  useEffect(() => {
    setR(receipt); setTxId(receipt.tx_id); setDirty(false)
    setItems(receipt.items.map((i: any) => ({ name: i.name, amount: i.amount.toFixed(2), category: i.category, qty: i.qty })))
  }, [receipt])

  const itemsTotal = items.reduce((s, i) => s + (+i.amount || 0), 0)
  const picked = r.tx?.id === txId ? r.tx : r.candidates?.find((c: any) => c.id === txId)
  const charge: number | undefined = picked ? -picked.amount : undefined
  const extra = charge !== undefined ? Math.round((charge - itemsTotal) * 100) / 100 : null
  const byCat: Record<string, number> = {}
  const pos = items.filter(i => +i.amount > 0)
  const base = pos.reduce((s, i) => s + +i.amount, 0)
  for (const i of pos) byCat[i.category ?? 'Uncategorized'] = (byCat[i.category ?? 'Uncategorized'] ?? 0) + (charge && base ? charge * +i.amount / base : +i.amount)
  const ok = !!txId && items.length > 0 && items.every(i => i.name.trim() && !Number.isNaN(+i.amount)) && pos.length > 0
  const edit = (k: number, patch: Partial<Item>) => { setItems(is => is.map((x, j) => j === k ? { ...x, ...patch } : x)); setDirty(true) }

  const save = async () => {
    setBusy(true)
    try {
      const out = await send('PUT', `receipts/${r.id}`, { tx_id: txId, items: items.map(i => ({ name: i.name, amount: +i.amount, category: i.category, qty: i.qty })) })
      setR(out); setDirty(false)
      const n = Object.keys(out.applied?.by_category ?? {}).length
      toast(n > 1 ? `Charge split across ${n} categories` : `Saved to ${Object.keys(out.applied?.by_category ?? {})[0] ?? 'budget'}`)
      onSaved?.(out)
    } catch (e) { toast(String((e as Error).message || e)) } finally { setBusy(false) }
  }

  return (
    <div className="space-y-4">
      <div className="flex items-start gap-3">
        {r.file
          ? <a href={`/api/receipts/${r.id}/file`} target="_blank" rel="noreferrer" className="shrink-0">
              {r.file.endsWith('.pdf') ? <div className="flex h-16 w-12 items-center justify-center rounded-lg border border-line bg-surface-2"><FileText size={20} className="text-ink-3" /></div>
                : <img src={`/api/receipts/${r.id}/file`} className="h-16 w-12 rounded-lg border border-line object-cover" alt="Receipt" />}</a>
          : <div className="flex h-16 w-12 shrink-0 items-center justify-center rounded-lg border border-line bg-surface-2 text-[11px] font-semibold text-ink-3">{r.source === 'amazon' ? 'a' : '–'}</div>}
        <div className="min-w-0 flex-1">
          <div className="truncate text-[15px] font-semibold">{r.merchant ?? 'Receipt'}</div>
          <div className="text-[12.5px] text-ink-3">{r.date ? fmtDate(r.date, { month: 'short', day: 'numeric', year: 'numeric' }) : 'No date'}
            {r.total != null && <> · receipt total <span className="num">{money(r.total, true)}</span></>}</div>
          <div className="mt-1">{r.status === 'applied' ? <Pill tone="good">Saved to budget</Pill> : r.tx_id ? <Pill tone="accent">Matched</Pill> : <Pill tone="warn">Pick the charge</Pill>}</div>
        </div>
      </div>

      {r.status !== 'applied' && (
        <div>
          <div className="label mb-1.5">Paid with</div>
          {r.tx && txId === r.tx.id && !r.candidates?.some((c: any) => c.id === r.tx.id)
            ? <ChargeRow c={{ ...r.tx, payee: r.tx.payee ?? r.tx.raw_description }} on />
            : r.candidates?.length
              ? <div className="space-y-1.5">{r.candidates.map((c: any) => <ChargeRow key={c.id} c={c} on={c.id === txId} onClick={() => { setTxId(c.id); setDirty(true) }} />)}</div>
              : <div className="rounded-xl bg-surface-2 p-3 text-[13px] text-ink-2">No matching charge yet. It may not have posted; open the charge in Activity later and use "Add receipt", or check back here after the next sync.</div>}
        </div>)}
      {r.status === 'applied' && r.tx && <ChargeRow c={{ ...r.tx, payee: r.tx.payee ?? r.tx.raw_description }} on />}

      <div>
        <div className="mb-1.5 flex items-baseline justify-between"><div className="label">Items</div>
          <span className="num text-[12px] text-ink-3">{items.length} · {money(itemsTotal, true)}</span></div>
        <ul className="divide-y divide-line rounded-xl border border-line">
          {items.map((it, k) => (
            <li key={k} className="space-y-1 px-2.5 py-2">
              <div className="flex items-center gap-2">
                <input className="min-w-0 flex-1 bg-transparent text-[14px] outline-none" value={it.name} onChange={e => edit(k, { name: e.target.value })} />
                <input className="num w-[76px] rounded-md bg-surface-2 px-2 py-1 text-right text-[14px] outline-none" inputMode="decimal" value={it.amount}
                  onChange={e => edit(k, { amount: e.target.value })} />
                <button className="p-1 text-ink-3" aria-label="Remove item" onClick={() => { setItems(is => is.filter((_, j) => j !== k)); setDirty(true) }}><Trash2 size={14} /></button>
              </div>
              {+it.amount > 0 && <CategoryPicker compact categories={categories} value={it.category} onChange={c => edit(k, { category: c })} />}
            </li>))}
        </ul>
        <button className="mt-2 inline-flex items-center gap-1 text-[13px] font-medium text-accent"
          onClick={() => { setItems(is => [...is, { name: '', amount: '0.00', category: r.tx?.category ?? null }]); setDirty(true) }}><Plus size={14} /> Add item</button>
      </div>

      {txId && charge !== undefined && (
        <div className="rounded-xl bg-surface-2 p-3 text-[13px]">
          <div className="mb-1.5 flex justify-between text-ink-2"><span>Charge</span><span className="num font-medium text-ink">{money(charge, true)}</span></div>
          {extra !== null && Math.abs(extra) >= 0.01 && <div className="mb-2 text-[12px] text-ink-3">
            {extra > 0 ? `${money(extra, true)} of tax, tip or fees` : `${money(-extra, true)} of discounts`} spread across the items by price.</div>}
          <div className="space-y-1">{Object.entries(byCat).sort((a, b) => b[1] - a[1]).map(([c, v]) =>
            <div key={c} className="flex justify-between"><span className={cx(c === 'Uncategorized' && 'text-crit')}>{c}</span><span className="num">{money(v, true)}</span></div>)}</div>
        </div>)}

      <div className="flex gap-2">
        {(r.status !== 'applied' || dirty) &&
          <button className="btn btn-primary flex-1 justify-center" disabled={!ok || busy} onClick={save}>
            {busy ? <Loader2 size={15} className="animate-spin" /> : <Check size={15} />} {r.status === 'applied' ? 'Save changes' : 'Save to budget'}</button>}
        {r.status === 'applied' && !dirty &&
          <button className="btn flex-1 justify-center" onClick={async () => { setR(await send('POST', `receipts/${r.id}/undo`)); toast('Charge restored'); onSaved?.(null) }}>
            <Undo2 size={14} /> Undo split</button>}
        <button className="btn justify-center text-crit" onClick={async () => { await send('DELETE', `receipts/${r.id}`); toast('Receipt deleted'); onDeleted?.() }}>
          <Trash2 size={14} /> Delete</button>
      </div>
    </div>)
}

function ChargeRow({ c, on, onClick }: { c: any; on?: boolean; onClick?: () => void }) {
  return (
    <button type="button" onClick={onClick} disabled={!onClick}
      className={cx('flex w-full items-center gap-3 rounded-xl border px-3 py-2 text-left', on ? 'border-accent bg-accent-soft' : 'border-line')}>
      <div className="min-w-0 flex-1">
        <div className="truncate text-[13.5px] font-medium">{c.payee}</div>
        <div className="truncate text-[12px] text-ink-3">{fmtDate(c.date)} · {c.category ?? 'Uncategorized'}{c.account ? ` · ${String(c.account).replace(/\s*\(\d+\)$/, '')}` : ''}</div>
      </div>
      <span className="num text-[13.5px] font-medium">{money(c.amount, true)}</span>
      {c.exact && <Pill tone="good">exact</Pill>}
    </button>)
}

/** Load a receipt by id and show the editor. */
export function ReceiptById({ id, onSaved, onDeleted }: { id: number; onSaved?: (r: any) => void; onDeleted?: () => void }) {
  const [r, setR] = useState<any>(null)
  useEffect(() => { get(`receipts/${id}`).then(setR) }, [id])
  if (!r) return <div className="flex justify-center py-6 text-ink-3"><Loader2 size={18} className="animate-spin" /></div>
  return <ReceiptEditor receipt={r} onSaved={onSaved} onDeleted={onDeleted} />
}
