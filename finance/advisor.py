"""Answers to everyday questions ("how much is left for groceries?", "can I afford this?").

Deterministic: the chat model calls these and explains the result; it never does the arithmetic itself.
"""
from __future__ import annotations

from datetime import date, timedelta

import pandas as pd

from finance import planning
from finance.analytics import core as A


def _match_category(names: list[str], q: str) -> str | None:
    ql = q.strip().lower()
    for n in names:
        if n.lower() == ql:
            return n
    hits = [n for n in names if ql in n.lower() or n.lower() in ql]
    if not hits:  # "grocery" vs "Groceries"
        stem = ql.rstrip("sy")[:5]
        hits = [n for n in names if stem and stem in n.lower()]
    return min(hits, key=len) if hits else None


def budget_status(conn, category: str | None = None, month: str | None = None) -> dict:
    """Budget left for one category (fuzzy name match) or the whole month, with daily allowance for the rest
    of the month and the 6-month average for context."""
    today = date.today()
    month = month or today.strftime("%Y-%m")
    bva = A.budget_vs_actual(conn, month)
    days_in = pd.Period(month).days_in_month
    is_current = month == today.strftime("%Y-%m")
    days_left = (days_in - today.day + 1) if is_current else 0
    elapsed = today.day / days_in if is_current else 1.0
    hist = A.category_monthly(conn, 6)
    avg6 = hist.mean(axis=1) if not hist.empty else pd.Series(dtype=float)

    def row(r) -> dict:
        budgeted = r.variability != "unbudgeted"
        rem = float(r.remaining) if budgeted else None
        return {
            "category": r.category, "has_budget": budgeted, "budget": float(r.budget), "rollover": float(r.rollover),
            "available": float(r.available), "spent": float(r.actual), "remaining": rem,
            "over_budget": bool(budgeted and rem is not None and rem < 0),
            "per_day_left": round(rem / days_left, 2) if (rem and rem > 0 and days_left) else None,
            "share_spent": round(float(r.actual) / float(r.available), 3) if float(r.available) > 0 else None,
            "share_of_month_elapsed": round(elapsed, 3),
            "avg_last_6_months": round(float(avg6.get(r.category, 0.0)), 2),
            # + means a typical month comes in under budget by this much, - means over
            "budget_minus_typical_month": round(float(r.available) - float(avg6.get(r.category, 0.0)), 2) if budgeted else None,
            "projected_month_end_at_current_pace": round(float(r.actual) / elapsed, 2) if (is_current and elapsed > 0.2) else None,
            "variability": r.variability,
        }

    base = {"month": month, "days_left_in_month": days_left}
    if category:
        name = _match_category(list(bva.category) + [c for c in avg6.index if c not in set(bva.category)], category)
        if name is None:
            return {**base, "error": f"No category matching '{category}'.", "categories": sorted(bva.category)}
        hit = bva[bva.category == name]
        if hit.empty:
            return {**base, "category": name, "has_budget": False, "spent": 0.0,
                    "avg_last_6_months": round(float(avg6.get(name, 0.0)), 2), "note": "No budget and no spending this month."}
        out = {**base, **row(next(hit.itertuples()))}
        tx = pd.read_sql_query("""SELECT date, COALESCE(payee, raw_description) AS payee, -amount_cents/100.0 AS amount
                                  FROM v_cashflow WHERE kind='expense' AND month=? AND category=? ORDER BY date DESC LIMIT 8""",
                               conn, params=(month, name))
        out["recent_transactions"] = tx.to_dict("records")
        return out
    rows = [row(r) for r in bva.itertuples()]
    budgeted = [r for r in rows if r["has_budget"]]
    return {**base, "total_available": round(sum(max(r["available"], 0) for r in budgeted), 2),
            "total_spent": round(sum(r["spent"] for r in rows), 2),
            "over_budget": [r["category"] for r in budgeted if r["over_budget"]],
            "unbudgeted_spending": {r["category"]: r["spent"] for r in rows if not r["has_budget"] and r["spent"] > 0},
            "categories": rows}


def _checking_path(conn, days: int, extra: dict[date, float] | None = None) -> list[tuple[date, float]]:
    """Day-by-day checking balance: scheduled bills/paychecks/planned items, typical everyday spending spread
    evenly (recent 4-month rate), plus any extra one-off amounts."""
    today = date.today()
    bal = planning.spendable_cash(conn)
    per_day = planning.spending_profile(conn, "recent")["everyday_monthly"] / 30.4
    sched = planning.upcoming_bills(conn, days)
    by_day: dict[date, float] = {}
    for r in (sched.itertuples() if not sched.empty else []):
        d = r.date if isinstance(r.date, date) else pd.Timestamp(r.date).date()
        by_day[d] = by_day.get(d, 0.0) + float(r.amount)
    for d, a in (extra or {}).items():
        by_day[d] = by_day.get(d, 0.0) + a
    path = []
    for i in range(days + 1):
        d = today + timedelta(days=i)
        bal += by_day.get(d, 0.0) - (per_day if i else 0.0)
        path.append((d, round(bal, 2)))
    return path


def can_i_afford(conn, amount: float, when: str | None = None, category: str | None = None,
                 label: str = "purchase") -> dict:
    """Should this purchase happen? Checks, in order: the category's budget, 30-day safe-to-spend, the day-by-day
    checking balance around the purchase (does it stay positive / above the cushion), the 2-year forecast in a
    bad stretch, and whether any planned big expense becomes at risk."""
    today = date.today()
    d = date.fromisoformat(when) if when else today
    d = max(d, today)
    amount = abs(float(amount))
    buf = planning.MIN_CASH_BUFFER
    reasons, cautions = [], []

    # 1. category budget (only meaningful for this month)
    cat = None
    if category:
        bs = budget_status(conn, category, d.strftime("%Y-%m") if d.strftime("%Y-%m") == today.strftime("%Y-%m") else None)
        if "error" not in bs:
            cat = {"category": bs["category"], "has_budget": bs.get("has_budget", False), "remaining_before": bs.get("remaining"),
                   "remaining_after": round(bs["remaining"] - amount, 2) if bs.get("remaining") is not None else None,
                   "avg_last_6_months": bs.get("avg_last_6_months")}
            if cat["remaining_after"] is not None and cat["remaining_after"] < 0:
                cautions.append(f"Puts {bs['category']} {abs(cat['remaining_after']):,.0f} over budget this month.")
            elif cat["remaining_after"] is not None:
                reasons.append(f"Fits the {bs['category']} budget ({cat['remaining_after']:,.0f} left after).")

    # 2. safe to spend (next 30 days)
    sts = planning.safe_to_spend(conn)
    within30 = (d - today).days < 30
    fits_sts = amount <= sts["safe_to_spend"]
    if within30:
        (reasons if fits_sts else cautions).append(
            f"{'Within' if fits_sts else 'More than'} your 30-day safe-to-spend of {sts['safe_to_spend']:,.0f}.")

    # 3. day-by-day checking around the purchase
    horizon = min(max((d - today).days + 45, 45), 180)
    before = _checking_path(conn, horizon)
    after = _checking_path(conn, horizon, {d: -amount})
    low_after = min(after, key=lambda x: x[1])
    on_day = next(b for dd, b in after if dd == d)
    checking = {"balance_on_purchase_day_after": on_day, "lowest_after": low_after[1], "lowest_date": low_after[0].isoformat(),
                "lowest_before": min(b for _, b in before), "horizon_days": horizon,
                "move_from_savings_to_stay_positive": round(max(-low_after[1], 0), 2),
                "move_from_savings_to_keep_cushion": round(max(buf - low_after[1], 0), 2),
                "savings_available": round(planning.liquid_cash(conn) - planning.spendable_cash(conn), 2),
                "note": "Checking only; savings not counted. Assumes everyday spending at your recent 4-month rate."}
    if low_after[1] < 0:
        cautions.append(f"Checking would go negative (about {low_after[1]:,.0f} around {low_after[0]:%b %d}) unless you move money from savings.")
    elif low_after[1] < buf:
        cautions.append(f"Checking would dip under your {buf:,.0f} cushion (to about {low_after[1]:,.0f} around {low_after[0]:%b %d}).")
    else:
        reasons.append(f"Checking stays above the {buf:,.0f} cushion (lowest about {low_after[1]:,.0f} around {low_after[0]:%b %d}).")

    # 4. longer-range forecast, both bases
    longer = {}
    for basis in ("recent", "12m"):
        base = planning.forecast(conn, 24, basis=basis, n_sims=1200)
        test = planning.forecast(conn, 24, basis=basis, n_sims=1200,
                                 extra_events=[{"date": d.isoformat(), "amount": -amount, "label": label}])
        m = test["monthly"]
        first_bad = m[m.p10 < buf]
        longer[basis] = {"surplus_per_month": base["summary"]["monthly_surplus_before_plans"],
                         "lowest_bad_case_before": float(base["monthly"].p10.min()), "lowest_bad_case_after": float(m.p10.min()),
                         "first_month_under_cushion_bad_case": first_bad.month.iloc[0] if not first_bad.empty else None,
                         "expected_cash_in_12_months_after": float(m.p50.iloc[min(12, len(m) - 1)])}
        # planned items whose month turns bad because of this purchase
        hurt = []
        for p in (test["planned_flows"].itertuples() if not test["planned_flows"].empty else []):
            mo = pd.Timestamp(p.date).strftime("%Y-%m")
            b, t = base["monthly"].set_index("month").p10.get(mo), m.set_index("month").p10.get(mo)
            if b is not None and t is not None and b >= buf > t:
                hurt.append(p.label)
        longer[basis]["planned_items_put_at_risk"] = hurt
        if hurt:
            cautions.append(f"Puts planned item(s) at risk ({basis} basis): {', '.join(hurt)}.")
    if longer["12m"]["surplus_per_month"] < 0:
        cautions.append(f"Bigger picture: on a 12-month view you run {abs(longer['12m']['surplus_per_month']):,.0f}/mo short, "
                        "so any one-off purchase comes out of savings you aren't replacing.")

    if low_after[1] < 0:
        verdict = "no"
    elif low_after[1] < buf or (cat and cat["remaining_after"] is not None and cat["remaining_after"] < 0) or (within30 and not fits_sts):
        verdict = "tight"
    elif cautions:
        verdict = "yes_with_caveats"
    else:
        verdict = "yes"
    return {"label": label, "amount": amount, "date": d.isoformat(), "verdict": verdict,
            "reasons": reasons, "cautions": cautions, "category_budget": cat,
            "safe_to_spend_30d": sts["safe_to_spend"], "checking": checking, "forecast": longer,
            "cushion": buf}
