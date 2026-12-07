import { ArrowLeft, CircleAlert, FlaskConical, NotebookPen, Pencil, Plus, RefreshCw, Trash2 } from 'lucide-react'
import { useEffect, useState } from 'react'
import { PageHeader } from '../App'
import { ForecastChart } from '../components/charts'
import { Card, Empty, Sheet, Skeleton, cx, useToast } from '../components/ui'
import { fmtDate, money, send } from '../lib/api'
import { useApi, useHashRoute } from '../lib/hooks'

type Field = { key: string; label: string; type: string; default: any; group: string; help: string }
type Kind = { id: string; title: string; description: string; defaults: Record<string, any>; fields: Field[] }
type Metric = { label: string; value: number | string | null; format: string; tone?: string; sub?: string }

const fmt = (v: any, f = 'money') =>
  v === null || v === undefined ? '–'
    : f === 'money' ? money(v) : f === 'pct' ? `${(v * 100).toFixed(1)}%` : f === 'number' ? Number(v).toLocaleString() : String(v)
const signed = (v: number | null) => (v === null || v === undefined ? '–' : (v > 0 ? '+' : '') + money(v))
const TONE: Record<string, string> = { good: 'text-good', crit: 'text-crit', warn: 'text-warn', neutral: 'text-ink' }

/** Saved what-if analyses (job offers, new costs...). Inputs and results live only in the local database. */
export default function Studies() {
  const [route, go] = useHashRoute()
  const id = new URLSearchParams(route.split('?')[1] ?? '').get('id')
  const kinds = useApi<Kind[]>('studies/kinds')
  const list = useApi<any[]>('studies')
  const [editor, setEditor] = useState<{ kind?: Kind; id?: number; title?: string; inputs?: Record<string, any> } | null>(null)

  if (id) return <Detail id={+id} kinds={kinds.data ?? []} back={() => { list.reload(); go('scenarios') }}
    editor={editor} setEditor={setEditor} />

  return (
    <>
      <PageHeader title="Scenarios" sub="Private what-ifs (a job offer, a new monthly cost) run against your real numbers. Saved only on this computer."
        right={<button className="btn btn-primary" onClick={() => setEditor({})}><Plus size={15} /> New scenario</button>} />
      {!list.data ? <Skeleton className="h-40 rounded-2xl" />
        : list.data.length === 0 ? (
          <Card><Empty icon={<FlaskConical size={22} />} title="No scenarios yet"
            body={<>Try <b>Job offer</b> to see what a new job's pay and benefits do to your monthly cash, retirement and 2-year forecast.
              You can also ask Claude to run one and post a write-up here.</>} /></Card>
        ) : (
          <div className="grid gap-3 md:grid-cols-2">
            {list.data.map(s => (
              <a key={s.id} href={`#/scenarios?id=${s.id}`} className="card fade-in block px-5 py-4 transition-colors hover:bg-surface-2">
                <div className="flex items-center gap-2 text-[12px] text-ink-3">
                  <span className="rounded-md bg-surface-2 px-1.5 py-0.5 font-medium">{kinds.data?.find(k => k.id === s.kind)?.title ?? s.kind}</span>
                  <span>Updated {fmtDate(s.updated_at)}</span>
                  {s.has_notes && <span className="flex items-center gap-1"><NotebookPen size={12} /> notes</span>}
                </div>
                <div className="mt-1.5 text-[15px] font-semibold">{s.title}</div>
                {s.headline && <div className="mt-1 text-[13px] text-ink-2">{s.headline}</div>}
              </a>
            ))}
          </div>
        )}
      <Editor state={editor} kinds={kinds.data ?? []} onClose={() => setEditor(null)}
        onSaved={(s) => { setEditor(null); list.reload(); go(`scenarios?id=${s.id}`) }} setState={setEditor} />
    </>
  )
}

function Detail({ id, kinds, back, editor, setEditor }:
  { id: number; kinds: Kind[]; back: () => void; editor: any; setEditor: (e: any) => void }) {
  const s = useApi<any>(`studies/${id}`)
  const toast = useToast()
  const [busy, setBusy] = useState(false)
  const [notes, setNotes] = useState<string | null>(null)
  const kind = kinds.find(k => k.id === s.data?.kind)
  const r = s.data?.result

  const act = async (fn: () => Promise<any>, msg: string) => {
    setBusy(true)
    try { await fn(); toast(msg); s.reload() } catch (e) { toast(String((e as Error).message || e)) } finally { setBusy(false) }
  }

  if (s.error) return <Card><div className="text-[14px] text-ink-3">Scenario not found. <button className="underline" onClick={back}>Back</button></div></Card>
  if (!s.data) return <Skeleton className="h-64 rounded-2xl" />

  return (
    <>
      <button onClick={back} className="mb-3 flex items-center gap-1.5 text-[13px] text-ink-3 hover:text-ink"><ArrowLeft size={14} /> All scenarios</button>
      <PageHeader title={s.data.title} sub={<>{kind?.title ?? s.data.kind} · run {fmtDate(s.data.updated_at, { month: 'short', day: 'numeric', year: 'numeric' })}</>}
        right={<div className="flex gap-2">
          <button className="btn" disabled={busy} onClick={() => act(() => send('POST', `studies/${id}/rerun`), 'Re-run with your latest data')}><RefreshCw size={14} /> <span className="hidden sm:inline">Re-run</span></button>
          <button className="btn" onClick={() => kind && setEditor({ kind, id, title: s.data.title, inputs: s.data.inputs })}><Pencil size={14} /> <span className="hidden sm:inline">Edit</span></button>
          <button className="btn" disabled={busy} onClick={() => act(async () => { await send('DELETE', `studies/${id}`); back() }, 'Deleted')}><Trash2 size={14} /></button>
        </div>} />

      {r && <>
        <div className="mb-4 text-[16px] font-medium leading-snug">{r.headline}</div>
        <div className="grid grid-cols-2 gap-3 lg:grid-cols-4">
          {r.metrics.map((m: Metric) => (
            <div key={m.label} className="card fade-in px-4 py-3.5">
              <div className="label">{m.label}</div>
              <div className={cx('num mt-1 text-[22px] font-semibold tracking-[-0.02em]', TONE[m.tone ?? 'neutral'])}>
                {m.format === 'money' && typeof m.value === 'number' && m.value > 0 && m.label.toLowerCase().includes('change') ? '+' : ''}{fmt(m.value, m.format)}</div>
              {m.sub && <div className="mt-0.5 text-[12px] leading-snug text-ink-3">{m.sub}</div>}
            </div>
          ))}
        </div>

        {r.flags?.length > 0 && (
          <div className="mt-4 space-y-2">
            {r.flags.map((f: string) => (
              <div key={f} className="flex items-start gap-2.5 rounded-2xl bg-warn-soft px-4 py-3 text-[13.5px] text-warn">
                <CircleAlert size={17} className="mt-px shrink-0" />{f}</div>))}
          </div>)}

        {r.forecast && (
          <Card className="mt-4" title="Cash outlook · 2 years">
            <ForecastChart rows={r.forecast.rows} buffer={r.forecast.buffer} compareP10={r.forecast.compare_p50} compareLabel="Expected, without this" />
            <div className="mt-2 flex flex-wrap gap-x-5 gap-y-1 text-[12px] text-ink-3">
              <span className="flex items-center gap-1.5"><span className="w-4 border-t-2" style={{ borderColor: 'var(--accent)' }} /> With this scenario (expected)</span>
              <span className="flex items-center gap-1.5"><span className="w-4 border-t-2 border-dashed" style={{ borderColor: 'var(--ink-3)' }} /> Without it</span>
              <span>Shaded: bad case to good case</span>
            </div>
          </Card>)}

        {r.table && (
          <Card className="mt-4" title="Side by side" pad={false}>
            <div className="overflow-x-auto px-5 pb-4">
              <table className="w-full text-[13.5px]">
                <thead><tr className="text-left text-ink-3">
                  {r.table.columns.map((c: string, i: number) => <th key={i} className={cx('py-2 font-medium', i > 0 && 'text-right')}>{c}</th>)}
                </tr></thead>
                <tbody>
                  {r.table.rows.map((row: any[]) => (
                    <tr key={row[0]} className="border-t border-line">
                      <td className="py-2 pr-3 text-ink-2">{row[0]}</td>
                      {row.slice(1).map((v, i) => (
                        <td key={i} className={cx('num py-2 text-right', i === row.length - 2 && ((r.table.lower_is_better?.includes(row[0]) ? -v : v) > 0 ? 'text-good' : (r.table.lower_is_better?.includes(row[0]) ? -v : v) < 0 ? 'text-crit' : ''))}>
                          {i === row.length - 2 ? signed(v) : fmt(v, r.table.format)}</td>))}
                    </tr>))}
                </tbody>
              </table>
            </div>
          </Card>)}
      </>}

      <Card className="mt-4" title="Notes" action={notes === null
        ? <button className="btn h-8" onClick={() => setNotes(s.data.notes ?? '')}><NotebookPen size={14} /> {s.data.notes ? 'Edit' : 'Add'}</button>
        : <div className="flex gap-2">
          <button className="btn h-8" onClick={() => setNotes(null)}>Cancel</button>
          <button className="btn btn-primary h-8" onClick={() => act(() => send('PUT', `studies/${id}`, { notes }), 'Notes saved').then(() => setNotes(null))}>Save</button>
        </div>}>
        {notes !== null
          ? <textarea className="input h-56 w-full py-2 leading-relaxed" value={notes} onChange={e => setNotes(e.target.value)}
            placeholder="Your thinking, questions for the recruiter, or a write-up from Claude." />
          : s.data.notes
            ? <div className="whitespace-pre-wrap text-[14px] leading-relaxed text-ink-2">{s.data.notes}</div>
            : <div className="text-[13.5px] text-ink-3">No notes yet. Ask Claude Code to analyze this scenario and post its write-up with
              <code className="mx-1 rounded bg-surface-2 px-1">python -m finance study note {id} --file notes.md</code>, or add your own.</div>}
      </Card>

      {r?.assumptions?.length > 0 && (
        <Card className="mt-4" title="Assumptions">
          <ul className="list-disc space-y-1 pl-5 text-[13px] text-ink-3">{r.assumptions.map((a: string) => <li key={a}>{a}</li>)}</ul>
        </Card>)}

      <Editor state={editor} kinds={kinds} onClose={() => setEditor(null)} setState={setEditor}
        onSaved={() => { setEditor(null); s.reload() }} />
    </>
  )
}

function Editor({ state, kinds, onClose, onSaved, setState }:
  { state: any; kinds: Kind[]; onClose: () => void; onSaved: (s: any) => void; setState: (s: any) => void }) {
  const toast = useToast()
  const [title, setTitle] = useState('')
  const [vals, setVals] = useState<Record<string, any>>({})
  const [busy, setBusy] = useState(false)
  const kind: Kind | undefined = state?.kind

  useEffect(() => {
    if (!kind) return
    setTitle(state.title ?? '')
    const init: Record<string, any> = {}
    for (const f of kind.fields) if (f.default !== null && f.default !== undefined) init[f.key] = f.default
    setVals({ ...init, ...kind.defaults, ...(state.inputs ?? {}) })
  }, [kind, state?.id])

  const save = async () => {
    setBusy(true)
    try {
      const body = { kind: kind!.id, title: title || kind!.title, inputs: vals }
      const s = state.id ? await send('PUT', `studies/${state.id}`, body) : await send('POST', 'studies', body)
      onSaved(s)
    } catch (e) { toast(String((e as Error).message || e)) } finally { setBusy(false) }
  }

  const groups: string[] = kind ? [...new Set(kind.fields.map(f => f.group))] : []
  return (
    <Sheet open={!!state} onClose={onClose} title={kind ? (state.id ? `Edit ${kind.title.toLowerCase()}` : kind.title) : 'New scenario'}>
      {!kind ? (
        <div className="space-y-2.5">
          {kinds.map(k => (
            <button key={k.id} onClick={() => setState({ kind: k })} className="w-full rounded-xl border border-line px-4 py-3 text-left hover:bg-surface-2">
              <div className="text-[14.5px] font-semibold">{k.title}</div>
              <div className="mt-0.5 text-[12.5px] leading-snug text-ink-3">{k.description}</div>
            </button>))}
        </div>
      ) : (
        <div className="space-y-5">
          <label className="block"><div className="label mb-1">Name</div>
            <input className="input w-full" value={title} placeholder={kind.title} onChange={e => setTitle(e.target.value)} /></label>
          {groups.map(g => (
            <div key={g}>
              {g && <div className="mb-2 text-[13px] font-semibold">{g}</div>}
              <div className="grid grid-cols-2 gap-3">
                {kind.fields.filter(f => f.group === g).map(f => (
                  <label key={f.key} className="block" title={f.help}>
                    <div className="label mb-1 truncate">{f.label}{f.type === 'percent' ? ' (%)' : ''}</div>
                    <input className="input w-full"
                      type={f.type === 'date' ? 'date' : f.type === 'text' || f.type === 'state' ? 'text' : 'number'}
                      inputMode={f.type === 'date' || f.type === 'text' || f.type === 'state' ? undefined : 'decimal'}
                      value={vals[f.key] ?? ''} placeholder={f.type === 'money' ? '$0' : ''}
                      onChange={e => setVals(v => ({ ...v, [f.key]: e.target.value === '' ? null : (['money', 'percent', 'number'].includes(f.type) ? Number(e.target.value) : e.target.value) }))} />
                    {f.help && <div className="mt-0.5 truncate text-[11px] text-ink-3">{f.help}</div>}
                  </label>))}
              </div>
            </div>))}
          <div className="flex justify-end gap-2 pt-1">
            {!state.id && <button className="btn" onClick={() => setState({})}>Back</button>}
            <button className="btn btn-primary" disabled={busy} onClick={save}><FlaskConical size={15} /> {busy ? 'Running…' : 'Run & save'}</button>
          </div>
        </div>
      )}
    </Sheet>
  )
}
