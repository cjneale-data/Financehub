"""Problem areas: what is threatening the budget plan, ranked by how much it costs per month.

Every item carries `impact_monthly` (dollars/month against the plan; negative = helps), a severity judged
against the plan's surplus on base pay, a plain-English `detail`, and a suggested `fix`. Deterministic; see
tests/test_problems.py. Read-only: nothing here changes data.
"""
from __future__ import annotations

from datetime import date, timedelta

import pandas as pd

from finance import planning
from finance.analytics import core as A

# services this app replaces: a recurring charge from them is pure savings once you stop it
REPLACED_SERVICES = {"monarch": "This app replaces Monarch. Cancel it once you've run both side by side for a month."}
SEASONAL = {"Gas & Electric", "Water", "Garbage"}  # amounts follow the weather; price-change checks skip them
SUBSCRIPTION_CATEGORIES = {"Entertainment & Recreation", "Shopping", "Financial & Legal Services", "Fitness",
                           "Software", "Personal", "Education", "Fun Money"}


def _budget_specs() -> dict[str, dict]:
    out = {}
    for k, v in (A.load_budget().get("expenses") or {}).items():
        out[k] = v if isinstance(v, dict) else {"amount": v}
    return out


def _bill_charges(conn, tx_ids) -> pd.DataFrame:
    ids = [int(i) for i in tx_ids]
    if not ids:
        return pd.DataFrame(columns=["date", "amount"])
    df = A._df(conn, f"SELECT date, -amount_cents/100.0 AS amount FROM transactions WHERE id IN ({','.join('?' * len(ids))})", ids)
    return df.sort_values("date")


def _severity(impact: float, surplus: float) -> str:
    if impact <= 0:
        return "good"
    if impact >= max(surplus, 1) * 0.5:
        return "crit"
    if impact >= max(surplus, 1) * 0.15 or impact >= 50:
        return "warn"
    return "info"


def problem_areas(conn, today: date | None = None) -> dict:
    today = today or date.today()
    month = today.strftime("%Y-%m")
    specs = _budget_specs()
    fc = planning.forecast(conn, 24, basis="budget", n_sims=300)
    s = fc["summary"]
    surplus_base = float(s.get("monthly_surplus_base_pay_only", s["monthly_surplus_before_plans"]))
    rec = A.detect_recurring(conn)
    rec = rec[rec.kind == "expense"] if not rec.empty else rec
    items: list[dict] = []

    def add(kind, title, detail, impact, fix=None, category=None, link=None, **extra):
        items.append({"kind": kind, "title": title, "detail": detail, "impact_monthly": round(float(impact), 2),
                      "fix": fix, "category": category, "link": link, **extra})

    # 1. scheduled bills over the next 12 months vs the category's budget
    sched = planning.recurring_schedule(conn, today, today + timedelta(days=372))
    bills_cat = pd.Series(dtype=float)
    if not sched.empty:
        b = sched[sched.kind == "expense"]
        bills_cat = -b.groupby("category").amount.sum() / 12
    for cat, monthly in bills_cat.items():
        spec = specs.get(cat)
        payees = ", ".join(sorted(set(sched[(sched.kind == "expense") & (sched.category == cat)].payee))[:4])
        if spec is None:
            add("bill_no_budget", f"{cat} bills have no budget",
                f"{payees} cost about ${monthly:,.0f}/mo and aren't in any budget line, so they come straight out of the surplus.",
                monthly, fix=f"Add a {cat} budget line, or cancel.", category=cat, link="budget")
            continue
        over = monthly - float(spec["amount"])
        if over > max(5.0, 0.05 * float(spec["amount"])):
            add("bill_over_budget", f"{cat} bills cost more than the budget",
                f"{payees} are scheduled at about ${monthly:,.0f}/mo against a ${float(spec['amount']):,.0f} budget.",
                over, fix=f"Raise {cat} to ${monthly:,.0f}, or find a cheaper plan.", category=cat, link="budget")

    # 2. seasonal bills whose budget is a yearly average but doesn't roll over
    for cat in sorted(A.VARIABLE_BILLS & set(specs)):
        cat_sched = sched[(sched.kind == "expense") & (sched.category == cat)] if not sched.empty else sched
        if cat_sched.empty:
            continue
        by_m = -cat_sched.assign(m=pd.to_datetime(cat_sched.date).dt.strftime("%Y-%m")).groupby("m").amount.sum()
        bud = float(specs[cat]["amount"])
        peak = float(by_m.max())
        if peak > bud * 1.15 and not specs[cat].get("rollover"):
            hi = [pd.Period(m).strftime("%b") for m in by_m[by_m > bud * 1.05].index]
            add("seasonal_no_rollover", f"{cat} will run over budget in {', '.join(hi[:4])}" if hi else f"{cat} peaks above budget",
                f"Bills peak at about ${peak:,.0f} in {pd.Period(by_m.idxmax()).strftime('%B')} against a ${bud:,.0f} budget. "
                f"The budget covers the year on average but doesn't roll over, so cheaper months can't cover expensive ones.",
                0, fix=f"Turn on rollover for {cat} so what's left in cheap months carries into expensive ones.", category=cat, link="budget",
                peak_month=by_m.idxmax(), peak=round(peak, 2))

    # 3. price changes on fixed bills (latest charge vs the usual)
    for r in rec[rec.active].itertuples() if not rec.empty else []:
        if r.category in SEASONAL:
            continue
        ch = _bill_charges(conn, r.tx_ids)
        if len(ch) < 3:
            continue
        last = float(ch.amount.iloc[-1])
        usual = float(ch.amount.iloc[:-1].tail(6).median())
        per_year = {"weekly": 52, "biweekly": 26, "semimonthly": 24, "monthly": 12, "quarterly": 4, "annual": 1}.get(r.frequency, 12)
        delta_m = (last - usual) * per_year / 12
        if abs(last - usual) >= max(2.0, 0.05 * usual):
            up = last > usual
            add("price_increase" if up else "price_decrease",
                f"{r.payee} went {'up' if up else 'down'} to ${last:,.2f}",
                f"Was ${usual:,.2f} {r.frequency}; latest charge on {pd.Timestamp(ch.date.iloc[-1]):%b %d} is ${last:,.2f}"
                f" ({'+' if up else '−'}${abs(delta_m):,.0f}/mo).",
                delta_m, fix=("Check whether a promo ended or a plan changed." if up else "Good news, already counted in the forecast."),
                category=r.category, link="transactions")

    # 4. subscriptions worth a look (discretionary recurring), incl. services this app replaces
    for r in rec[rec.active].itertuples() if not rec.empty else []:
        name = str(r.payee or "")
        replaced = next((msg for k, msg in REPLACED_SERVICES.items() if k in name.lower()), None)
        if replaced or r.category in SUBSCRIPTION_CATEGORIES:
            m = abs(float(r.monthly_equiv))
            add("subscription_replaced" if replaced else "subscription", f"{name}: ${m * 12:,.0f}/yr",
                replaced or f"{r.frequency.title()} {r.category.lower()} charge of ${abs(r.typical_amount):,.2f}.",
                m if replaced else 0, fix="Cancel it." if replaced else "Keep if you use it; cancel if not.",
                category=r.category, link="transactions", monthly=round(m, 2))

    # 4b. bills that recently stopped: cancelled (claim the saving) or moved to an unlinked account (forecast blind spot)
    for r in rec[~rec.active].itertuples() if not rec.empty else []:
        last = date.fromisoformat(r.last_date)
        if (today - last).days > 150 or r.occurrences < 4:
            continue
        m = abs(float(r.monthly_equiv))
        add("bill_missing", f"{r.payee} hasn't charged since {last:%b %d}",
            f"It was about ${abs(r.typical_amount):,.2f} {r.frequency}. If you cancelled it, that's ${m:,.0f}/mo saved. "
            f"If it's now paid from a card or account that isn't linked, the forecast can't see it.",
            0, fix="Cancelled: lower its budget. Paid elsewhere: link that account in SimpleFIN.",
            category=r.category, link="transactions", monthly=round(m, 2), last_date=r.last_date)

    # 5. budget lines kept for bills that stopped (money you can move elsewhere)
    hist3 = A.category_monthly(conn, 4)
    hist3 = hist3[[c for c in hist3.columns if c < month]].iloc[:, -3:] if not hist3.empty else hist3
    stopped = rec[~rec.active] if not rec.empty else rec
    for cat in sorted(set(stopped.category.dropna()) if not stopped.empty else []):
        spec = specs.get(cat)
        still = rec[rec.active & (rec.category == cat)] if not rec.empty else rec
        spent3 = float(hist3.loc[cat].sum()) if cat in hist3.index else 0.0
        if spec and float(spec["amount"]) > 0 and still.empty and spent3 < 1:
            who = ", ".join(sorted(set(stopped[stopped.category == cat].payee)))
            add("stale_budget", f"{cat} budget has nothing to pay",
                f"{who} stopped charging and nothing has been spent here in 3 months, yet ${float(spec['amount']):,.0f}/mo is budgeted.",
                -float(spec["amount"]), fix="Lower it to $0 and move the money to savings or a tight category.",
                category=cat, link="budget")

    # 6. habits the plan depends on: trimmed categories where a typical month is well above budget
    bva = A.budget_vs_actual(conn, month).set_index("category")
    hist6 = A.category_monthly(conn, 7)
    hist6 = hist6[[c for c in hist6.columns if c < month]].iloc[:, -6:] if not hist6.empty else hist6
    elapsed = today.day / pd.Period(month).days_in_month
    for cat, spec in specs.items():
        if spec.get("variability") != "flexible" or cat not in hist6.index:
            continue
        typical = float(hist6.loc[cat].median())
        bud = float(spec["amount"])
        gap = typical - bud
        if gap > max(25.0, 0.10 * bud):
            spent = float(bva.loc[cat, "actual"]) if cat in bva.index else 0.0
            pace = spent / elapsed if elapsed >= 0.2 else None
            pace_txt = f" At this month's pace you'd spend ${pace:,.0f}." if pace is not None else ""
            top = A._df(conn, """SELECT COALESCE(payee, raw_description) AS p, -SUM(amount_cents)/100.0 AS amt FROM v_cashflow
                                 WHERE kind='expense' AND category=? AND date >= ? GROUP BY 1 ORDER BY 2 DESC LIMIT 3""",
                        (cat, (today - timedelta(days=90)).isoformat()))
            where = ", ".join(f"{r.p} ${r.amt / 3:,.0f}/mo" for r in top.itertuples()) if not top.empty else ""
            add("habit_gap", f"{cat}: plan needs ${gap:,.0f}/mo less",
                f"A typical month has been ${typical:,.0f}; the budget is ${bud:,.0f}.{pace_txt}",
                gap, fix=f"That's about ${bud * 12 / 52:,.0f}/week." + (f" Biggest lately: {where}." if where else ""), category=cat, link="budget", typical=round(typical, 2), budget=bud, spent=round(spent, 2),
                on_pace=None if pace is None else round(pace, 2))

    # 7. rollover pots that start in the red
    for cat, row in bva.iterrows():
        if specs.get(cat, {}).get("rollover") and float(row.get("rollover", 0) or 0) < -1:
            amt = -float(row["rollover"])
            per = float(specs[cat]["amount"]) or 1
            add("negative_rollover", f"{cat} starts the month ${amt:,.0f} in the red",
                f"Carried over from past overspending. At ${per:,.0f}/mo it takes about {amt / per:,.0f} months just to get back to zero.",
                0, fix="Reset the carried balance to $0 (pay the old overspend from savings), or accept the slow payback.",
                category=cat, link="budget", carried=round(-amt, 2))

    # 8. planned expenses due soon that aren't saved up
    for p in planning.planned(conn).itertuples() if not planning.planned(conn).empty else []:
        due = date.fromisoformat(p.target_date)
        short = float(p.amount) - float(p.saved or 0)
        if today <= due <= today + timedelta(days=60) and short > 0:
            add("planned_unfunded", f"{p.name} due {due:%b %d}",
                f"${float(p.amount):,.0f} due in {(due - today).days} days; ${float(p.saved or 0):,.0f} saved so far.",
                0, fix="It's in the forecast; make sure checking holds it that week.", category=p.category, link="plan",
                amount=float(p.amount), due=p.target_date)

    # 9. data quality: unreviewed / uncategorized transactions make every number above fuzzier
    n_unc = conn.execute("""SELECT COUNT(*) FROM transactions WHERE excluded=0 AND (category IS NULL OR category='Uncategorized')
                            AND date >= ?""", ((today - timedelta(days=90)).isoformat(),)).fetchone()[0]
    if n_unc:
        add("uncategorized", f"{n_unc} uncategorized transactions (90 days)",
            "Uncategorized spending can't be checked against a budget.", 0, fix="Categorize them in Review.", link="review", count=n_unc)

    order = {"crit": 0, "warn": 1, "info": 2, "good": 3}
    for it in items:
        it["severity"] = _severity(it["impact_monthly"], surplus_base) if it["impact_monthly"] else (
            "warn" if it["kind"] in ("negative_rollover", "seasonal_no_rollover", "planned_unfunded", "bill_missing") else "info")
    items.sort(key=lambda i: (order[i["severity"]], -abs(i["impact_monthly"])))
    at_stake = sum(i["impact_monthly"] for i in items if i["impact_monthly"] > 0)
    return {
        "month": month,
        "surplus_base_pay": round(surplus_base, 2),
        "surplus_with_bonuses": s["monthly_surplus_before_plans"],
        "monthly_at_stake": round(at_stake, 2),
        # base-pay surplus if none of the costing items are fixed (habits stay as they were, bills stay as they are)
        "surplus_if_unresolved": round(surplus_base - at_stake, 2),
        "recoverable_monthly": round(-sum(i["impact_monthly"] for i in items if i["impact_monthly"] < 0 and i["kind"] != "price_decrease")
                                     + sum(i["impact_monthly"] for i in items if i["kind"] == "subscription_replaced"), 2),
        "items": items,
    }
