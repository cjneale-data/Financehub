import { AlertTriangle, ArrowRight, CalendarClock, CircleAlert, Inbox, Sparkles } from 'lucide-react'
import { useState } from 'react'
import { PageHeader, useShared } from '../App'
import { ForecastChart } from '../components/charts'
import { Avatar, Card, Meter, Pill, Skeleton, cx } from '../components/ui'
import { fmtDate, money, monthLabel, relDay } from '../lib/api'
import { useApi } from '../lib/hooks'

export default function Home() {
  const { summary: s, categories, go } = useShared()
  const budget = useApi('budget')
  const upcoming = useApi<any[]>('upcoming?days=14')
  const [allBills, setAllBills] = useState(false)
  const fc = useApi('forecast?months=24')
  const anom = useApi<any[]>('anomalies')
  const groupOf = (c: string) => categories.find(x => x.name === c)?.group_name

  const hour = new Date().getHours()
  const hello = hour < 12 ? 'Good morning' : hour < 18 ? 'Good afternoon' : 'Good evening'
  const sts = s?.safe_to_spend
  const nw = s?.net_worth

  // plain-English "needs attention" list, most important first
  const notes: { tone: 'crit' | 'warn' | 'accent'; text: string; to?: string }[] = []
  if (fc.data && fc.data.summary.monthly_surplus_before_plans < 0)
    notes.push({ tone: 'crit', text: `On a 12-month view you spend ${money(-fc.data.summary.monthly_surplus_before_plans)}/mo more than regular pay brings in.`, to: 'plan' })
  const brows: any[] = budget.data?.rows ?? []
  for (const r of brows.filter(r => r.variability !== 'unbudgeted' && r.remaining < 0 && r.actual > 0))
    notes.push({ tone: 'crit', text: `${r.category} is ${money(-r.remaining)} over budget.`, to: 'budget' })
  for (const r of brows.filter(r => r.pace > 1.25 && r.remaining >= 0 && r.actual > 0))
    notes.push({ tone: 'warn', text: `${r.category} is running ahead of pace (${money(r.actual)} of ${money(r.available)}).`, to: 'budget' })
  if (s?.to_review) notes.push({ tone: 'accent', text: `${s.to_review} new transactions to review.`, to: 'review' })
  for (const a of nw?.stale_accounts ?? []) notes.push({ tone: 'warn', text: `${a} hasn't updated in a while.` })

  const spent = brows.reduce((t, r) => t + (r.actual || 0), 0)
  const avail = brows.reduce((t, r) => t + Math.max(r.available || 0, 0), 0)
  const topCats = [...brows].filter(r => r.available > 0 || r.actual > 0).sort((a, b) => b.actual - a.actual).slice(0, 6)
  const planned: Record<string, string[]> = {}
  for (const p of fc.data?.planned_flows ?? []) (planned[p.date.slice(0, 7)] ??= []).push(`${p.label} ${money(-p.amount)}`)

  return (
    <>
      <PageHeader title={hello} sub={fmtDate(new Date().toISOString(), { weekday: 'long', month: 'long', day: 'numeric' })} />

      <form className="card fade-in mb-4 flex items-center gap-2 p-2 pl-4" onSubmit={e => {
        e.preventDefault(); const q = new FormData(e.currentTarget).get('q') as string
        if (q?.trim()) go('ask?q=' + encodeURIComponent(q.trim()))
      }}>
        <Sparkles size={17} className="shrink-0 text-accent" />
        <input name="q" className="h-10 flex-1 bg-transparent text-[14.5px] outline-none" placeholder="Ask anything: “How much is left for groceries?” or “Can I afford a $600 couch?”" />
        <button className="btn btn-primary">Ask</button>
      </form>

      <div className="grid gap-4 lg:grid-cols-[1.35fr_1fr]">
        {/* hero */}
        <section className="card fade-in relative overflow-hidden p-6">
          <div className="label flex items-center gap-1.5"><Sparkles size={13} /> Safe to spend · next 30 days</div>
          {sts ? <>
            <div className={cx('num mt-2 text-[52px] leading-none font-semibold tracking-[-0.035em]', sts.safe_to_spend < 0 && 'text-crit')}>
              {money(sts.safe_to_spend)}
            </div>
            <div className="mt-3 text-[14px] text-ink-2">
              {sts.headroom_vs_typical >= 0
                ? <><span className="font-semibold text-good">{money(sts.headroom_vs_typical)} more</span> than you usually spend in 30 days ({money(sts.typical_everyday_spend)}).</>
                : <><span className="font-semibold text-crit">{money(-sts.headroom_vs_typical)} less</span> than you usually spend in 30 days ({money(sts.typical_everyday_spend)}).</>}
              {sts.next_paycheck && <> Next paycheck {relDay(sts.next_paycheck).toLowerCase()}.</>}
            </div>
            <div className="mt-5 grid grid-cols-2 gap-x-6 gap-y-2 border-t border-line pt-4 text-[13px] sm:grid-cols-3">
              <Calc k="Checking now" v={sts.checking_balance} />
              <Calc k="Paychecks coming" v={sts.paychecks_expected} plus />
              <Calc k="Bills due" v={-sts.bills_due} />
              <Calc k="Planned expenses" v={-sts.planned_due} />
              <Calc k="Set-asides" v={-sts.sinking_fund_set_aside} />
              <Calc k="Cushion" v={-sts.buffer} />
            </div>
          </> : <Skeleton className="mt-3 h-24" />}
        </section>

        {/* attention */}
        <Card title="Needs attention">
          {!s ? <Skeleton className="h-28" /> : notes.length === 0
            ? <div className="py-6 text-center text-[14px] text-ink-3">Nothing needs you right now.</div>
            : <ul className="-mx-2 space-y-0.5">
              {notes.slice(0, 6).map((n, i) => (
                <li key={i}>
                  <button onClick={() => n.to && go(n.to)} className="flex w-full items-start gap-3 rounded-lg px-2 py-2 text-left text-[13.5px] hover:bg-surface-2">
                    <span className={cx('mt-0.5', n.tone === 'crit' ? 'text-crit' : n.tone === 'warn' ? 'text-warn' : 'text-accent')}>
                      {n.tone === 'accent' ? <Inbox size={16} /> : n.tone === 'crit' ? <CircleAlert size={16} /> : <AlertTriangle size={16} />}
                    </span>
                    <span className="flex-1 text-ink-2">{n.text}</span>
                    {n.to && <ArrowRight size={14} className="mt-0.5 text-ink-3" />}
                  </button>
                </li>))}
            </ul>}
        </Card>
      </div>

      {/* stat row */}
      <div className="mt-4 grid grid-cols-2 gap-4 lg:grid-cols-4">
        <Stat k="Net worth" v={nw?.net_worth} />
        <Stat k="Cash" v={nw?.liquid_cash} sub={s?.emergency?.months_covered ? `${s.emergency.months_covered} months of essentials` : undefined}
          tone={s?.emergency?.months_covered < 3 ? 'warn' : undefined} />
        <Stat k="Invested" v={nw?.invested} />
        <Stat k="Home equity" v={nw?.real_estate_equity} sub="mortgages not entered yet" tone="neutral" />
      </div>

      <div className="mt-4 grid gap-4 lg:grid-cols-[1.35fr_1fr]">
        <Card title={budget.data ? `Spending in ${monthLabel(budget.data.month, true).split(' ')[0]}` : 'Spending'}
          action={<button className="text-[13px] font-medium text-accent" onClick={() => go('budget')}>Budget →</button>}>
          {!budget.data ? <Skeleton className="h-48" /> : <>
            <div className="flex items-baseline justify-between">
              <div><span className="num text-[24px] font-semibold tracking-[-0.02em]">{money(spent)}</span>
                <span className="text-[13px] text-ink-3"> of {money(avail)}</span></div>
              <span className="text-[12px] text-ink-3">{Math.round(budget.data.elapsed * 100)}% of month gone</span>
            </div>
            <div className="mt-3"><Meter value={spent} max={avail} pace={budget.data.elapsed} height={10} /></div>
            <ul className="mt-5 space-y-3.5">
              {topCats.map(r => (
                <li key={r.category} className="flex items-center gap-3">
                  <Avatar group={groupOf(r.category)} size={30} />
                  <div className="min-w-0 flex-1">
                    <div className="mb-1.5 flex justify-between gap-2 text-[13px]">
                      <span className="truncate font-medium">{r.category}</span>
                      <span className="num shrink-0 text-ink-2">{money(r.actual)}{r.available > 0 && <span className="text-ink-3"> / {money(r.available)}</span>}</span>
                    </div>
                    {r.available > 0 ? <Meter value={r.actual} max={r.available} pace={budget.data.elapsed} height={6} />
                      : <div className="text-[11.5px] text-warn">No budget set</div>}
                  </div>
                </li>))}
            </ul>
          </>}
        </Card>

        <Card title="Coming up" action={<span className="flex items-center gap-1 text-[12px] text-ink-3"><CalendarClock size={13} /> 14 days</span>}>
          {!upcoming.data ? <Skeleton className="h-48" /> : upcoming.data.length === 0
            ? <div className="py-6 text-center text-[14px] text-ink-3">Nothing scheduled.</div>
            : <ul className="-mx-1">
              {upcoming.data.slice(0, allBills ? 99 : 7).map((b, i) => (
                <li key={i} className="flex items-center gap-3 rounded-lg px-1 py-2">
                  <Avatar group={b.kind === 'income' ? 'Income' : groupOf(b.category)} name={b.payee} size={32} />
                  <div className="min-w-0 flex-1">
                    <div className="truncate text-[13.5px] font-medium">{b.payee}</div>
                    <div className="text-[12px] text-ink-3">{relDay(b.date)}{b.kind === 'planned' && ' · planned'}</div>
                  </div>
                  <div className="text-right">
                    <div className={cx('num text-[13.5px] font-medium', b.amount > 0 && 'text-good')}>{b.amount > 0 && '+'}{money(b.amount, true)}</div>
                    <div className="num text-[11px] text-ink-3">{money(b.balance_after)} after</div>
                  </div>
                </li>))}
              {upcoming.data.length > 7 && (
                <li><button className="mt-1 w-full rounded-lg py-1.5 text-[12.5px] font-medium text-accent hover:bg-surface-2" onClick={() => setAllBills(a => !a)}>
                  {allBills ? 'Show less' : `Show ${upcoming.data.length - 7} more`}</button></li>)}
            </ul>}
        </Card>
      </div>

      <div className="mt-4 grid gap-4 lg:grid-cols-[1.35fr_1fr]">
        <Card title="Cash outlook" action={<button className="text-[13px] font-medium text-accent" onClick={() => go('plan')}>Plan →</button>}>
          {!fc.data ? <Skeleton className="h-56" /> : <>
            <div className="mb-2 text-[13px] text-ink-3">Checking + savings over the next year. The band is the likely range; dots are planned expenses.</div>
            <ForecastChart rows={fc.data.monthly.slice(0, 13)} buffer={1000} height={230} plannedLabels={planned} mini />
          </>}
        </Card>
        <Card title="Worth a look">
          {!anom.data ? <Skeleton className="h-40" /> : anom.data.length === 0
            ? <div className="py-6 text-center text-[14px] text-ink-3">No unusual charges.</div>
            : <ul className="-mx-1">
              {anom.data.slice(0, 6).map(a => (
                <li key={a.id} className="flex items-center gap-3 px-1 py-2">
                  <Avatar group={groupOf(a.category)} name={a.payee || a.raw_description} size={32} />
                  <div className="min-w-0 flex-1">
                    <div className="truncate text-[13.5px] font-medium">{a.payee || a.raw_description}</div>
                    <div className="text-[12px] text-ink-3">{fmtDate(a.date)} · {a.reason}</div>
                  </div>
                  <span className="num text-[13.5px] font-medium">{money(-a.amount, true)}</span>
                </li>))}
            </ul>}
        </Card>
      </div>
    </>
  )
}

function Calc({ k, v, plus }: { k: string; v: number; plus?: boolean }) {
  return (
    <div className="flex items-baseline justify-between gap-2">
      <span className="text-ink-3">{k}</span>
      <span className={cx('num font-medium', v < 0 ? 'text-ink-2' : 'text-ink')}>{plus && v > 0 ? '+' : ''}{money(v || 0)}</span>
    </div>
  )
}

function Stat({ k, v, sub, tone }: { k: string; v?: number; sub?: string; tone?: 'warn' | 'neutral' }) {
  return (
    <div className="card fade-in p-4">
      <div className="label">{k}</div>
      {v === undefined ? <Skeleton className="mt-2 h-7 w-24" /> :
        <div className="num mt-1.5 text-[22px] font-semibold tracking-[-0.02em]">{money(v)}</div>}
      {sub && <div className="mt-1">{tone === 'warn' ? <Pill tone="warn">{sub}</Pill> : <span className="text-[12px] text-ink-3">{sub}</span>}</div>}
    </div>
  )
}
