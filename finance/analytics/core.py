"""Deterministic analytics. Every number the advisor quotes should come from here, not from LLM arithmetic."""
from __future__ import annotations

from datetime import date, timedelta

import pandas as pd
import yaml

from finance import db

LIQUID = ("depository",)
INVESTED = ("investment", "retirement")


def _df(conn, sql, params=()):
    return pd.read_sql_query(sql, conn, params=params)


def _signed_balance(row) -> int:
    """Liabilities always count negative regardless of how the source reported the sign."""
    return row["balance_cents"] if row["is_asset"] else -abs(row["balance_cents"])


# ---------- balances / net worth ----------

def accounts_snapshot(conn) -> pd.DataFrame:
    df = _df(conn, """SELECT id, name, institution, type, is_asset, hidden, balance_date, balance_cents
                      FROM v_latest_balance WHERE closed=0""")
    if df.empty:
        return df
    df["balance"] = df.apply(_signed_balance, axis=1) / 100
    df["stale_days"] = (pd.Timestamp(date.today()) - pd.to_datetime(df["balance_date"])).dt.days
    return df.sort_values(["is_asset", "balance"], ascending=[False, False])


def net_worth_summary(conn) -> dict:
    df = accounts_snapshot(conn)
    if df.empty:
        return {"net_worth": 0, "assets": 0, "liabilities": 0, "by_type": {}}
    df = df[df.hidden == 0]
    by_type = df.groupby("type")["balance"].sum().round(2).to_dict()
    assets = df.loc[df.balance > 0, "balance"].sum()
    liab = df.loc[df.balance < 0, "balance"].sum()
    return {
        "net_worth": round(assets + liab, 2),
        "assets": round(assets, 2),
        "liabilities": round(liab, 2),
        "liquid_cash": round(df.loc[df.type.isin(LIQUID), "balance"].sum(), 2),
        "invested": round(df.loc[df.type.isin(INVESTED), "balance"].sum(), 2),
        "retirement": round(df.loc[df.type == "retirement", "balance"].sum(), 2),
        "real_estate_equity": round(by_type.get("property", 0) + by_type.get("mortgage", 0), 2),
        "consumer_debt": round(by_type.get("credit", 0) + by_type.get("loan", 0), 2),
        "by_type": by_type,
        # live feeds should refresh daily; manual entries (homes, offline accounts) are updated monthly
        "stale_accounts": df.loc[(df.stale_days > 7) & ~df.id.str.startswith("manual:")
                                 | (df.stale_days > 45), "name"].tolist(),
    }


def net_worth_history(conn, start: str | None = None, freq: str = "MS") -> pd.DataFrame:
    """Forward-filled balances per account, summed. freq: 'D', 'W', 'MS'."""
    bal = _df(conn, """SELECT b.account_id, b.date, b.balance_cents, a.is_asset, a.type
                       FROM balances b JOIN accounts a ON a.id=b.account_id WHERE a.hidden=0""")
    if bal.empty:
        return pd.DataFrame(columns=["date", "net_worth", "assets", "liabilities"])
    bal["value"] = bal.apply(_signed_balance, axis=1) / 100
    bal["date"] = pd.to_datetime(bal["date"])
    wide = bal.pivot_table(index="date", columns="account_id", values="value", aggfunc="last")
    idx = pd.date_range(start or wide.index.min(), date.today(), freq="D")
    wide = wide.reindex(wide.index.union(idx)).sort_index().ffill().reindex(idx)
    out = pd.DataFrame({
        "net_worth": wide.sum(axis=1, min_count=1),
        "assets": wide.where(wide > 0).sum(axis=1),
        "liabilities": wide.where(wide < 0).sum(axis=1),
    })
    if freq != "D":
        out = out.resample(freq).last() if freq != "MS" else out.groupby(out.index.to_period("M")).last().to_timestamp()
    return out.round(2).reset_index(names="date")


# ---------- cash flow ----------

def monthly_cashflow(conn, months: int = 12) -> pd.DataFrame:
    start = (date.today().replace(day=1) - pd.DateOffset(months=months - 1)).date().isoformat()
    df = _df(conn, """SELECT month,
                        SUM(CASE WHEN kind='income' THEN amount_cents ELSE 0 END)/100.0 AS income,
                        -SUM(CASE WHEN kind='expense' THEN amount_cents ELSE 0 END)/100.0 AS expenses
                      FROM v_cashflow WHERE date >= ? GROUP BY month ORDER BY month""", (start,))
    saved = _df(conn, """SELECT substr(t.date,1,7) AS month, -SUM(t.amount_cents)/100.0 AS saved_invested
                         FROM transactions t JOIN accounts a ON a.id=t.account_id
                         WHERE t.is_transfer=1 AND t.amount_cents<0 AND t.excluded=0 AND t.pending=0
                           AND a.type='depository' AND t.date >= ?
                           AND (t.raw_description || ' ' || COALESCE(t.payee,'')) REGEXP ?
                         GROUP BY 1""", (start, SAVINGS_DEST)) if _has_regexp(conn) else pd.DataFrame(columns=["month", "saved_invested"])
    df = df.merge(saved, on="month", how="left").fillna({"saved_invested": 0})
    df["net"] = df["income"] - df["expenses"]
    df["savings_rate"] = (df["net"] / df["income"].where(df["income"] > 0)).round(3)
    return df.round(2)


# money leaving checking for your own investment/savings accounts that aren't connected (counts as saving).
# Add your own providers in config/app.yaml -> savings_destinations: [names or regexes]
def _savings_dest() -> str:
    base = ["fidelity", "vanguard", "schwab", "robinhood", "betterment", "wealthfront", "ira contrib"]
    p = db.ROOT / "config" / "app.yaml"
    extra = ((yaml.safe_load(p.read_text(encoding="utf-8")) or {}).get("savings_destinations") or []) if p.exists() else []
    return "(?i)" + "|".join([*map(str, extra), *base])


SAVINGS_DEST = _savings_dest()


def _has_regexp(conn) -> bool:
    import re
    try:
        conn.create_function("REGEXP", 2, lambda pat, s: bool(re.search(pat, s or "")), deterministic=True)
        return True
    except Exception:
        return False


def spending_by_category(conn, start: str, end: str) -> pd.DataFrame:
    return _df(conn, """SELECT COALESCE(category,'Uncategorized') AS category, group_name,
                          -SUM(amount_cents)/100.0 AS spent, COUNT(*) AS n
                        FROM v_cashflow WHERE kind='expense' AND date BETWEEN ? AND ?
                        GROUP BY 1,2 ORDER BY spent DESC""", (start, end)).round(2)


def category_monthly(conn, months: int = 12) -> pd.DataFrame:
    start = (date.today().replace(day=1) - pd.DateOffset(months=months - 1)).date().isoformat()
    df = _df(conn, """SELECT month, COALESCE(category,'Uncategorized') AS category,
                        -SUM(amount_cents)/100.0 AS spent
                      FROM v_cashflow WHERE kind='expense' AND date >= ? GROUP BY 1,2""", (start,))
    return df.pivot_table(index="category", columns="month", values="spent", fill_value=0).round(2)


def baseline(conn, months: int = 6) -> dict:
    """Typical month over the last N *complete* months: the anchor for every forecast and scenario."""
    first = date.today().replace(day=1)
    start = (first - pd.DateOffset(months=months)).date().isoformat()
    end = (first - timedelta(days=1)).isoformat()
    cf = _df(conn, """SELECT month,
                        SUM(CASE WHEN kind='income' THEN amount_cents ELSE 0 END)/100.0 AS income,
                        -SUM(CASE WHEN kind='expense' THEN amount_cents ELSE 0 END)/100.0 AS expenses
                      FROM v_cashflow WHERE date BETWEEN ? AND ? GROUP BY month""", (start, end))
    if cf.empty:
        return {"months_of_data": 0, "avg_income": 0, "avg_expenses": 0, "avg_net": 0}
    fixed = _fixed_categories()
    cats = spending_by_category(conn, start, end)
    n = len(cf)
    cats["monthly_avg"] = (cats["spent"] / n).round(2)
    return {
        "months_of_data": n,
        "period": f"{start}..{end}",
        "avg_income": round(cf.income.mean(), 2),
        "avg_expenses": round(cf.expenses.mean(), 2),
        "median_expenses": round(cf.expenses.median(), 2),
        "avg_net": round((cf.income - cf.expenses).mean(), 2),
        "expense_volatility": round(cf.expenses.std(ddof=0), 2) if n > 1 else 0,
        "essential_monthly": round(cats.loc[cats.category.isin(fixed), "monthly_avg"].sum(), 2),
        "top_categories": cats.head(10)[["category", "monthly_avg"]].to_dict("records"),
    }


def _fixed_categories() -> set[str]:
    """Essentials = fixed-budget categories + groceries/gas/medical/insurance-type necessities."""
    path = db.ROOT / "config" / "budget.yaml"
    fixed = {"Groceries", "Gas", "Medical", "Insurance", "Mortgage", "Rent", "Gas & Electric", "Water",
             "Internet & Cable", "Phone", "Auto Payment", "Student Loans", "Child Care", "Garbage"}
    if path.exists():
        b = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
        fixed |= {k for k, v in (b.get("expenses") or {}).items() if isinstance(v, dict) and v.get("variability") == "fixed"
                  and k not in ("Charity",)}
    return fixed


def emergency_fund_months(conn) -> dict:
    nw = net_worth_summary(conn)
    b = baseline(conn)
    ess = b.get("essential_monthly") or b.get("avg_expenses") or 0
    return {
        "liquid_cash": nw.get("liquid_cash", 0),
        "essential_monthly": ess,
        "months_covered": round(nw.get("liquid_cash", 0) / ess, 1) if ess else None,
        "months_covered_all_spending": round(nw.get("liquid_cash", 0) / b["avg_expenses"], 1) if b.get("avg_expenses") else None,
    }


# ---------- budget ----------

def load_budget() -> dict:
    path = db.ROOT / "config" / "budget.yaml"
    return yaml.safe_load(path.read_text(encoding="utf-8")) if path.exists() else {"expenses": {}, "income": {}}


def budget_vs_actual(conn, month: str | None = None) -> pd.DataFrame:
    month = month or date.today().strftime("%Y-%m")
    b = load_budget()
    actual = _df(conn, """SELECT COALESCE(category,'Uncategorized') AS category,
                            -SUM(amount_cents)/100.0 AS actual
                          FROM v_cashflow WHERE kind='expense' AND month=? GROUP BY 1""", (month,))
    rows = []
    for cat, spec in (b.get("expenses") or {}).items():
        spec = spec if isinstance(spec, dict) else {"amount": spec}
        roll = _rollover(conn, cat, spec, month) if spec.get("rollover") else 0.0
        rows.append({"category": cat, "budget": float(spec["amount"]), "rollover": roll,
                     "variability": spec.get("variability", "flexible")})
    df = pd.DataFrame(rows, columns=["category", "budget", "rollover", "variability"])
    df = df.merge(actual, on="category", how="outer").fillna({"budget": 0, "rollover": 0, "actual": 0,
                                                               "variability": "unbudgeted"})
    df["available"] = df["budget"] + df["rollover"]
    df["remaining"] = df["available"] - df["actual"]
    # pace: how much of the month has elapsed vs how much of budget is used
    today = date.today()
    if month == today.strftime("%Y-%m"):
        days = pd.Period(month).days_in_month
        df["pace"] = ((df["actual"] / df["available"].where(df["available"] > 0)) / (today.day / days)).round(2)
    return df.sort_values("actual", ascending=False).round(2)


def _rollover(conn, cat, spec, month) -> float:
    """Carry-over into `month` = opening balance (ported from Monarch) + sum of (budget - actual) for the
    months between the opening month and `month`."""
    opening = (load_budget().get("rollover_opening") or {})
    start = opening.get("month")
    if not start or month < start:
        return 0.0
    bal = float((opening.get("balances") or {}).get(cat, 0.0))
    if month == start:
        return round(bal, 2)
    rows = _df(conn, """SELECT month, -SUM(amount_cents)/100.0 AS actual FROM v_cashflow
                        WHERE kind='expense' AND category=? AND month >= ? AND month < ? GROUP BY month""", (cat, start, month))
    months = pd.period_range(start, pd.Period(month) - 1, freq="M")
    return round(bal + len(months) * float(spec["amount"]) - rows.actual.sum(), 2)


# ---------- recurring + anomalies ----------

VARIABLE_BILLS = {"Gas & Electric", "Water", "Garbage", "Internet & Cable", "Phone", "Insurance"}
_FREQS = (("weekly", 6, 8, 52), ("biweekly", 13, 16, 26), ("monthly", 27, 33, 12),
          ("quarterly", 85, 95, 4), ("annual", 355, 375, 1))


def _recurring_fit(g: pd.DataFrame, strict: bool = False):
    """strict: used when carving a sub-pattern out of a busy merchant; requires near-identical amounts
    (true subscriptions) and 4+ occurrences so random purchases can't masquerade as a bill."""
    if len(g) < (4 if strict else 3):
        return None
    g = g.sort_values("date")
    gaps = g.date.diff().dt.days.dropna()
    med_gap = gaps.median()
    med_amt = g.amount_cents.median()
    spread = (g.amount_cents.std(ddof=0) / abs(med_amt)) if med_amt else 9
    # utilities legitimately vary with the season
    variable_ok = g.category.isin(VARIABLE_BILLS).mean() >= 0.5
    max_spread = 0.03 if strict else (5.0 if variable_ok else 0.35)  # utilities: judge on timing, not amount
    if spread < max_spread and 12 <= med_gap <= 17 and len(g) >= 4:
        days = _semimonthly_days(g.date)
        if days:
            return "semimonthly", 24, med_gap
    for label, lo, hi, per_year in _FREQS:
        if lo <= med_gap <= hi and gaps.between(lo - 3, hi + 3).mean() >= 0.7 and spread < max_spread:
            return label, per_year, med_gap
    return None


def _semimonthly_days(dates: pd.Series) -> list[int] | None:
    """Paid on two fixed days of the month (e.g. 5th & 20th, moved a few days for weekends) rather than every 14
    days. Biweekly dates drift through the month, so they fail the 'two tight clusters' test."""
    dom = pd.Series(pd.to_datetime(dates).dt.day.values)
    lo, hi = dom[dom <= 15], dom[dom > 15]
    if len(lo) < 2 or len(hi) < 2 or min(len(lo), len(hi)) / len(dom) < 0.3:
        return None
    a, b = int(lo.median()), int(hi.median())
    if (lo - a).abs().max() <= 3 and (hi - b).abs().max() <= 3:
        return [a, b]
    return None


def next_semimonthly(after: date, days: list[int]) -> date:
    d = after + timedelta(days=1)
    while True:
        last = pd.Period(d, "M").days_in_month
        if d.day in [min(x, last) for x in days]:
            return d
        d += timedelta(days=1)


_REC_CACHE: dict = {}


def detect_recurring(conn, lookback_days: int = 400) -> pd.DataFrame:
    """Cached per data state: recomputed whenever transactions are added, removed, recategorized or hidden."""
    sig = conn.execute("""SELECT COUNT(*), MAX(id), TOTAL(amount_cents), TOTAL(length(category)), TOTAL(excluded),
                                 TOTAL(is_transfer), TOTAL(length(payee)), date('now') FROM transactions""").fetchone()
    key = (conn.execute("PRAGMA database_list").fetchone()[2], id(conn), lookback_days, tuple(sig))
    if key not in _REC_CACHE:
        if len(_REC_CACHE) > 8:
            _REC_CACHE.clear()
        _REC_CACHE[key] = _detect_recurring(conn, lookback_days)
    return _REC_CACHE[key].copy()


def _parallel_merchants(g: pd.DataFrame) -> bool:
    """True when 2+ differently-named merchants in one group bill during the same months at clearly different
    amounts (Acme Fiber $60 + Acme Cloud $4.99). A merchant renamed over time (old import name -> new bank
    name) bills in sequence, not in parallel, and stays one bill."""
    subs = [sg for _, sg in g.groupby("full") if len(sg) >= 3]
    for i in range(len(subs)):
        for j in range(i + 1, len(subs)):
            a, b = subs[i], subs[j]
            overlap = min(a.date.max(), b.date.max()) - max(a.date.min(), b.date.min())
            ma, mb = abs(a.amount_cents.median()), abs(b.amount_cents.median())
            if overlap.days >= 45 and max(ma, mb) > 1.5 * max(min(ma, mb), 1):
                return True
    return False


def _detect_recurring(conn, lookback_days: int = 400) -> pd.DataFrame:
    """Recurring income/bills. Groups by merchant (first significant word, so 'Acme' and
    'Acme Mtge Payment' merge); if a merchant mixes a subscription with ad-hoc buys (Amazon vs
    Amazon Prime), falls back to sub-groups of similar amounts."""
    import math

    from finance.categorize import normalize_payee

    since = (date.today() - timedelta(days=lookback_days)).isoformat()
    tx = _df(conn, """SELECT id, date, amount_cents, raw_description, payee, category, kind
                      FROM v_cashflow WHERE date >= ?""", (since,))
    if tx.empty:
        return pd.DataFrame()
    first = lambda s: (s.split() or [""])[0]
    tx["key"] = [first(normalize_payee(p) or normalize_payee(d)) for p, d in zip(tx.payee, tx.raw_description)]
    tx["full"] = [normalize_payee(p) or normalize_payee(d) for p, d in zip(tx.payee, tx.raw_description)]
    tx["bucket"] = [round(math.log(abs(a) or 1) / 0.15) for a in tx.amount_cents]
    tx["date"] = pd.to_datetime(tx["date"])
    out = []
    for key, g in tx.groupby("key"):
        if not key or len(g) < 3:
            continue
        # widest grouping that looks recurring wins: merchant word -> full merchant name -> similar amounts
        found, used = [], set()
        # two different merchants sharing a first word (Acme Fiber vs Acme Cloud) are separate bills
        distinct_merchants = _parallel_merchants(g)
        if not distinct_merchants and _recurring_fit(g):
            found = [g]
        else:
            for _, fg in g.groupby("full"):
                if _recurring_fit(fg):
                    found.append(fg); used |= set(fg.index)
            rest = g.drop(index=list(used))
            for _, bg in rest.groupby("bucket"):
                if _recurring_fit(bg, strict=True):
                    found.append(bg)
        for sg in found:
            fit = _recurring_fit(sg) or _recurring_fit(sg, strict=True)
            label, per_year, med_gap = fit
            sg = sg.sort_values("date")
            amt = sg.amount_cents.median() / 100
            last = sg.date.max()
            out.append({"payee": sg.payee.mode().iloc[0] if sg.payee.notna().any() else key.title(),
                        "category": sg.category.dropna().iloc[-1] if sg.category.notna().any() else None,
                        "kind": sg.kind.iloc[-1], "frequency": label, "typical_amount": round(amt, 2),
                        "monthly_equiv": round(amt * per_year / 12, 2),
                        "last_date": last.date().isoformat(),
                        "next_expected": (next_semimonthly(last.date(), _semimonthly_days(sg.date)) if label == "semimonthly"
                                          else (last + pd.Timedelta(days=med_gap)).date()).isoformat(),
                        "days_of_month": _semimonthly_days(sg.date) if label == "semimonthly" else None,
                        "interval_days": float(med_gap),
                        # variable bills (utilities) trend seasonally: forecast with the latest 3, not the median
                        "recent_amount": round(sg.amount_cents.tail(3).mean() / 100, 2),
                        "active": (pd.Timestamp(date.today()) - last).days <= med_gap * 1.6,
                        "occurrences": len(sg),
                        "tx_ids": sg["id"].tolist()})
    return pd.DataFrame(out).sort_values("monthly_equiv") if out else pd.DataFrame()


def anomalies(conn, days: int = 45) -> pd.DataFrame:
    """Recent expenses > 3x the category's typical transaction, plus large first-time merchants."""
    since = (date.today() - timedelta(days=days)).isoformat()
    hist = _df(conn, """SELECT category, -amount_cents/100.0 AS amt FROM v_cashflow
                        WHERE kind='expense' AND date < ?""", (since,))
    med = hist.groupby("category")["amt"].median() if not hist.empty else pd.Series(dtype=float)
    recent = _df(conn, """SELECT id, date, payee, raw_description, category, -amount_cents/100.0 AS amount
                          FROM v_cashflow WHERE kind='expense' AND date >= ? ORDER BY amount DESC""", (since,))
    if recent.empty:
        return recent
    recent["typical"] = recent.category.map(med)
    recent["reason"] = None
    big = recent.amount > 3 * recent.typical.fillna(float("inf"))
    recent.loc[big & (recent.amount > 50), "reason"] = "3x+ typical for category"
    recent.loc[recent.category.isna() & (recent.amount > 100), "reason"] = "uncategorized & large"
    return recent[recent.reason.notna()].round(2)
