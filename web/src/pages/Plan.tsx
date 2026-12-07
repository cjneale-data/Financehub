import { CalendarPlus, CircleAlert, CircleCheck, FlaskConical, Pencil, Repeat, TriangleAlert } from 'lucide-react'
import { useState } from 'react'
import { PageHeader, useShared } from '../App'
import { ForecastChart } from '../components/charts'
import { Card, CategoryPicker, Meter, Pill, Sheet, Skeleton, cx, useToast } from '../components/ui'
import { fmtDate, money, monthLabel, send } from '../lib/api'
import { useApi } from '../lib/hooks'

const HEALTH: Record<string, { tone: 'good' | 'warn' | 'crit' | 'neutral'; label: string }> = {
  'on track': { tone: 'good', label: 'On track' }, tight: { tone: 'warn', label: 'Tight' },
  'at risk': { tone: 'crit', label: 'At risk' }, overdue: { tone: 'crit', label: 'Overdue' },
}

export default function Plan() {
  const [basis, setBasis] = useState<Basis>('budget')
  const plan = useApi(`plan?basis=${basis}`)
  const fc = useApi(`forecast?basis=${basis}&months=24`)
  const [edit, setEdit] = useState<any | null>(null)
  const [whatIf, setWhatIf] = useState<any | null>(null)
  const reload = () => { plan.reload(); fc.reload() }

  const planned: Record<string, string[]> = {}
  for (const p of fc.data?.planned_flows ?? []) (planned[p.date.slice(0, 7)] ??= []).push(`${p.label} ${money(-p.amount)}`)
  const flag: string | undefined = plan.data?.flags?.[0]
  const tone = flag?.startsWith('RED') ? 'crit' : flag?.startsWith('AMBER') ? 'warn' : 'good'
  const s = fc.data?.summary

  return (
    <>
      <PageHeader title="Plan" sub="Big expenses coming up, what to set aside for them, and where your cash is headed."
        right={<div className="flex items-center gap-2">
          <div className="flex rounded-[10px] border border-line bg-surface p-0.5" title="On budget: you spend exactly your budget. Past year: repeats the last 12 months incl. lumpy ones. Recent: the last 4 months continue.">
            {BASES.map(([b, label]) => (
              <button key={b} onClick={() => setBasis(b)} className={cx('whitespace-nowrap rounded-lg px-2.5 py-1 text-[12.5px] font-medium sm:px-3', basis === b ? 'bg-surface-2 text-ink' : 'text-ink-3')}>
                {label}</button>))}
          </div>
          <button className="btn btn-primary" onClick={() => setEdit({ name: '', amount: '', target_date: '', saved: 0, priority: 2 })}><CalendarPlus size={15} /> Add<span className="hidden sm:inline"> expense</span></button>
        </div>} />

      {flag && (
        <div className={cx('fade-in mb-4 flex items-start gap-3 rounded-2xl px-4 py-3 text-[13.5px]',
          tone === 'crit' ? 'bg-crit-soft text-crit' : tone === 'warn' ? 'bg-warn-soft text-warn' : 'bg-good-soft text-good')}>
          {tone === 'crit' ? <CircleAlert size={18} className="mt-px shrink-0" /> : tone === 'warn' ? <TriangleAlert size={18} className="mt-px shrink-0" /> : <CircleCheck size={18} className="mt-px shrink-0" />}
          <span>{flag.split(': ').slice(1).join(': ').replace(/^./, c => c.toUpperCase())}</span>
        </div>
      )}

      <div className="grid grid-cols-2 gap-4 lg:grid-cols-4">
        <Mini k="Regular income" v={s && s.monthly_income + s.extra_pay_monthly} suffix="/mo" />
        <Mini k="Bills" v={s?.monthly_bills} suffix="/mo" />
        <Mini k={basis === 'budget' ? 'Rest of budget + investing' : 'Everyday + irregular'} v={s && s.everyday_monthly + s.irregular_monthly} suffix="/mo" />
        <Mini k="Left over before plans" v={s?.monthly_surplus_before_plans} suffix="/mo" signed
          sub={s?.monthly_surplus_base_pay_only !== undefined ? `${s.monthly_surplus_base_pay_only >= 0 ? '+' : ''}${money(s.monthly_surplus_base_pay_only)} on base pay alone` : undefined} />
      </div>
      {basis === 'budget' && s?.budget_detail && (
        <div className="mt-2 text-[12.5px] text-ink-3">If you spend exactly your budget ({money(s.budget_detail.budget_total)}/mo) and move {money(s.budget_detail.investing)}/mo to investments.
          Bills go out on their real dates{s.budget_detail.planned_categories?.length ? `; ${s.budget_detail.planned_categories.join(', ')} is paid on its planned date instead of monthly` : ''}.
          Switch to Past year or Recent to see where your actual spending is heading.</div>)}
      {s?.windfalls_last_12m_not_forecast > 0 && (
        <div className="mt-2 text-[12.5px] text-ink-3">{money(s.windfalls_last_12m_not_forecast)} of one-off money in the past year (gifts, refunds, deposits) isn't assumed to happen again.</div>
      )}

      <div className="mt-4 grid gap-4 lg:grid-cols-[1fr_1.25fr]">
        <Card title="Coming up" action={plan.data && <span className="num text-[12.5px] text-ink-3">set aside {money(plan.data.total_monthly_set_aside)}/mo</span>}>
          {!plan.data ? <Skeleton className="h-48" /> : plan.data.items.length === 0 ? (
            <div className="py-8 text-center">
              <div className="text-[14px] font-medium">Nothing planned yet</div>
              <div className="mx-auto mt-1 max-w-xs text-[13px] text-ink-3">Add what you know is coming: car repairs, insurance renewals, trips, a new laptop, the roof.</div>
              <button className="btn mt-4" onClick={() => setEdit({ name: '', amount: '', target_date: '', saved: 0, priority: 2 })}><CalendarPlus size={15} /> Add your first</button>
            </div>
          ) : (
            <ol className="relative ml-2 border-l border-line">
              {plan.data.items.map((it: any) => {
                const h = HEALTH[it.health] ?? { tone: 'neutral', label: it.health }
                const need = it.amount
                return (
                  <li key={it.id} className="relative pb-5 pl-5 last:pb-0">
                    <span className={cx('absolute top-1.5 -left-[5px] h-[9px] w-[9px] rounded-full ring-4 ring-surface',
                      h.tone === 'good' ? 'bg-good' : h.tone === 'warn' ? 'bg-warn' : h.tone === 'crit' ? 'bg-crit' : 'bg-ink-3')} />
                    <div className="flex items-start justify-between gap-2">
                      <div className="min-w-0">
                        <div className="flex items-center gap-2 text-[14px] font-semibold">{it.name}
                          {it.repeat_months && <Repeat size={13} className="text-ink-3" />}</div>
                        <div className="text-[12px] text-ink-3">{fmtDate(it.target_date, { month: 'short', year: 'numeric' })} · {it.months_left ?? 0} months away</div>
                      </div>
                      <div className="flex items-center gap-1.5">
                        <Pill tone={h.tone}>{h.label}</Pill>
                        <button className="rounded-md p-1 text-ink-3 hover:bg-surface-2" onClick={() => setEdit(it)}><Pencil size={14} /></button>
                      </div>
                    </div>
                    <div className="mt-2.5"><Meter value={it.saved} max={need} height={6} /></div>
                    <div className="num mt-1.5 flex justify-between text-[12px] text-ink-3">
                      <span>{money(it.saved)} saved of {money(need)}</span>
                      <span className="font-medium text-ink-2">{money(it.monthly_set_aside)}/mo</span>
                    </div>
                  </li>)
              })}
            </ol>
          )}
        </Card>

        <Card title="Cash outlook · 2 years" action={<button className="btn h-8" onClick={() => setWhatIf({ name: 'New purchase', amount: 5000, date: new Date(Date.now() + 90 * 864e5).toISOString().slice(0, 10) })}><FlaskConical size={14} /> What if…</button>}>
          {!fc.data ? <Skeleton className="h-72" /> : <>
            <ForecastChart rows={whatIf?.result?.monthly ?? fc.data.monthly} buffer={1000} height={300} plannedLabels={planned}
              compareP10={whatIf?.result ? fc.data.monthly.map((r: any) => r.p10) : undefined} />
            <div className="mt-2 flex flex-wrap gap-x-4 gap-y-1 text-[12px] text-ink-3">
              <Legend c="var(--accent)" l="Expected" /><Legend c="var(--band)" l="Likely range" box /><Legend c="var(--orange)" l="Planned expense" />
              <Legend c="var(--crit)" l="$1,000 cushion" dash />{whatIf?.result && <Legend c="var(--ink-3)" l="Bad case before what-if" dash />}
            </div>
            {fc.data.summary.lowest_p10 < 1000 && !whatIf?.result && (
              <div className="mt-3 rounded-xl bg-surface-2 p-3 text-[13px] text-ink-2">
                In a bad stretch, cash could drop to <span className="num font-semibold text-crit">{money(fc.data.summary.lowest_p10)}</span> by {monthLabel(fc.data.summary.lowest_p10_month, true)}.
              </div>)}
          </>}
          {whatIf && <WhatIfPanel w={whatIf} set={setWhatIf} basis={basis} />}
        </Card>
      </div>

      <GoalsCard />

      <Sheet open={!!edit} onClose={() => setEdit(null)} title={edit?.id ? 'Edit planned expense' : 'Add planned expense'}>
        {edit && <PlanForm item={edit} onDone={() => { setEdit(null); reload() }} />}
      </Sheet>
    </>
  )
}

function WhatIfPanel({ w, set, basis }: { w: any; set: (w: any) => void; basis: string }) {
  const [busy, setBusy] = useState(false)
  const run = async () => {
    setBusy(true)
    const r = await send('POST', 'forecast/whatif', { name: w.name, amount: +w.amount, date: w.date, basis })
    set({ ...w, result: r }); setBusy(false)
  }
  const r = w.result
  return (
    <div className="fade-in mt-4 rounded-xl border border-line p-3">
      <div className="grid grid-cols-[1fr_110px_140px] gap-2">
        <input className="input" value={w.name} onChange={e => set({ ...w, name: e.target.value, result: null })} />
        <input className="input num" type="number" value={w.amount} onChange={e => set({ ...w, amount: e.target.value, result: null })} />
        <input className="input" type="date" value={w.date} onChange={e => set({ ...w, date: e.target.value, result: null })} />
      </div>
      <div className="mt-2 flex items-center gap-2">
        <button className="btn btn-primary h-8" onClick={run} disabled={busy}>{busy ? 'Running…' : 'Test it'}</button>
        <button className="btn h-8" onClick={() => set(null)}>Clear</button>
        {r && <span className={cx('text-[13px] font-medium', r.fits ? 'text-good' : 'text-crit')}>
          {r.fits ? '✓ Fits: cash stays above the cushion even in a bad stretch.' : '✖ Would push you under the cushion in a bad stretch.'}</span>}
      </div>
      {r && <div className="num mt-2 text-[12.5px] text-ink-3">Lowest bad-case cash: {money(r.lowest_before)} → <span className="font-semibold text-ink">{money(r.lowest_after)}</span> ({monthLabel(r.lowest_month, true)})</div>}
    </div>
  )
}

function GoalsCard() {
  const { data } = useApi<any>('goals')
  const [view, setView] = useState<'on_budget' | 'habits_unchanged' | 'base_pay_only'>('on_budget')
  if (!data) return <Skeleton className="mt-4 h-48 rounded-2xl" />
  const dated = data.goals.filter((g: any) => g.deadline)
  const s = data.summary
  if (!dated.length) return null
  const VIEWS: [typeof view, string][] = [['on_budget', 'On budget'], ['habits_unchanged', 'Current habits'], ['base_pay_only', 'Base pay only']]
  const late = dated.filter((g: any) => !g[view]?.on_time).length
  return (
    <Card title="Savings goals" className="mt-4"
      action={<div className="flex rounded-[10px] border border-line bg-surface p-0.5">
        {VIEWS.map(([v, l]) => <button key={v} onClick={() => setView(v)}
          className={cx('whitespace-nowrap rounded-lg px-2 py-0.5 text-[12px] font-medium', view === v ? 'bg-surface-2 text-ink' : 'text-ink-3')}>{l}</button>)}
      </div>}>
      {s && <div className="-mt-1 mb-3 text-[13px] leading-relaxed text-ink-2">
        These goals need <span className="num font-semibold">{money(s.total_still_needed)}</span> more by {monthLabel(s.last_deadline, true)}
        {' '}(<span className="num">{money(s.monthly_if_parallel_total)}/mo</span> to hit every date). The plan leaves about
        {' '}<span className="num font-semibold">{money(s.surplus_through_last_deadline)}</span> by then.
        {late > 0 ? <span className="font-medium text-crit"> {late} of {dated.length} miss their date.</span>
                  : <span className="font-medium text-good"> All on time.</span>}
        <span className="text-ink-3"> Money goes to the nearest deadline first.</span>
      </div>}
      <ul className="grid gap-4 md:grid-cols-3">
        {dated.map((g: any) => {
          const c = g[view]
          const have = g.current
          return (
            <li key={g.name} className="min-w-0 rounded-xl border border-line p-3.5">
              <div className="flex items-start justify-between gap-2">
                <div className="min-w-0">
                  <div className="truncate text-[14px] font-semibold">{g.name}</div>
                  <div className="text-[12px] text-ink-3">{money(g.target)} by {monthLabel(g.deadline, true)}</div>
                </div>
                <Pill tone={c?.on_time ? 'good' : c?.reached ? 'warn' : 'crit'}>
                  {c?.on_time ? 'On time' : c?.reached ? `Reached ${monthLabel(c.reached)}` : 'Not reached'}</Pill>
              </div>
              <div className="mt-3"><Meter value={have} max={g.target} height={6} /></div>
              <div className="num mt-1 flex justify-between text-[11.5px] text-ink-3">
                <span>{money(have)} saved</span><span>{Math.round(100 * have / g.target)}%</span>
              </div>
              <div className="num mt-2 text-[12.5px] leading-relaxed text-ink-2">
                {money(g.monthly_if_parallel)}/mo hits the date on its own.
                {c && !c.on_time && c.short_at_deadline > 0 && <> Plan is <span className="font-medium text-crit">{money(c.short_at_deadline)}</span> short at the deadline.</>}
              </div>
            </li>)
        })}
      </ul>
      {s && <div className="mt-3 text-[12px] text-ink-3">
        Assumes no interest. {view === 'on_budget' ? `Includes average bonuses (about ${money(s.plan_surplus_monthly - s.plan_surplus_base_pay_only)}/mo).` :
          view === 'habits_unchanged' ? `Spending stays ${money(s.habit_gaps_monthly)}/mo over budget, as on the Issues tab.` : 'No bonuses.'}
        {' '}One-off money ({money(s.windfalls_last_12m_not_forecast)} last year) isn't counted.
      </div>}
    </Card>)
}

function PlanForm({ item, onDone }: { item: any; onDone: () => void }) {
  const { categories } = useShared()
  const toast = useToast()
  const [f, setF] = useState({ ...item, repeat: !!item.repeat_months })
  const up = (k: string, v: any) => setF((x: any) => ({ ...x, [k]: v }))
  const ok = f.name && +f.amount > 0 && f.target_date
  const save = async () => {
    await send('POST', 'plan', {
      id: f.id ?? null, name: f.name, amount: +f.amount, target_date: f.target_date, saved: +f.saved || 0,
      repeat_months: f.repeat ? +(f.repeat_months || 12) : null, priority: +f.priority || 2, category: f.category ?? null,
      notes: f.notes || null, status: f.status || 'planned',
    })
    toast(f.id ? 'Plan updated' : `${f.name} added to your plan`); onDone()
  }
  return (
    <div className="space-y-4">
      <L label="What is it?"><input className="input" autoFocus value={f.name} placeholder="e.g. New tires" onChange={e => up('name', e.target.value)} /></L>
      <div className="grid grid-cols-2 gap-3">
        <L label="Cost"><input className="input num" type="number" value={f.amount} onChange={e => up('amount', e.target.value)} /></L>
        <L label="When"><input className="input" type="date" value={f.target_date?.slice(0, 10)} onChange={e => up('target_date', e.target.value)} /></L>
      </div>
      <L label="Already saved toward it"><input className="input num" type="number" value={f.saved} onChange={e => up('saved', e.target.value)} /></L>
      <L label="Priority">
        <div className="flex gap-2">{[[1, 'Must'], [2, 'Should'], [3, 'Nice to have']].map(([v, l]) => (
          <button key={v} onClick={() => up('priority', v)} className={cx('btn flex-1 justify-center', +f.priority === v && 'border-accent bg-accent-soft text-accent')}>{l}</button>))}
        </div>
      </L>
      <label className="flex items-center gap-2 text-[13.5px]"><input type="checkbox" checked={f.repeat} onChange={e => up('repeat', e.target.checked)} />
        Repeats every <input className="input num h-8 w-16" type="number" value={f.repeat_months ?? 12} onChange={e => up('repeat_months', e.target.value)} disabled={!f.repeat} /> months</label>
      <L label="Category (optional)"><CategoryPicker categories={categories} value={f.category ?? null} onChange={c => up('category', c)} /></L>
      <L label="Notes"><input className="input" value={f.notes ?? ''} onChange={e => up('notes', e.target.value)} /></L>
      <div className="flex gap-2 pt-2">
        {f.id && <>
          <button className="btn" onClick={async () => { await send('POST', 'plan', { ...f, amount: +f.amount, saved: +f.saved, status: 'done', repeat_months: f.repeat ? +f.repeat_months : null }); toast('Marked done'); onDone() }}>Mark done</button>
          <button className="btn text-crit" onClick={async () => { await send('DELETE', `plan/${f.id}`); toast('Removed'); onDone() }}>Delete</button>
        </>}
        <button className="btn btn-primary ml-auto" disabled={!ok} onClick={save}>Save</button>
      </div>
    </div>
  )
}

function L({ label, children }: { label: string; children: React.ReactNode }) { return <div><div className="label mb-1.5">{label}</div>{children}</div> }

type Basis = 'budget' | '12m' | 'recent'
const BASES: [Basis, string][] = [['budget', 'On budget'], ['12m', 'Past year'], ['recent', 'Recent']]

function Mini({ k, v, suffix, signed, sub }: { k: string; v?: number; suffix?: string; signed?: boolean; sub?: string }) {
  return (
    <div className="card fade-in p-4">
      <div className="label">{k}</div>
      {v === undefined ? <Skeleton className="mt-2 h-6 w-20" /> :
        <div className={cx('num mt-1.5 text-[20px] font-semibold tracking-[-0.02em]', signed && (v < 0 ? 'text-crit' : 'text-good'))}>
          {signed && v > 0 ? '+' : ''}{money(v)}<span className="text-[13px] font-normal text-ink-3">{suffix}</span></div>}
      {sub && <div className="mt-0.5 text-[11.5px] text-ink-3">{sub}</div>}
    </div>
  )
}

function Legend({ c, l, box, dash }: { c: string; l: string; box?: boolean; dash?: boolean }) {
  return <span className="flex items-center gap-1.5">
    {box ? <span className="h-2.5 w-3.5 rounded-sm" style={{ background: c }} />
      : dash ? <span className="w-3.5 border-t-2 border-dashed" style={{ borderColor: c }} />
      : <span className="h-2 w-2 rounded-full" style={{ background: c }} />}{l}</span>
}
