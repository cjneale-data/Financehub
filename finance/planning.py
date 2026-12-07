"""Forward-looking money management: bills calendar, safe-to-spend, sinking funds, structured forecast.

Model of a month (all from your own history, recomputed on every call):
    income          detected recurring income (paychecks) at their real cadence
  - fixed bills     detected recurring expenses on their expected dates (utilities use latest 3 bills)
  - everyday spend  median of non-recurring spending, last 6 complete months
  - irregular       average spend ABOVE that median over 12 months (car repairs, gifts...) - a real cost
                    that shows up lumpily, so it is reserved monthly
  - planned         your planned large expenses on their dates (config: Plan page / planned_expenses table)
Uncertainty: Monte Carlo on everyday + irregular spending using its historical volatility.
"""
from __future__ import annotations

from datetime import date, timedelta

import numpy as np
import pandas as pd

from finance import db
from finance.analytics import core as A

MIN_CASH_BUFFER = 1000.0  # never plan to drop below this in checking/savings


# ------------------------------------------------------------------ inputs

def _seasonal_amounts(conn, tx_ids) -> dict[int, float]:
    """{calendar month: median charge that month} for one recurring bill, from its own history."""
    ids = [int(i) for i in tx_ids]
    if len(ids) < 6:
        return {}
    q = f"SELECT date, amount_cents FROM transactions WHERE id IN ({','.join('?' * len(ids))})"
    df = A._df(conn, q, ids)
    if df.empty:
        return {}
    df["m"] = pd.to_datetime(df["date"]).dt.month
    return (df.groupby("m").amount_cents.median() / 100).round(2).to_dict()


def recurring_schedule(conn, start: date, end: date) -> pd.DataFrame:
    """Every expected recurring income/bill between start and end (inclusive)."""
    rec = A.detect_recurring(conn)
    if rec.empty:
        return pd.DataFrame(columns=["date", "payee", "category", "kind", "amount"])
    rows = []
    for r in rec[rec.active].itertuples():
        step = timedelta(days=float(r.interval_days))
        d = date.fromisoformat(r.next_expected)
        while d < start:  # overdue / already-past expected dates roll forward
            d += step
        amt = r.recent_amount if r.category in A.VARIABLE_BILLS else r.typical_amount
        seasonal = _seasonal_amounts(conn, r.tx_ids) if r.category in A.VARIABLE_BILLS else {}
        semi = getattr(r, "frequency", None) == "semimonthly" and isinstance(getattr(r, "days_of_month", None), list)
        if semi:  # fixed days of the month, not a fixed step
            d = date.fromisoformat(r.next_expected)
            while d < start:
                d = A.next_semimonthly(d, r.days_of_month)
        while d <= end:
            # seasonal bills (utilities): what the same calendar month cost last year, else the latest level
            a = seasonal.get(d.month, amt)
            rows.append({"date": d, "payee": r.payee, "category": r.category, "kind": r.kind, "amount": float(a)})
            d = A.next_semimonthly(d, r.days_of_month) if semi else d + step
    return pd.DataFrame(rows).sort_values("date") if rows else pd.DataFrame(columns=["date", "payee", "category", "kind", "amount"])


def spending_profile(conn, basis: str = "12m") -> dict:
    """basis: '12m' = conservative, reproduces the last 12 months incl. lumpy months;
    'recent' = average of the last 4 complete months, no irregular reserve;
    'budget' = (in forecast) spend exactly config/budget.yaml; this profile still supplies income and volatility."""
    """Split historical spending into recurring bills vs everyday vs irregular."""
    rec = A.detect_recurring(conn)
    first = date.today().replace(day=1)
    start12 = (first - pd.DateOffset(months=12)).date().isoformat()
    end = (first - timedelta(days=1)).isoformat()
    tx = A._df(conn, """SELECT id, month, amount_cents FROM v_cashflow
                        WHERE kind='expense' AND date BETWEEN ? AND ?""", (start12, end))
    if tx.empty:
        return {"everyday_monthly": 0.0, "irregular_monthly": 0.0, "extra_pay_monthly": 0.0, "windfalls_12m": 0.0,
                "windfalls_12m_items": [], "volatility": 0.0, "months": 0}
    bill_ids = set()
    if not rec.empty:
        for ids in rec.loc[rec.kind == "expense", "tx_ids"]:
            bill_ids |= set(ids)
    tx["is_bill"] = tx["id"].isin(bill_ids)
    monthly = (-tx[~tx.is_bill].groupby("month").amount_cents.sum() / 100)
    months = pd.period_range(start12, end, freq="M").strftime("%Y-%m")
    monthly = monthly.reindex(months, fill_value=0.0)
    # everyday = typical recent month; irregular = whatever extra the last 12 months actually averaged,
    # so the long-run forecast reproduces your real 12-month spending instead of an optimistic median
    if basis == "recent":
        everyday, irregular = float(monthly.tail(4).mean()), 0.0
    else:
        everyday = float(monthly.tail(6).median())
        irregular = max(float(monthly.mean()) - everyday, 0.0)

    inc = A._df(conn, """SELECT id, month, category, payee, amount_cents FROM v_cashflow
                         WHERE kind='income' AND date BETWEEN ? AND ?""", (start12, end))
    rec_inc_ids = set()
    if not rec.empty:
        for ids in rec.loc[rec.kind == "income", "tx_ids"]:
            rec_inc_ids |= set(ids)
    # bonuses/extra checks = 12-month average of all paycheck income above the regular payroll rate
    # (older paychecks were named differently, so they can't be matched one-by-one)
    regular_pay = 0.0
    if not rec.empty:
        rp = rec[(rec.kind == "income") & rec.active & (rec.category == "Paychecks")]
        regular_pay = float(rp.monthly_equiv.sum())
    pay_avg = inc[inc.category == "Paychecks"].amount_cents.sum() / 100 / 12
    extra_pay = max(pay_avg - regular_pay, 0.0) * 12
    windfalls = inc[(inc.category != "Paychecks") & ~inc.id.isin(rec_inc_ids)]
    return {
        "everyday_monthly": round(everyday, 2),
        "irregular_monthly": round(irregular, 2),
        "extra_pay_monthly": round(extra_pay / 12, 2),
        "windfalls_12m": round(windfalls.amount_cents.sum() / 100, 2),
        "windfalls_12m_items": windfalls.sort_values("amount_cents", ascending=False).head(8)
                               .assign(amount=lambda d: d.amount_cents / 100)[["month", "payee", "category", "amount"]]
                               .to_dict("records"),
        "volatility": round(float(monthly.std(ddof=0)), 2),
        "non_bill_by_month": monthly.round(2).to_dict(),
        "months": int((monthly > 0).sum()),
    }


def liquid_cash(conn) -> float:
    return float(A.net_worth_summary(conn).get("liquid_cash", 0.0))


def spendable_cash(conn) -> float:
    """Checking only: savings accounts (emergency fund, down payment) are not 'safe to spend'."""
    snap = A.accounts_snapshot(conn)
    if snap.empty:
        return 0.0
    chk = snap[(snap.type == "depository") & (snap.hidden == 0) & ~snap.name.str.contains("sav", case=False)]
    return float(chk.balance.sum())


# ------------------------------------------------------------------ planned expenses / sinking funds

def planned(conn, include_done: bool = False) -> pd.DataFrame:
    q = "SELECT * FROM planned_expenses" + ("" if include_done else " WHERE status='planned'") + " ORDER BY target_date"
    df = pd.read_sql_query(q, conn)
    if df.empty:
        return df
    df["amount"] = df.amount_cents / 100
    df["saved"] = df.saved_cents / 100
    return df


def add_planned(conn, name: str, amount: float, target_date: str, category: str | None = None, saved: float = 0,
                repeat_months: int | None = None, priority: int = 2, notes: str | None = None,
                financed: bool = False, loan_rate: float | None = None, loan_years: float | None = None,
                down: float | None = None) -> int:
    date.fromisoformat(target_date)
    cur = conn.execute(
        """INSERT INTO planned_expenses (name, amount_cents, target_date, category, saved_cents, repeat_months, priority,
               notes, financed, loan_rate, loan_years, down_cents) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)""",
        (name, db.to_cents(amount), target_date, category, db.to_cents(saved), repeat_months, priority, notes,
         int(financed), loan_rate, loan_years, db.to_cents(down) if down is not None else None))
    return cur.lastrowid


def _planned_flows(conn, start: date, end: date) -> pd.DataFrame:
    """Cash outflows from planned expenses (incl. repeats and loan payments) within the window."""
    from finance.scenarios.core import amortized_payment
    rows = []
    for p in planned(conn).itertuples():
        tag = {"category": p.category, "repeat_months": p.repeat_months}
        d = date.fromisoformat(p.target_date)
        occurrences = []
        while d <= end:
            occurrences.append(d)
            if not p.repeat_months:
                break
            d = (pd.Timestamp(d) + pd.DateOffset(months=int(p.repeat_months))).date()
        for d in occurrences:
            if p.financed and p.loan_years:
                down = (p.down_cents or 0) / 100
                if d >= start:
                    rows.append({"date": d, "label": f"{p.name} (down payment)", "amount": -down, "id": p.id, **tag})
                pay = amortized_payment(p.amount - down, p.loan_rate or 0, p.loan_years)
                for m in range(1, int(p.loan_years * 12) + 1):
                    pd_ = (pd.Timestamp(d) + pd.DateOffset(months=m)).date()
                    if pd_ > end:
                        break
                    if pd_ >= start:
                        rows.append({"date": pd_, "label": f"{p.name} (loan payment)", "amount": -pay, "id": p.id, **tag})
            elif d >= start:
                rows.append({"date": d, "label": p.name, "amount": -p.amount, "id": p.id, **tag})
    return pd.DataFrame(rows, columns=["date", "label", "amount", "id", "category", "repeat_months"])


def sinking_funds(conn, basis: str = "12m") -> dict:
    """For each planned expense: what to set aside monthly, and whether the plan as a whole is fundable."""
    df = planned(conn)
    fc = forecast(conn, months=36, n_sims=1500, basis=basis)
    surplus = fc["summary"]["monthly_surplus_before_plans"]
    today = date.today()
    items = []
    for p in (df.itertuples() if not df.empty else []):
        td = date.fromisoformat(p.target_date)
        months_left = max((td.year - today.year) * 12 + td.month - today.month, 0)
        cash_needed = ((p.down_cents or 0) / 100) if p.financed else p.amount
        remaining = max(cash_needed - p.saved, 0)
        per_month = remaining / months_left if months_left else remaining
        m = fc["monthly"]
        row = m[m.month == td.strftime("%Y-%m")]
        p10_after = float(row.p10.iloc[0]) if not row.empty else None
        items.append({
            "id": p.id, "name": p.name, "target_date": p.target_date, "priority": p.priority,
            "amount": p.amount, "cash_needed": round(cash_needed, 2), "saved": p.saved,
            "remaining": round(remaining, 2), "months_left": months_left,
            "monthly_set_aside": round(per_month, 2), "repeat_months": p.repeat_months,
            "cash_p10_that_month": p10_after,
            "status": ("overdue" if td < today else
                       "at risk" if p10_after is not None and p10_after < MIN_CASH_BUFFER else
                       "on track" if p50_ok(m, td) else "tight"),
        })
    total = round(sum(i["monthly_set_aside"] for i in items if i["months_left"] > 0), 2)
    flags = []
    if surplus <= 0:
        flags.append(f"RED: before any planned expenses you run a ${-surplus:,.0f}/mo deficit, so planned items can only "
                     "come out of existing cash.")
    elif total > surplus:
        flags.append(f"AMBER: set-asides need ${total:,.0f}/mo but the typical surplus is ${surplus:,.0f}/mo. "
                     "Push out or shrink lower-priority items.")
    else:
        flags.append(f"GREEN: set-asides of ${total:,.0f}/mo fit inside the typical ${surplus:,.0f}/mo surplus." if total > 0 else
                     f"GREEN: you run a typical ${surplus:,.0f}/mo surplus, and planned expenses due soon are covered by cash on hand.")
    return {"items": items, "total_monthly_set_aside": total, "monthly_surplus_before_plans": surplus,
            "flags": flags}


def p50_ok(m: pd.DataFrame, td: date) -> bool:
    row = m[m.month == td.strftime("%Y-%m")]
    return bool(row.empty or row.p50.iloc[0] >= MIN_CASH_BUFFER)


# ------------------------------------------------------------------ forecast

def _budget_spending(conn, sched: pd.DataFrame, plans: pd.DataFrame, idx) -> tuple[float, dict]:
    """Monthly non-bill spending if you spend exactly your budget (config/budget.yaml).
    Per category: budget minus the bills already scheduled on their dates in that category (no double count).
    Categories that have a dated planned expense (e.g. an annual renewal) are paid on that date instead of as a
    monthly set-aside, so cash timing is real. Bills in categories without a budget still go out as scheduled."""
    budget = {k: float(v["amount"] if isinstance(v, dict) else v)
              for k, v in (A.load_budget().get("expenses") or {}).items()}
    n = max(len(idx) - 1, 1)
    full = [m for m in idx.strftime("%Y-%m")][1:13] or list(idx.strftime("%Y-%m"))
    bills_by_cat = {}
    if not sched.empty:
        b = sched[sched.kind == "expense"].copy()
        b["m"] = pd.to_datetime(b["date"]).dt.strftime("%Y-%m")
        b = b[b.m.isin(full)]
        bills_by_cat = (-b.groupby("category").amount.sum() / len(full)).to_dict()
    planned_cats = set()
    if plans is not None and not plans.empty and "category" in plans.columns:
        # only repeating items (yearly renewals etc.) replace a category's monthly set-aside; a one-off
        # purchase in a category doesn't stop its normal monthly spending
        rep = plans[pd.to_numeric(plans.repeat_months, errors="coerce").fillna(0).between(1, 12)]
        planned_cats = {c for c in rep.category.dropna()}
    lines, total = {}, 0.0
    for cat, amt in budget.items():
        if cat in planned_cats:
            lines[cat] = {"budget": amt, "bills": round(bills_by_cat.get(cat, 0.0), 2), "spend": 0.0, "note": "paid on planned date"}
            continue
        spend = max(amt - bills_by_cat.get(cat, 0.0), 0.0)
        lines[cat] = {"budget": amt, "bills": round(bills_by_cat.get(cat, 0.0), 2), "spend": round(spend, 2)}
        total += spend
    unbudgeted_bills = {c: round(v, 2) for c, v in bills_by_cat.items() if c not in budget}
    # money moved to your own investments each month (budget.yaml plan.investing) leaves checking too
    investing = float(((A.load_budget().get("plan") or {}).get("investing")) or 0.0)
    total += investing
    return total, {"budget_total": round(sum(budget.values()), 2), "investing": investing, "non_bill_spending": round(total, 2),
                   "lines": lines, "bills_without_budget": unbudgeted_bills,
                   "planned_categories": sorted(planned_cats)}


def forecast(conn, months: int = 24, extra_events: list[dict] | None = None, n_sims: int = 2000,
             include_planned: bool = True, seed: int = 7, basis: str = "12m") -> dict:
    """Month-by-month liquid-cash projection built from the bill schedule, spending profile and plans.
    extra_events: [{"date": "YYYY-MM-DD", "amount": -5000, "label": "..."}] for what-ifs."""
    today = date.today()
    end = (pd.Timestamp(today) + pd.DateOffset(months=months)).date()
    sched = recurring_schedule(conn, today, end)
    prof = spending_profile(conn, basis)
    plans = _planned_flows(conn, today, end) if include_planned else pd.DataFrame(columns=["date", "label", "amount"])
    extra = pd.DataFrame(extra_events or [], columns=["date", "amount", "label"])
    if not extra.empty:
        extra["date"] = pd.to_datetime(extra["date"]).dt.date
    idx = pd.period_range(today, periods=months, freq="M")

    def by_month(df, col="amount"):
        if df.empty:
            return pd.Series(0.0, index=idx.strftime("%Y-%m"))
        return df.groupby(pd.to_datetime(df["date"]).dt.strftime("%Y-%m"))[col].sum().reindex(idx.strftime("%Y-%m"), fill_value=0.0)

    income = by_month(sched[sched.kind == "income"]) if not sched.empty else by_month(sched)
    bills = by_month(sched[sched.kind == "expense"]) if not sched.empty else by_month(sched)
    plan_m = by_month(plans)
    extra_m = by_month(extra)
    # if no recurring income detected, fall back to historical average income
    if float(income.sum()) == 0:
        income[:] = A.baseline(conn).get("avg_income", 0.0)
    everyday, irregular = prof["everyday_monthly"], prof["irregular_monthly"]
    budget_detail = None
    if basis == "budget":
        everyday, budget_detail = _budget_spending(conn, sched, plans, idx)
        irregular = 0.0
    # first month: only the remaining fraction of everyday spending is still ahead
    frac_left = 1 - (today.day - 1) / pd.Period(today, "M").days_in_month
    everyday_m = pd.Series(everyday, index=income.index); everyday_m.iloc[0] *= frac_left
    irregular_m = pd.Series(irregular, index=income.index); irregular_m.iloc[0] *= frac_left
    extra_pay_m = pd.Series(prof["extra_pay_monthly"], index=income.index); extra_pay_m.iloc[0] *= frac_left
    flow = income + extra_pay_m + bills - everyday_m - irregular_m + plan_m + extra_m

    start_cash = liquid_cash(conn)
    rng = np.random.default_rng(seed)
    vol = prof["volatility"]
    # month-to-month swing in non-bill spending, from your own history
    shocks = rng.normal(0, vol, size=(n_sims, months))
    paths = start_cash + np.cumsum(flow.values - shocks, axis=1)
    out = pd.DataFrame({
        "month": income.index, "income": income.values.round(2), "extra_pay": extra_pay_m.values.round(2),
        "bills": bills.values.round(2),
        "everyday": (-everyday_m).values.round(2), "irregular": (-irregular_m).values.round(2),
        "planned": plan_m.values.round(2), "what_if": extra_m.values.round(2),
        "net": flow.values.round(2),
        "p10": np.percentile(paths, 10, axis=0).round(2), "p50": np.percentile(paths, 50, axis=0).round(2),
        "p90": np.percentile(paths, 90, axis=0).round(2),
        "prob_below_buffer": (paths < MIN_CASH_BUFFER).mean(axis=0).round(3),
    })
    full = out.iloc[1:13] if len(out) > 1 else out  # surplus = next 12 full months, same on every page
    surplus = float((full.income + full.extra_pay + full.bills + full.everyday + full.irregular).mean())
    return {
        "monthly": out,
        "summary": {
            "basis": basis,
            "start_cash": round(start_cash, 2),
            "monthly_income": round(float(full.income.mean()), 2),
            "extra_pay_monthly": prof["extra_pay_monthly"],
            "windfalls_last_12m_not_forecast": prof["windfalls_12m"],
            "monthly_bills": round(float(-full.bills.mean()), 2),
            "everyday_monthly": round(everyday, 2), "irregular_monthly": irregular,
            "budget_detail": budget_detail,
            "monthly_surplus_before_plans": round(surplus, 2),
            "monthly_surplus_base_pay_only": round(surplus - float(full.extra_pay.mean()), 2),
            "lowest_p10": float(out.p10.min()), "lowest_p10_month": out.loc[out.p10.idxmin(), "month"],
            "end_p50": float(out.p50.iloc[-1]),
        },
        "planned_flows": plans,
    }


# ------------------------------------------------------------------ day-to-day

def upcoming_bills(conn, days: int = 30) -> pd.DataFrame:
    today = date.today()
    s = recurring_schedule(conn, today, today + timedelta(days=days))
    p = _planned_flows(conn, today, today + timedelta(days=days))
    if not p.empty:
        p = p.rename(columns={"label": "payee"}).assign(kind="planned", category=None)[["date", "payee", "category", "kind", "amount"]]
        s = pd.concat([s, p]) if not s.empty else p
    return s.sort_values("date").reset_index(drop=True) if not s.empty else s


def safe_to_spend(conn, days: int = 30) -> dict:
    """How much can go to everyday spending over the next `days` without missing a bill, skipping
    sinking-fund set-asides, or dipping under the buffer. Counts paychecks expected in the window."""
    today = date.today()
    end = today + timedelta(days=days - 1)
    sched = recurring_schedule(conn, today, end)
    inc = float(sched[sched.kind == "income"].amount.sum()) if not sched.empty else 0.0
    bills = float(-sched[sched.kind == "expense"].amount.sum()) if not sched.empty else 0.0
    plans_due = float(-_planned_flows(conn, today, end).amount.sum())
    set_aside = 0.0
    sf = planned(conn)
    for p in (sf.itertuples() if not sf.empty else []):
        td = date.fromisoformat(p.target_date)
        if td <= end:
            continue  # already counted as due
        ml = max((td.year - today.year) * 12 + td.month - today.month, 1)
        need = ((p.down_cents or 0) / 100 if p.financed else p.amount) - p.saved
        set_aside += max(need, 0) / ml * days / 30
    cash = spendable_cash(conn)
    safe = cash + inc - bills - plans_due - set_aside - MIN_CASH_BUFFER
    typical = spending_profile(conn, "recent")["everyday_monthly"] * days / 30
    pay = sched[(sched.kind == "income") & (sched.amount > 500)] if not sched.empty else sched
    return {
        "window_days": days, "checking_balance": round(cash, 2),
        "paychecks_expected": round(inc, 2), "next_paycheck": pay.date.min().isoformat() if not pay.empty else None,
        "bills_due": round(bills, 2), "planned_due": round(plans_due, 2),
        "sinking_fund_set_aside": round(set_aside, 2), "buffer": MIN_CASH_BUFFER,
        "safe_to_spend": round(safe, 2), "per_day": round(safe / days, 2),
        "typical_everyday_spend": round(typical, 2),
        "headroom_vs_typical": round(safe - typical, 2),
        "bills": sched.to_dict("records") if not sched.empty else [],
    }
