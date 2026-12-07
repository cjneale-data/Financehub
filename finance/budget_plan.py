"""Rebuild the monthly budget from actual spending so it fits base take-home pay with a margin every month.

Method (all deterministic, see tests/test_budget_plan.py):
1. History = the last N complete months of expense spending per category, minus explicitly excluded
   transactions (pass-through money, one-offs) and minus money moved to your own investments (saving, not spending).
2. Each category gets a type:
   - fixed:     recurring bills that arrive every month (mortgage, utilities, insurance, giving): budget what it costs.
   - set-aside: lumpy costs (medical, car repairs, annual phone plans): budget the 12-month average every month
                with rollover, so the money is there when the big bill lands.
   - flexible:  day-to-day spending: start from a typical (median) month, then trim.
3. Trim flexible categories, in proportion to how much each can realistically give (CUT_CAPS), until
   budget + saving + margin <= base take-home pay. Extra pay (bonuses, overtime) is NOT budgeted: it goes to savings.
"""
from __future__ import annotations

import math
from datetime import date

import pandas as pd

from finance.analytics import core as A

# How far each flexible category can be trimmed from a typical month without being unrealistic.
CUT_CAPS = {
    "Shopping": 0.40, "Restaurants & Bars": 0.35, "Entertainment & Recreation": 0.35, "Coffee Shops": 0.30,
    "Clothing": 0.25, "Furniture & Housewares": 0.50, "Fun Money": 0.30, "Personal": 0.25, "Electronics": 0.50,
    "Groceries": 0.12, "Pets": 0.10, "Gas": 0.05, "Office Supplies & Expenses": 0.30,
}
DEFAULT_CAP = 0.15
FIXED_HINT = {"Mortgage", "Rent", "Gas & Electric", "Water", "Internet & Cable", "Insurance", "Charity",
              "Financial & Legal Services", "Fitness", "Child Care"}


def _round_up(x: float, step: int = 5) -> float:
    return float(math.ceil(x / step) * step) if x > 0 else 0.0


def history(conn, months: int = 12, exclude_ids: tuple[int, ...] = ()) -> tuple[pd.DataFrame, pd.DataFrame]:
    """(spending: category x month, saving: month totals). Only complete months."""
    first_full = (pd.Timestamp(date.today().replace(day=1)) - pd.DateOffset(months=months)).date().isoformat()
    this_month = date.today().replace(day=1).isoformat()
    tx = pd.read_sql_query(
        """SELECT v.id, v.month, COALESCE(v.category,'Uncategorized') AS category, -v.amount_cents/100.0 AS amt,
                  t.raw_description || ' ' || COALESCE(t.payee,'') AS text
           FROM v_cashflow v JOIN transactions t ON t.id = v.id
           WHERE v.kind='expense' AND v.date >= ? AND v.date < ?""", conn, params=(first_full, this_month))
    tx = tx[~tx.id.isin(exclude_ids)]
    is_saving = tx.text.str.contains(A.SAVINGS_DEST, regex=True)
    saving = tx[is_saving].groupby("month").amt.sum()
    spend = tx[~is_saving].pivot_table(index="category", columns="month", values="amt", aggfunc="sum", fill_value=0.0)
    months_idx = pd.period_range(first_full, periods=months, freq="M").strftime("%Y-%m")
    return spend.reindex(columns=months_idx, fill_value=0.0), saving.reindex(months_idx, fill_value=0.0)


def classify(conn, spend: pd.DataFrame) -> pd.DataFrame:
    rec = A.detect_recurring(conn)
    rec_monthly = (rec[rec.active & (rec.kind == "expense")].groupby("category").monthly_equiv.sum().abs()
                   if not rec.empty else pd.Series(dtype=float))
    df = pd.DataFrame({
        "mean12": spend.mean(axis=1), "median": spend.median(axis=1), "recent4": spend.iloc[:, -4:].mean(axis=1),
        "max": spend.max(axis=1), "months_active": (spend > 0).sum(axis=1)})
    df["recurring"] = df.index.map(rec_monthly).fillna(0.0)
    n = spend.shape[1]

    def kind(r) -> str:
        if r.name in FIXED_HINT or (r.recurring >= 0.6 * r.mean12 and r.months_active >= n - 2):
            return "fixed"
        med = r["median"]
        if r.months_active <= n * 0.7 or (med > 0 and r["max"] > 3 * med) or med == 0:
            return "set-aside"
        return "flexible"
    df["type"] = df.apply(kind, axis=1)
    return df[df.mean12 > 0.5]


def propose(conn, base_income: float, saving_monthly: float = 0.0, margin: float = 250.0, months: int = 12,
            exclude_ids: tuple[int, ...] = (), exclude_categories: tuple[str, ...] = (),
            overrides: dict[str, float] | None = None) -> dict:
    """Budget that leaves `margin` every month after `saving_monthly`, on `base_income` take-home.
    overrides: {category: amount} you've decided on (kept exactly; cuts come from the rest)."""
    overrides = overrides or {}
    spend, saving_hist = history(conn, months, exclude_ids)
    stats = classify(conn, spend.drop(index=[c for c in exclude_categories if c in spend.index]))
    current = A.load_budget().get("expenses") or {}

    lines = []
    for cat, r in stats.iterrows():
        if r.type == "fixed":
            # seasonal utilities: 12-month average (rollover evens out summer/winter); others: what it costs now
            start = r.mean12 if cat in A.VARIABLE_BILLS else max(r.recent4, r["median"])
        elif r.type == "set-aside":
            start = r.mean12
        else:
            start = r["median"]
        cur = current.get(cat)
        cur = (cur.get("amount") if isinstance(cur, dict) else cur) if cur is not None else None
        lines.append({"category": cat, "type": r.type, "avg_12mo": round(r.mean12, 2), "typical_month": round(r["median"], 2),
                      "last_4mo": round(r.recent4, 2), "biggest_month": round(r["max"], 2), "current_budget": cur,
                      "start": float(start)})
    df = pd.DataFrame(lines).set_index("category")
    for cat, amt in overrides.items():
        if cat not in df.index:
            df.loc[cat] = {"type": "fixed", "avg_12mo": 0.0, "typical_month": 0.0, "last_4mo": 0.0, "biggest_month": 0.0,
                           "current_budget": None, "start": float(amt)}
        df.loc[cat, "start"] = float(amt)

    df["proposed"] = df.start
    room_target = base_income - saving_monthly - margin
    needed = df.start.sum() - room_target
    # trimmable: day-to-day flexible spending, plus discretionary categories even when lumpy (entertainment,
    # clothing...). Lumpy necessities (medical, car repairs, phone plans, home repairs) and bills are never trimmed.
    flex = df[((df.type == "flexible") | df.index.isin(list(CUT_CAPS))) & ~df.index.isin(list(overrides))]
    caps = flex.start * flex.index.map(lambda c: CUT_CAPS.get(c, DEFAULT_CAP)).astype(float)
    if needed > 0 and caps.sum() > 0:
        share = (caps / caps.sum() * needed).clip(upper=caps)
        df.loc[share.index, "proposed"] = df.loc[share.index, "start"] - share
    # round: fixed/set-asides up to $5 (don't under-budget bills), flexible down to $5 (don't overshoot the cut)
    trimmed = set(flex.index) if needed > 0 else set()
    df["proposed"] = [(float(math.floor(p / 5) * 5) if c in trimmed else _round_up(p))
                      for c, p in zip(df.index, df.proposed)]
    # rounding bills up can eat the margin by a few dollars: take it from the largest trimmed line
    gap = (df.proposed.sum() + saving_monthly + margin) - base_income
    if trimmed and gap > 0:
        big = df.loc[list(trimmed)].proposed.idxmax()
        df.loc[big, "proposed"] = float(math.floor((df.loc[big, "proposed"] - gap) / 5) * 5)
    df["change_vs_typical"] = (df.proposed - df.start).round(2)
    df["change_vs_current_budget"] = [round(p - c, 2) if c is not None and not pd.isna(c) else None
                                      for p, c in zip(df.proposed, df.current_budget)]
    df["rollover"] = df.type == "set-aside"
    total = float(df.proposed.sum())
    surplus = base_income - saving_monthly - total
    shortfall = max(needed - float(caps.sum()), 0.0) if needed > 0 else 0.0
    hist_total = float(spend.drop(index=[c for c in exclude_categories if c in spend.index]).sum(axis=0).mean())
    return {
        "base_income": round(base_income, 2), "saving_monthly": round(saving_monthly, 2), "margin_target": margin,
        "total_budget": round(total, 2), "monthly_surplus": round(surplus, 2),
        "meets_target": surplus >= margin - 1, "shortfall_after_max_trims": round(shortfall, 2),
        "cut_needed_from_typical": round(max(needed, 0), 2), "avg_monthly_spending_12mo": round(hist_total, 2),
        "avg_monthly_saving_12mo": round(float(saving_hist.mean()), 2),
        "by_type": df.groupby("type").proposed.sum().round(2).to_dict(),
        "lines": df.reset_index().drop(columns=["start"]).round(2),
    }


def to_budget_yaml(plan: dict, keep: dict | None = None) -> dict:
    """budget.yaml 'expenses' block from a plan; keeps other keys (income, rollover_opening) from `keep`."""
    out = dict(keep or {})
    out["expenses"] = {r.category: {"amount": float(r.proposed),
                                    "variability": {"fixed": "fixed", "set-aside": "non_monthly"}.get(r.type, "flexible"),
                                    **({"rollover": True} if r.rollover else {})}
                       for r in plan["lines"].itertuples() if r.proposed > 0}
    return out
