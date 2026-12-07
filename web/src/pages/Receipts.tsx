import { ArrowRight, Loader2, Package, Receipt, Upload } from 'lucide-react'
import { useRef, useState } from 'react'
import { PageHeader } from '../App'
import { ReceiptById, ReceiptEditor, ReceiptUpload } from '../components/receipts'
import { Card, Empty, Pill, Sheet, Skeleton, cx, useToast } from '../components/ui'
import { fmtDate, money, send, upload } from '../lib/api'
import { useApi } from '../lib/hooks'

export default function Receipts() {
  const list = useApi<any[]>('receipts')
  const [fresh, setFresh] = useState<any | null>(null)
  const [openId, setOpenId] = useState<number | null>(null)
  const close = () => { setFresh(null); setOpenId(null); list.reload() }
  const mine = (list.data ?? []).filter(r => r.source !== 'amazon')
  const todo = mine.filter(r => r.status !== 'applied')
  const done = mine.filter(r => r.status === 'applied')

  return (
    <>
      <PageHeader title="Receipts" sub="Itemize a charge so the budget shows what you actually bought."
        right={<ReceiptUpload label="Upload receipt" className="btn-primary" onDone={setFresh} />} />

      <div className="grid gap-4 lg:grid-cols-2">
        <Card title="Your receipts" action={<span className="text-[12px] text-ink-3">{mine.length}</span>}>
          {!list.data ? <Skeleton className="h-32" />
            : !mine.length ? <Empty icon={<Receipt size={20} />} title="No receipts yet"
                body={<>Take a photo of a receipt (or upload a PDF). Claude reads the items, finds the card charge it paid for, and
                  splits the charge across categories when you save. You can also open any charge in Activity and tap <b>Add receipt</b>.</>} />
            : <>
                {todo.length > 0 && <><div className="label mb-1">Needs a look</div><Rows rows={todo} open={setOpenId} /></>}
                {done.length > 0 && <><div className={cx('label mb-1', todo.length > 0 && 'mt-4')}>Saved to budget</div><Rows rows={done} open={setOpenId} /></>}
              </>}
          <div className="mt-3 text-[12px] leading-relaxed text-ink-3">Photos are sent to Claude under your Claude login to read the items, like questions in Ask. The image is stored on this PC.</div>
        </Card>
        <Amazon />
      </div>

      <Sheet open={!!fresh || openId !== null} onClose={close} title="Receipt">
        {fresh ? <ReceiptEditor receipt={fresh} onSaved={close} onDeleted={close} />
          : openId !== null && <ReceiptById id={openId} onSaved={close} onDeleted={close} />}
      </Sheet>
    </>)
}

function Rows({ rows, open }: { rows: any[]; open: (id: number) => void }) {
  return (
    <ul className="divide-y divide-line">
      {rows.map(r => (
        <li key={r.id}>
          <button className="flex w-full items-center gap-3 py-2.5 text-left" onClick={() => open(r.id)}>
            <div className="min-w-0 flex-1">
              <div className="truncate text-[14px] font-medium">{r.merchant ?? 'Receipt'}</div>
              <div className="truncate text-[12px] text-ink-3">{r.date ? fmtDate(r.date) : 'No date'} · {r.n_items} items{r.preview ? ` · ${r.preview}` : ''}</div>
            </div>
            <span className="num text-[13.5px] font-medium">{money(r.total, true)}</span>
            {r.status === 'unmatched' ? <Pill tone="warn">no charge</Pill> : r.status === 'matched' ? <Pill tone="accent">to save</Pill> : null}
          </button>
        </li>))}
    </ul>)
}

function Amazon() {
  const rev = useApi<any>('amazon/review')
  const ref = useRef<HTMLInputElement>(null)
  const [busy, setBusy] = useState<string | null>(null)
  const [last, setLast] = useState<any | null>(null)
  const toast = useToast()
  const d = rev.data
  const counts = d?.counts ?? {}
  const total = Object.values(counts).reduce((s: number, v: any) => s + v, 0) as number
  const changes = (d?.moves ?? []).filter((m: any) => m.from !== m.to)

  return (
    <Card title={<span className="flex items-center gap-2"><Package size={17} className="text-ink-3" />Amazon orders</span>}
      action={total ? <span className="text-[12px] text-ink-3">{total} shipments</span> : undefined}>
      <input ref={ref} type="file" accept=".csv,text/csv" className="hidden" onChange={async e => {
        const f = e.target.files?.[0]; e.target.value = ''
        if (!f) return
        setBusy('Importing and sorting items…')
        try { const r = await upload('amazon/import', f); setLast(r); rev.set(r.review) }
        catch (err) { toast(String((err as Error).message || err)) } finally { setBusy(null) }
      }} />
      {!total && !busy && <ol className="mb-3 list-decimal space-y-1 pl-5 text-[13px] leading-relaxed text-ink-2">
        <li>On amazon.com go to <b>Account › Request Your Data</b>, choose <b>Your Orders</b> and submit. Amazon emails a download link, sometimes after a few days.</li>
        <li>Unzip it and find <b>Retail.OrderHistory.1.csv</b> (in the "Your Orders" folder).</li>
        <li>Upload it here. Each shipment is matched to its Amazon charge and the items are sorted into categories. Nothing changes in your budget until you apply.</li>
      </ol>}
      {last && <div className="mb-3 rounded-xl bg-surface-2 p-3 text-[13px] text-ink-2">
        Read {last.shipments} shipments since {fmtDate(last.since, { month: 'short', year: 'numeric' })}: {last.new} new, {last.matched_new} matched to a charge.
        {last.categorize_error && <div className="mt-1 text-crit">Couldn't sort items: {last.categorize_error}</div>}</div>}
      {d && total > 0 && <>
        <div className="mb-3 flex flex-wrap gap-1.5 text-[12px]">
          {counts.applied ? <Pill tone="good">{counts.applied} applied</Pill> : null}
          {d.ready.length ? <Pill tone="accent">{d.ready.length} ready</Pill> : null}
          {counts.unmatched ? <Pill tone="neutral">{counts.unmatched} no matching charge</Pill> : null}
          {d.uncategorized_items ? <Pill tone="warn">{d.uncategorized_items} items unsorted</Pill> : null}
        </div>
        {d.ready.length > 0 && <>
          <div className="label mb-1.5">Applying would move</div>
          {changes.length ? <ul className="mb-3 space-y-1.5 text-[13px]">
            {changes.slice(0, 12).map((m: any, k: number) => (
              <li key={k} className="flex items-center gap-1.5">
                <span className="min-w-0 truncate text-ink-3">{m.from}</span><ArrowRight size={12} className="shrink-0 text-ink-3" />
                <span className="min-w-0 flex-1 truncate font-medium">{m.to}</span><span className="num">{money(m.amount)}</span></li>))}
          </ul> : <div className="mb-3 text-[13px] text-ink-3">Nothing changes category; applying just adds the item detail.</div>}
          <button className="btn btn-primary w-full justify-center" disabled={!!busy} onClick={async () => {
            setBusy('Applying…')
            try { const r = await send('POST', 'amazon/apply', { ids: d.ready }); toast(`${r.applied} Amazon charges itemized`); rev.reload() }
            catch (err) { toast(String((err as Error).message || err)) } finally { setBusy(null) }
          }}>Apply {d.ready.length} orders to the budget</button>
        </>}
        {counts.unmatched > 0 && <div className="mt-2 text-[12px] leading-relaxed text-ink-3">Shipments without a match were usually paid with a gift card, points,
          or a card that isn't linked, or the charge hasn't posted yet. Re-uploading later picks up new ones.</div>}
      </>}
      <button className="btn mt-3 w-full justify-center" disabled={!!busy} onClick={() => ref.current?.click()}>
        {busy ? <><Loader2 size={15} className="animate-spin" /> {busy}</> : <><Upload size={15} /> {total ? 'Upload a newer order history' : 'Upload order history (.csv)'}</>}
      </button>
    </Card>)
}
