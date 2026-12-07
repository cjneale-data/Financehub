import { ArrowRight, CircleAlert, CircleCheck, Info, TriangleAlert } from 'lucide-react'
import type { ReactNode } from 'react'
import { PageHeader, useShared } from '../App'
import { Card, Meter, Skeleton, cx } from '../components/ui'
import { money } from '../lib/api'
import { useApi } from '../lib/hooks'

type Item = {
  kind: string; title: string; detail: string; fix?: string | null; impact_monthly: number
  severity: 'crit' | 'warn' | 'info' | 'good'; category?: string; link?: string
  spent?: number; budget?: number; typical?: number; monthly?: number
}

const SECTIONS: { title: string; sub: string; kinds: string[] }[] = [
  { title: 'Spending the plan depends on', sub: 'Where a typical month is above the new budget.', kinds: ['habit_gap'] },
  { title: 'Recurring bills', sub: 'Bills over budget, price changes, and bills that stopped.',
    kinds: ['bill_over_budget', 'bill_no_budget', 'price_increase', 'bill_missing', 'seasonal_no_rollover', 'price_decrease'] },
  { title: 'Budget housekeeping', sub: 'Small fixes that keep the numbers honest.',
    kinds: ['negative_rollover', 'planned_unfunded', 'stale_budget', 'uncategorized'] },
  { title: 'Subscriptions', sub: 'Recurring charges worth a yearly look.', kinds: ['subscription_replaced', 'subscription'] },
]

const TONE = {
  crit: { icon: CircleAlert, cls: 'text-crit', dot: 'bg-crit' },
  warn: { icon: TriangleAlert, cls: 'text-warn', dot: 'bg-warn' },
  info: { icon: Info, cls: 'text-ink-3', dot: 'bg-ink-3' },
  good: { icon: CircleCheck, cls: 'text-good', dot: 'bg-good' },
}

export default function Issues() {
  const { data } = useApi<any>('problems')
  const budget = useApi<any>('budget')
  const elapsed: number | undefined = budget.data?.elapsed

  if (!data) return (<>
    <PageHeader title="Issues" sub="What's putting your budget plan at risk, biggest first." />
    <Skeleton className="h-36 rounded-2xl" /><Skeleton className="mt-4 h-64 rounded-2xl" />
  </>)

  const items: Item[] = data.items
  const counts = { crit: 0, warn: 0 } as Record<string, number>
  for (const i of items) counts[i.severity] = (counts[i.severity] ?? 0) + 1

  return (
    <>
      <PageHeader title="Issues" sub="What's putting your budget plan at risk, biggest first." />

      <section className="card fade-in mb-4 p-5">
        <div className="grid grid-cols-2 gap-4">
          <div className="min-w-0">
            <div className="label">Plan surplus, base pay</div>
            <div className={cx('num mt-1 text-[26px] font-semibold tracking-[-0.03em]', data.surplus_base_pay < 0 ? 'text-crit' : 'text-good')}>
              {data.surplus_base_pay >= 0 ? '+' : ''}{money(data.surplus_base_pay)}<span className="text-[13px] font-normal text-ink-3">/mo</span></div>
          </div>
          <div className="min-w-0 text-right">
            <div className="label">At stake</div>
            <div className="num mt-1 text-[26px] font-semibold tracking-[-0.03em] text-crit">{money(data.monthly_at_stake)}<span className="text-[13px] font-normal text-ink-3">/mo</span></div>
          </div>
        </div>
        <div className="mt-3 text-[13px] leading-relaxed text-ink-2">
          {data.surplus_if_unresolved < 0
            ? <>If nothing below changes, base pay comes up <span className="num font-semibold text-crit">{money(-data.surplus_if_unresolved)}/mo</span> short, and only bonuses would keep you positive.</>
            : <>Even if nothing below changes you stay positive on base pay, with <span className="num font-semibold">{money(data.surplus_if_unresolved)}/mo</span> to spare.</>}
          {' '}{counts.crit > 0 && <span className="font-medium text-crit">{counts.crit} urgent</span>}
          {counts.crit > 0 && counts.warn > 0 && ' · '}
          {counts.warn > 0 && <span className="font-medium text-warn">{counts.warn} to watch</span>}
        </div>
      </section>

      <div className="grid gap-4 lg:grid-cols-2">
        {SECTIONS.map(sec => {
          const rows = items.filter(i => sec.kinds.includes(i.kind))
          if (!rows.length) return null
          return (
            <Card key={sec.title} title={sec.title} className={sec.kinds.includes('habit_gap') ? 'lg:col-span-2' : undefined}
              action={<span className="text-[12px] text-ink-3">{rows.length}</span>}>
              <div className="-mt-2 mb-2 text-[12.5px] text-ink-3">{sec.sub}</div>
              {sec.kinds.includes('subscription')
                ? <SubList rows={rows} />
                : <ul className={cx('divide-y divide-line', sec.kinds.includes('habit_gap') && 'lg:grid lg:grid-cols-3 lg:gap-6 lg:divide-y-0')}>
                    {rows.map((it, k) => <IssueRow key={k} it={it} elapsed={elapsed} />)}
                  </ul>}
            </Card>)
        })}
      </div>
    </>
  )
}

function Impact({ it }: { it: Item }) {
  const v = it.impact_monthly
  if (!v) return null
  const good = v < 0
  return (
    <span className={cx('num shrink-0 rounded-full px-2 py-0.5 text-[12px] font-semibold', good ? 'bg-good-soft text-good' : it.severity === 'crit' ? 'bg-crit-soft text-crit' : 'bg-warn-soft text-warn')}>
      {good ? `saves ${money(-v)}` : `${money(v)}`}/mo
    </span>)
}

function IssueRow({ it, elapsed }: { it: Item; elapsed?: number }) {
  const { go } = useShared()
  const T = TONE[it.severity]
  const body: ReactNode = (
    <>
      <div className="flex items-start gap-2.5">
        <T.icon size={17} className={cx('mt-0.5 shrink-0', T.cls)} />
        <div className="min-w-0 flex-1">
          <div className="flex items-start justify-between gap-2">
            <div className="text-[14px] font-semibold leading-snug">{it.title}</div>
            <Impact it={it} />
          </div>
          {it.kind === 'habit_gap' && it.budget !== undefined && (
            <div className="mt-2.5">
              <Meter value={it.spent ?? 0} max={it.budget} pace={elapsed && elapsed < 1 ? elapsed : undefined} height={6} />
              <div className="num mt-1 flex justify-between text-[11.5px] text-ink-3">
                <span>{money(it.spent ?? 0)} of {money(it.budget)} this month</span><span>typical {money(it.typical ?? 0)}</span>
              </div>
            </div>)}
          <div className="mt-1.5 text-[13px] leading-relaxed text-ink-2">{it.detail}</div>
          {it.fix && <div className="mt-1.5 text-[12.5px] leading-relaxed text-ink-3"><span className="font-medium text-ink-2">Fix: </span>{it.fix}</div>}
        </div>
      </div>
    </>)
  return (
    <li className="py-3.5 first:pt-1 last:pb-1 lg:py-0">
      {it.link
        ? <button className="group block w-full text-left" onClick={() => go(it.link!)}>{body}
            <div className="mt-1.5 ml-[27px] flex items-center gap-1 text-[12px] font-medium text-accent opacity-80 group-hover:opacity-100">
              Open {it.link === 'transactions' ? 'activity' : it.link} <ArrowRight size={12} /></div></button>
        : body}
    </li>)
}

function SubList({ rows }: { rows: Item[] }) {
  const total = rows.reduce((s, r) => s + (r.monthly ?? 0), 0)
  return (
    <>
      <ul className="divide-y divide-line">
        {rows.map((it, k) => (
          <li key={k} className="flex items-start gap-3 py-2.5">
            <span className={cx('mt-[7px] h-2 w-2 shrink-0 rounded-full', it.kind === 'subscription_replaced' ? 'bg-warn' : 'bg-line-strong')} />
            <div className="min-w-0 flex-1">
              <div className="truncate text-[13.5px] font-medium">{it.title.split(':')[0]}</div>
              {it.kind === 'subscription_replaced' && <div className="mt-0.5 text-[12.5px] text-warn">{it.detail}</div>}
            </div>
            <div className="num shrink-0 text-right">
              <div className="text-[13.5px] font-medium">{money(it.monthly ?? 0, true)}/mo</div>
              <div className="text-[11.5px] text-ink-3">{money((it.monthly ?? 0) * 12)}/yr</div>
            </div>
          </li>))}
      </ul>
      <div className="num mt-2 flex justify-between border-t border-line pt-2.5 text-[12.5px] text-ink-3">
        <span>Total</span><span className="font-medium text-ink-2">{money(total, true)}/mo · {money(total * 12)}/yr</span>
      </div>
    </>)
}
