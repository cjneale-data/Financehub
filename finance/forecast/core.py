"""Forecasting: liquid-cash projection and retirement Monte Carlo.

All returns are REAL (after inflation) so outputs are in today's dollars.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date

import numpy as np
import pandas as pd
import yaml

from finance import db
from finance.analytics import core as A

# Real return assumptions by risk profile (long-run, after inflation; mean, stdev)
RISK_PROFILES = {
    "conservative": (0.030, 0.07),   # ~40/60 stocks/bonds
    "moderate": (0.045, 0.11),       # ~70/30
    "aggressive": (0.055, 0.15),     # ~90/10
}


def profile() -> dict:
    path = db.ROOT / "config" / "profile.yaml"
    return (yaml.safe_load(path.read_text(encoding="utf-8")) if path.exists() else {}) or {}


@dataclass
class Event:
    """A one-off or recurring change to the cash forecast. amount: + inflow / - outflow (dollars)."""
    month: int            # months from now (0 = this month)
    amount: float
    label: str
    recurring_months: int = 1   # e.g. new car payment 60 months


def cash_forecast(conn, months: int = 24, events: list[Event] | None = None, n_sims: int = 2000,
                  monthly_net_override: float | None = None, seed: int = 7) -> pd.DataFrame:
    """Project liquid cash month by month. Uncertainty comes from historical expense volatility."""
    b = A.baseline(conn)
    nw = A.net_worth_summary(conn)
    start_cash = nw.get("liquid_cash", 0.0)
    net = monthly_net_override if monthly_net_override is not None else b.get("avg_net", 0.0)
    vol = b.get("expense_volatility", 0.0) or 0.0
    rng = np.random.default_rng(seed)
    shocks = rng.normal(0, vol, size=(n_sims, months))
    flows = np.full((n_sims, months), net) - shocks
    ev = np.zeros(months)
    for e in events or []:
        for m in range(e.month, min(e.month + e.recurring_months, months)):
            ev[m] += e.amount
    flows += ev
    paths = start_cash + np.cumsum(flows, axis=1)
    idx = pd.period_range(date.today(), periods=months, freq="M").astype(str)
    return pd.DataFrame({
        "month": idx,
        "p10": np.percentile(paths, 10, axis=0),
        "p50": np.percentile(paths, 50, axis=0),
        "p90": np.percentile(paths, 90, axis=0),
        "expected_flow": net + ev,
        "prob_below_zero": (paths < 0).mean(axis=0),
    }).round(2)


@dataclass
class RetirementInputs:
    current_age: int
    retirement_age: int = 65
    end_age: int = 92
    current_balance: float = 0.0          # invested assets earmarked for retirement
    annual_contribution: float = 0.0      # employee + employer, today's dollars
    contribution_growth: float = 0.01     # real raise per year
    retirement_spending: float = 60000.0  # annual, today's dollars, from portfolio + SS
    social_security: float = 0.0          # annual, today's dollars
    ss_start_age: int = 67
    other_income: float = 0.0             # pension/rental, annual, today's dollars
    risk: str = "moderate"
    glide: bool = True                    # de-risk after retirement
    one_offs: dict = field(default_factory=dict)  # {age: amount} e.g. {45: -60000} house down payment


def retirement_monte_carlo(inp: RetirementInputs, n_sims: int = 5000, seed: int = 11) -> dict:
    mu, sd = RISK_PROFILES[inp.risk]
    years = inp.end_age - inp.current_age
    rng = np.random.default_rng(seed)
    bal = np.full(n_sims, float(inp.current_balance))
    at_retire = None
    depleted_age = np.full(n_sims, np.nan)
    trajectory = []
    for y in range(years):
        age = inp.current_age + y
        retired = age >= inp.retirement_age
        m, s = (mu - 0.01, sd * 0.7) if (retired and inp.glide) else (mu, sd)
        r = rng.normal(m, s, n_sims)
        if not retired:
            bal += inp.annual_contribution * (1 + inp.contribution_growth) ** y
        else:
            income = inp.other_income + (inp.social_security if age >= inp.ss_start_age else 0)
            bal -= max(inp.retirement_spending - income, 0)
        bal += inp.one_offs.get(age, 0)
        bal = np.where(bal > 0, bal * (1 + r), bal)
        newly = (bal <= 0) & np.isnan(depleted_age)
        depleted_age[newly] = age
        bal = np.maximum(bal, 0)
        if age + 1 == inp.retirement_age:
            at_retire = bal.copy()
        trajectory.append((age + 1, *np.percentile(bal, [10, 50, 90])))
    if at_retire is None:
        at_retire = np.full(n_sims, float(inp.current_balance))
    success = float(np.mean(np.isnan(depleted_age)))
    traj = pd.DataFrame(trajectory, columns=["age", "p10", "p50", "p90"]).round(0)
    return {
        "success_probability": round(success, 3),
        "balance_at_retirement": {k: round(float(np.percentile(at_retire, q)), 0) for k, q in
                                  (("p10", 10), ("p50", 50), ("p90", 90))},
        "median_depletion_age_if_failed": (float(np.nanmedian(depleted_age)) if np.isfinite(depleted_age).any() else None),
        "assumptions": {"real_return_mean": mu, "real_return_sd": sd, "sims": n_sims, **inp.__dict__},
        "trajectory": traj,
    }


def required_contribution(inp: RetirementInputs, target_success: float = 0.85) -> float:
    """Binary search the annual contribution that reaches the target success probability."""
    lo, hi = 0.0, 150000.0
    for _ in range(18):
        mid = (lo + hi) / 2
        test = RetirementInputs(**{**inp.__dict__, "annual_contribution": mid})
        if retirement_monte_carlo(test, n_sims=1500)["success_probability"] >= target_success:
            hi = mid
        else:
            lo = mid
    return round(hi, -1)


def goal_timeline(current: float, target: float, monthly: float, annual_yield: float = 0.035) -> dict:
    """Months to reach a savings target with monthly deposits earning a (nominal HYSA) yield."""
    if current >= target:
        return {"months": 0, "date": date.today().isoformat()}
    if monthly <= 0 and annual_yield <= 0:
        return {"months": None, "date": None}
    r = annual_yield / 12
    bal, m = current, 0
    while bal < target and m < 600:
        bal = bal * (1 + r) + monthly
        m += 1
    if m >= 600:
        return {"months": None, "date": None}
    return {"months": m, "date": (pd.Period(date.today(), "M") + m).strftime("%Y-%m")}
