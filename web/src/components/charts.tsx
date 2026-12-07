import {
  Area, CartesianGrid, ComposedChart, Line, ReferenceDot, ReferenceLine, ResponsiveContainer, Tooltip, XAxis, YAxis,
} from 'recharts'
import { compact, money, monthLabel } from '../lib/api'

type Row = { month: string; p10: number; p50: number; p90: number; planned?: number; what_if?: number }

/** Cash projection: shaded 10th-90th band, median line, orange dots on months with planned outflows, dotted buffer line. */
export function ForecastChart({ rows, buffer, height = 280, plannedLabels = {}, compareP10, compareLabel = 'Bad case, before', mini }:
  { rows: Row[]; buffer: number; height?: number; plannedLabels?: Record<string, string[]>; compareP10?: number[]; compareLabel?: string; mini?: boolean }) {
  const data = rows.map((r, i) => ({ ...r, band: [r.p10, r.p90], before: compareP10?.[i] }))
  return (
    <ResponsiveContainer width="100%" height={height}>
      <ComposedChart data={data} margin={{ top: 8, right: 8, bottom: 0, left: mini ? 0 : 4 }}>
        <CartesianGrid vertical={false} stroke="var(--line)" />
        <XAxis dataKey="month" tickFormatter={m => monthLabel(m)} tick={{ fill: 'var(--ink-3)', fontSize: 11 }} axisLine={false}
          tickLine={false} interval={mini ? 2 : 'preserveStartEnd'} minTickGap={24} />
        <YAxis tickFormatter={compact} tick={{ fill: 'var(--ink-3)', fontSize: 11 }} axisLine={false} tickLine={false} width={mini ? 44 : 52} />
        <Tooltip cursor={{ stroke: 'var(--line-strong)', strokeWidth: 1 }} content={<ForecastTip labels={plannedLabels} compareLabel={compareLabel} />} />
        <ReferenceLine y={buffer} stroke="var(--crit)" strokeDasharray="3 4" strokeWidth={1}
          />
        <ReferenceLine y={0} stroke="var(--line-strong)" />
        <Area dataKey="band" stroke="none" fill="var(--band)" isAnimationActive={false} />
        {compareP10 && <Line dataKey="before" stroke="var(--ink-3)" strokeDasharray="4 4" strokeWidth={1.5} dot={false} isAnimationActive={false} />}
        <Line dataKey="p50" stroke="var(--accent)" strokeWidth={2} dot={false} activeDot={{ r: 4, stroke: 'var(--surface)', strokeWidth: 2 }} />
        {Object.keys(plannedLabels).map(m => {
          const r = rows.find(x => x.month === m)
          return r ? <ReferenceDot key={m} x={m} y={r.p50} r={6} fill="var(--orange)" stroke="var(--surface)" strokeWidth={2} /> : null
        })}
      </ComposedChart>
    </ResponsiveContainer>
  )
}

function ForecastTip({ active, payload, labels, compareLabel }: any) {
  if (!active || !payload?.length) return null
  const r = payload[0].payload
  return (
    <div className="rounded-xl border border-line bg-surface px-3 py-2.5 text-[12px] shadow-lg">
      <div className="mb-1 font-semibold">{monthLabel(r.month, true)}</div>
      <Line2 k="Expected cash" v={money(r.p50)} dot="var(--accent)" />
      <Line2 k="Bad case (10%)" v={money(r.p10)} />
      <Line2 k="Good case (90%)" v={money(r.p90)} />
      {r.before !== undefined && <Line2 k={compareLabel} v={money(r.before)} />}
      {labels[r.month]?.map((l: string) => <div key={l} className="mt-1 flex items-center gap-1.5 text-ink-2">
        <span className="h-2 w-2 rounded-full" style={{ background: 'var(--orange)' }} />{l}</div>)}
    </div>
  )
}

function Line2({ k, v, dot }: { k: string; v: string; dot?: string }) {
  return (
    <div className="flex items-center justify-between gap-6 text-ink-2">
      <span className="flex items-center gap-1.5">{dot && <span className="h-2 w-2 rounded-full" style={{ background: dot }} />}{k}</span>
      <span className="num font-medium text-ink">{v}</span>
    </div>
  )
}
