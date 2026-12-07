"""Monthly review as Markdown (written to ./reports). Numbers only; Claude adds the narrative on request."""
from __future__ import annotations

from datetime import date

import pandas as pd

from finance import db
from finance.analytics import core as A


def _money(x) -> str:
    if x is None or pd.isna(x):
        return "-"
    return f"-${abs(x):,.0f}" if x < 0 else f"${x:,.0f}"


def monthly(conn, month: str | None = None) -> str:
    today = date.today()
    month = month or (pd.Period(today, "M") - 1).strftime("%Y-%m")
    nw = A.net_worth_summary(conn)
    hist = A.net_worth_history(conn)
    cf = A.monthly_cashflow(conn, 13)
    bva = A.budget_vs_actual(conn, month)
    ef = A.emergency_fund_months(conn)
    rec = A.detect_recurring(conn)
    anom = A.anomalies(conn, days=40)
    row = cf[cf.month == month]
    lines = [f"# Monthly review - {month}", f"_Generated {today}_", "",
             "## Position",
             f"- Net worth: **{_money(nw['net_worth'])}** (assets {_money(nw['assets'])}, liabilities {_money(nw['liabilities'])})",
             f"- Liquid cash: {_money(nw['liquid_cash'])} = {ef['months_covered']} months of essentials",
             f"- Invested: {_money(nw['invested'])} (retirement {_money(nw['retirement'])})"]
    if len(hist) >= 2:
        lines.append(f"- Net worth change vs last month: {_money(hist.net_worth.iloc[-1] - hist.net_worth.iloc[-2])}")
    if nw.get("stale_accounts"):
        lines.append(f"- Stale balances (>7 days): {', '.join(nw['stale_accounts'])}")
    lines += ["", "## Cash flow"]
    if not row.empty:
        r = row.iloc[0]
        lines.append(f"- Income {_money(r.income)} | Spending {_money(r.expenses)} | Net {_money(r.net)} | Savings rate {r.savings_rate:.0%}"
                     if pd.notna(r.savings_rate) else f"- Income {_money(r.income)} | Spending {_money(r.expenses)}")
    if len(cf) > 1:
        lines.append(f"- 12-mo average: income {_money(cf.income.mean())}, spending {_money(cf.expenses.mean())}")
    lines += ["", "## Budget vs actual", "| Category | Budget | Actual | Remaining |", "|---|---:|---:|---:|"]
    for _, r in bva.head(20).iterrows():
        lines.append(f"| {r.category} | {_money(r.available)} | {_money(r.actual)} | {_money(r.remaining)} |")
    if not rec.empty:
        active = rec[rec.active & (rec.kind == "expense")]
        lines += ["", f"## Recurring charges ({len(active)} active, {_money(-active.monthly_equiv.sum())}/mo)"]
        for _, r in active.sort_values("monthly_equiv").iterrows():
            lines.append(f"- {r.payee}: {_money(-r.typical_amount)} {r.frequency} (next ~{r.next_expected})")
    if not anom.empty:
        lines += ["", "## Worth a look"]
        for _, r in anom.iterrows():
            lines.append(f"- {r.date} {r.payee or r.raw_description}: {_money(r.amount)} - {r.reason}")
    md = "\n".join(lines) + "\n"
    out = db.ROOT / "reports" / f"review_{month}.md"
    out.parent.mkdir(exist_ok=True)
    out.write_text(md, encoding="utf-8")
    return md
