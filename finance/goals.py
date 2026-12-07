"""Can the plan fund a set of dated savings goals? Month-by-month, from the plan forecast."""
from __future__ import annotations

from datetime import date

import pandas as pd

from finance import planning as P
from finance import problems


def _months_between(start: pd.Period, end: pd.Period) -> int:
    return (end.year - start.year) * 12 + end.month - start.month + 1


def required_monthly(current: float, target: float, n_months: int, annual_yield: float = 0.0) -> float:
    """Level monthly deposit that grows `current` to `target` in n_months (end-of-month deposits)."""
    need = target - current
    if need <= 0:
        return 0.0
    if n_months <= 0:
        return need
    r = annual_yield / 12
    fv_cur = current * (1 + r) ** n_months
    if r == 0:
        return (target - fv_cur) / n_months
    return max((target - fv_cur) * r / ((1 + r) ** n_months - 1), 0.0)


def allocate(goals: list[dict], monthly_surplus: pd.Series, annual_yield: float = 0.0, seed: float = 0.0) -> dict:
    """Pour each month's surplus into goals, earliest deadline first. A short month (negative surplus)
    is carried and repaid from later months before any goal gets money.
    goals: [{name, target, current, deadline 'YYYY-MM'}]; monthly_surplus indexed by 'YYYY-MM'."""
    r = annual_yield / 12
    order = sorted(range(len(goals)), key=lambda i: goals[i]["deadline"])
    bal = [float(g.get("current", 0.0)) for g in goals]
    done: dict[str, str | None] = {g["name"]: None for g in goals}
    at_deadline: dict[str, float] = {}
    pool = seed
    path = []
    for month, s in monthly_surplus.items():
        bal = [b * (1 + r) for b in bal]
        pool += float(s)
        for i in order:
            g = goals[i]
            gap = g["target"] - bal[i]
            if gap > 0 and pool > 0:
                put = min(gap, pool)
                bal[i] += put
                pool -= put
            if done[g["name"]] is None and bal[i] >= g["target"] - 0.005:
                done[g["name"]] = month
            if month == g["deadline"]:
                at_deadline[g["name"]] = bal[i]
        path.append({"month": month, **{g["name"]: round(bal[i], 2) for i, g in enumerate(goals)},
                     "unallocated": round(pool, 2)})
    out = []
    for i, g in enumerate(goals):
        have = at_deadline.get(g["name"])
        out.append({"name": g["name"], "target": g["target"], "deadline": g["deadline"],
                    "reached": done[g["name"]],
                    "on_time": done[g["name"]] is not None and done[g["name"]] <= g["deadline"],
                    "balance_at_deadline": round(have, 2) if have is not None else None,
                    "short_at_deadline": round(max(g["target"] - have, 0), 2) if have is not None else None})
    return {"goals": out, "path": path, "left_over": round(pool, 2)}


def load_goals(conn, path=None) -> list[dict]:
    """config/goals.yaml with `current` filled from the linked account's live balance where one is named."""
    import yaml
    from finance import db
    from finance.analytics import core as A
    path = path or db.ROOT / "config" / "goals.yaml"
    gs = (yaml.safe_load(path.read_text(encoding="utf-8")) if path.exists() else []) or []
    snap = A.accounts_snapshot(conn)
    for g in gs:
        g["target"] = float(g["target"])
        if g.get("deadline") is not None:
            g["deadline"] = str(g["deadline"])[:7]
        acct = g.get("account")
        hit = snap[snap.name.str.contains(acct, case=False, regex=False)] if acct and not snap.empty else None
        if hit is not None and not hit.empty:
            g["current"] = round(float(hit.balance.iloc[0]), 2)
            g["account_name"] = hit.name.iloc[0]
        g["current"] = float(g.get("current", 0.0) or 0.0)
    return gs


def goals_status(conn, annual_yield: float = 0.0) -> dict:
    """Goals from config plus, for dated goals, when the On-budget plan actually reaches each one."""
    gs = load_goals(conn)
    dated = [g for g in gs if g.get("deadline")]
    feas = goal_feasibility(conn, dated, annual_yield) if dated else None
    cases = {k: {x["name"]: x for x in v["goals"]} for k, v in (feas["cases"].items() if feas else [])}
    needs = {n["name"]: n for n in (feas["needs"] if feas else [])}
    for g in gs:
        n = g["name"]
        if n in needs:
            g["monthly_if_parallel"] = needs[n]["monthly_if_parallel"]
            g["on_budget"] = cases["on_budget"][n]
            g["base_pay_only"] = cases["base_pay_only"][n]
            g["habits_unchanged"] = cases["habits_unchanged"][n]
    summary = None
    if feas:
        summary = {k: feas[k] for k in ("total_still_needed", "monthly_if_parallel_total", "plan_surplus_monthly",
                                        "plan_surplus_base_pay_only", "habit_gaps_monthly",
                                        "windfalls_last_12m_not_forecast")}
        summary["surplus_through_last_deadline"] = feas["cases"]["on_budget"]["surplus_through_last_deadline"]
        summary["last_deadline"] = max(g["deadline"] for g in dated)
    return {"goals": gs, "summary": summary}


def goal_feasibility(conn, goals: list[dict],annual_yield: float = 0.0, horizon: int = 60,
                     seed_from_checking: float = 0.0, today: date | None = None) -> dict:
    """Test dated goals against the On-budget plan under three cases: plan with average bonuses,
    base pay only, and the plan if the spending gaps on the Issues page stay as they are."""
    today = today or date.today()
    f = P.forecast(conn, months=horizon, basis="budget", n_sims=200)
    m = f["monthly"].set_index("month")
    gaps = problems.problem_areas(conn, today=today)["monthly_at_stake"]
    first = pd.Period(today, "M")
    cases = {
        "on_budget": m.net,
        "base_pay_only": m.net - m.extra_pay,
        "habits_unchanged": m.net - pd.Series([gaps] * len(m), index=m.index).where(m.index != str(first), 0.0),
    }
    need = []
    total_req = 0.0
    for g in goals:
        n = _months_between(first, pd.Period(g["deadline"], "M"))
        req = required_monthly(g.get("current", 0.0), g["target"], n, annual_yield)
        total_req += req
        need.append({"name": g["name"], "still_needed": round(max(g["target"] - g.get("current", 0.0), 0), 2),
                     "months": n, "monthly_if_parallel": round(req, 2)})
    last = max(g["deadline"] for g in goals)
    window = m.loc[:last]
    results = {k: allocate(goals, v, annual_yield, seed_from_checking) for k, v in cases.items()}
    for k, v in cases.items():
        results[k]["surplus_through_last_deadline"] = round(float(v.loc[:last].sum()), 2)
    total_needed = sum(n["still_needed"] for n in need)
    return {
        "as_of": today.isoformat(), "annual_yield": annual_yield, "seed_from_checking": seed_from_checking,
        "needs": need, "total_still_needed": round(total_needed, 2),
        "monthly_if_parallel_total": round(total_req, 2),
        "plan_surplus_monthly": f["summary"]["monthly_surplus_before_plans"],
        "plan_surplus_base_pay_only": f["summary"]["monthly_surplus_base_pay_only"],
        "habit_gaps_monthly": gaps,
        "months_to_last_deadline": len(window),
        "windfalls_last_12m_not_forecast": f["summary"]["windfalls_last_12m_not_forecast"],
        "cases": results,
    }
