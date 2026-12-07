"""Decision scenarios: big purchase, job change, house purchase, retirement check.

Each returns a dict: inputs, computed figures, rule-based flags, and the assumptions used,
so the advisor (Claude) can explain tradeoffs with real numbers. Results are saved to the
`scenarios` table for later comparison.
"""
from __future__ import annotations

import json
from datetime import date

from finance import db, tax
from finance.analytics import core as A
from finance.forecast import core as F


def _save(conn, kind: str, inputs: dict, outputs: dict) -> dict:
    if conn is not None:
        try:
            conn.execute("INSERT INTO scenarios (kind, inputs, outputs) VALUES (?,?,?)",
                         (kind, json.dumps(inputs, default=str), json.dumps(outputs, default=str)))
            conn.commit()
        except Exception:
            pass  # read-only connection (MCP) - fine
    return outputs


def amortized_payment(principal: float, annual_rate: float, years: float) -> float:
    n = round(years * 12)
    if principal <= 0 or n <= 0:
        return 0.0
    r = annual_rate / 12
    return principal / n if r == 0 else principal * r / (1 - (1 + r) ** -n)


# ---------------- big purchase ----------------

def big_purchase(conn, price: float, down_payment: float | None = None, loan_rate: float = 0.0,
                 loan_years: float = 0.0, monthly_running_cost: float = 0.0, month_offset: int = 0,
                 label: str = "purchase") -> dict:
    """Pay cash (default) or finance. monthly_running_cost: insurance/maintenance/subscription that comes with it."""
    nw = A.net_worth_summary(conn)
    base = A.baseline(conn)
    ef = A.emergency_fund_months(conn)
    cash_out = price if down_payment is None else down_payment
    financed = max(price - cash_out, 0)
    payment = amortized_payment(financed, loan_rate, loan_years) if financed else 0.0
    total_interest = payment * loan_years * 12 - financed if financed else 0.0
    new_monthly_net = base["avg_net"] - payment - monthly_running_cost
    liquid_after = nw["liquid_cash"] - cash_out
    ess = ef["essential_monthly"] or base["avg_expenses"] or 1
    months_after = liquid_after / ess if ess else None

    events = [F.Event(month_offset, -cash_out, label)]
    if payment or monthly_running_cost:
        events.append(F.Event(month_offset + 1, -(payment + monthly_running_cost), f"{label} monthly",
                              recurring_months=int(loan_years * 12) if payment else 999))
    fc = F.cash_forecast(conn, months=24, events=events)

    flags = []
    if months_after is not None and months_after < 3:
        flags.append(f"RED: leaves {months_after:.1f} months of essential expenses in cash (want >= 3, ideally 6).")
    elif months_after is not None and months_after < 6:
        flags.append(f"AMBER: leaves {months_after:.1f} months of essential expenses in cash (target 6).")
    if new_monthly_net < 0:
        flags.append(f"RED: monthly cash flow turns negative ({new_monthly_net:,.0f}/mo).")
    if base["avg_income"] and (payment + monthly_running_cost) / base["avg_income"] > 0.10:
        flags.append("AMBER: new monthly cost exceeds 10% of take-home pay.")
    if financed and loan_rate > 0.07:
        flags.append(f"AMBER: {loan_rate:.1%} financing costs ${total_interest:,.0f} in interest - consider saving up instead.")
    if fc["p10"].min() < 0:
        flags.append("RED: in a bad-case month (p10) your cash goes below zero within 24 months.")
    months_to_save = (cash_out - max(nw["liquid_cash"] - 6 * ess, 0)) / base["avg_net"] if base["avg_net"] > 0 else None

    out = {
        "label": label, "price": price, "cash_out_now": cash_out, "financed": financed,
        "monthly_payment": round(payment, 2), "total_interest": round(total_interest, 2),
        "monthly_running_cost": monthly_running_cost,
        "liquid_cash_before": nw["liquid_cash"], "liquid_cash_after": round(liquid_after, 2),
        "emergency_months_before": ef["months_covered"], "emergency_months_after": round(months_after, 1) if months_after else None,
        "monthly_net_before": base["avg_net"], "monthly_net_after": round(new_monthly_net, 2),
        "months_to_save_without_touching_6mo_reserve": round(max(months_to_save, 0), 1) if months_to_save is not None else None,
        "cash_forecast_min_p10": float(fc["p10"].min()), "cash_forecast_end_p50": float(fc["p50"].iloc[-1]),
        "flags": flags or ["GREEN: affordable without breaching the 6-month reserve or cash flow."],
        "baseline_used": {k: base[k] for k in ("period", "avg_income", "avg_expenses", "avg_net", "months_of_data") if k in base},
    }
    inputs = {"price": price, "down_payment": down_payment, "loan_rate": loan_rate, "loan_years": loan_years,
              "monthly_running_cost": monthly_running_cost, "label": label}
    return _save(conn, "big_purchase", inputs, out)


# ---------------- job change ----------------

def _comp_value(c: dict, filing: str, state: str) -> dict:
    """c: salary, bonus, k401_pct (employee), match_pct, match_cap_pct, health_premium_annual (pretax),
    hsa_employer, other_benefits_annual, commute_cost_annual, commute_hours_week, equity_annual, pto_days."""
    salary = c.get("salary", 0)
    bonus = c.get("bonus", 0)
    gross = salary + bonus
    k_emp = salary * c.get("k401_pct", 0)
    lim = tax.params()["limits"]["k401_employee"]
    k_emp = min(k_emp, lim)
    match = salary * min(c.get("k401_pct", 0), c.get("match_cap_pct", 0)) * c.get("match_pct", 0)
    t = tax.estimate(gross, pretax_401k=k_emp, pretax_other=c.get("health_premium_annual", 0), filing=filing, state=state)
    cash = t["take_home"] - c.get("commute_cost_annual", 0)
    equity_after_tax = c.get("equity_annual", 0) * (1 - t["marginal_federal"] - t["marginal_state"] - 0.0145)
    total_value = cash + k_emp + match + c.get("hsa_employer", 0) + c.get("other_benefits_annual", 0) + equity_after_tax
    hours = 52 * (40 + c.get("commute_hours_week", 0)) - 8 * c.get("pto_days", 15)
    return {"gross": gross, "take_home_after_commute": round(cash, 2), "take_home_monthly": round(cash / 12, 2),
            "retirement_contrib_total": round(k_emp + match, 2), "employer_match": round(match, 2),
            "equity_after_tax": round(equity_after_tax, 2), "total_annual_value": round(total_value, 2),
            "effective_hourly_value": round(total_value / hours, 2) if hours > 0 else None, "tax": t}


def job_change(conn, current: dict, offer: dict, filing: str | None = None, state: str | None = None,
               move_state: str | None = None) -> dict:
    prof = F.profile()
    filing = filing or prof.get("filing_status", "single")
    state = state or prof.get("state")
    cur = _comp_value(current, filing, state)
    new = _comp_value(offer, filing, move_state or state)
    delta_monthly = new["take_home_monthly"] - cur["take_home_monthly"]
    base = A.baseline(conn)
    nw = A.net_worth_summary(conn)
    out = {
        "current": cur, "offer": new,
        "delta": {
            "take_home_annual": round(new["take_home_after_commute"] - cur["take_home_after_commute"], 2),
            "take_home_monthly": round(delta_monthly, 2),
            "retirement_contrib_annual": round(new["retirement_contrib_total"] - cur["retirement_contrib_total"], 2),
            "total_value_annual": round(new["total_annual_value"] - cur["total_annual_value"], 2),
            "effective_hourly": (round(new["effective_hourly_value"] - cur["effective_hourly_value"], 2)
                                 if new["effective_hourly_value"] and cur["effective_hourly_value"] else None),
        },
        "monthly_net_after_switch": round(base["avg_net"] + delta_monthly, 2),
        "notes": [],
    }
    if prof.get("birth_year"):
        age = date.today().year - prof["birth_year"]
        mk = lambda contrib: F.RetirementInputs(
            current_age=age, retirement_age=prof.get("retirement_age", 65), end_age=prof.get("life_expectancy", 92),
            current_balance=nw.get("invested", 0), annual_contribution=contrib,
            retirement_spending=max(base["avg_expenses"] * 12, 1), risk=prof.get("risk_tolerance", "moderate"))
        out["retirement_success"] = {
            "current_job": F.retirement_monte_carlo(mk(cur["retirement_contrib_total"]), n_sims=2000)["success_probability"],
            "offer": F.retirement_monte_carlo(mk(new["retirement_contrib_total"]), n_sims=2000)["success_probability"],
        }
    if offer.get("vesting_months_lost"):
        out["notes"].append(f"Leaving forfeits unvested value over {offer['vesting_months_lost']} months - include it in the decision.")
    if delta_monthly < 0:
        out["notes"].append(f"Take-home drops ${-delta_monthly:,.0f}/mo; current monthly surplus is ${base['avg_net']:,.0f}.")
    return _save(conn, "job_change", {"current": current, "offer": offer}, out)


# ---------------- house ----------------

def house_purchase(conn, price: float, down_pct: float = 0.20, rate: float = 0.065, years: int = 30,
                   property_tax_rate: float = 0.0085, insurance_annual: float = 1800, hoa_monthly: float = 0,
                   closing_pct: float = 0.03, pmi_rate: float = 0.007, maintenance_pct: float = 0.01,
                   gross_income_annual: float | None = None, savings_balance: float | None = None,
                   monthly_saving: float | None = None) -> dict:
    """Defaults: ~0.85% property tax (roughly the US median; set yours), 1% of value/yr maintenance."""
    prof = F.profile()
    nw = A.net_worth_summary(conn)
    base = A.baseline(conn)
    down = price * down_pct
    loan = price - down
    pi = amortized_payment(loan, rate, years)
    taxes = price * property_tax_rate / 12
    ins = insurance_annual / 12
    pmi = loan * pmi_rate / 12 if down_pct < 0.20 else 0
    piti = pi + taxes + ins + hoa_monthly + pmi
    all_in = piti + price * maintenance_pct / 12
    cash_needed = down + price * closing_pct
    gross = gross_income_annual or prof.get("gross_salary")
    dti_front = piti / (gross / 12) if gross else None
    saved = savings_balance if savings_balance is not None else 0
    goal = F.goal_timeline(saved, cash_needed, monthly_saving if monthly_saving is not None else max(base["avg_net"], 0))
    flags = []
    if dti_front is not None:
        flags.append(("GREEN" if dti_front <= 0.28 else "AMBER" if dti_front <= 0.33 else "RED")
                     + f": housing cost is {dti_front:.0%} of gross income (lenders like <= 28%).")
    if base["avg_income"]:
        share = all_in / base["avg_income"]
        flags.append(("GREEN" if share <= 0.30 else "AMBER" if share <= 0.40 else "RED")
                     + f": all-in housing incl. maintenance is {share:.0%} of take-home pay.")
    if down_pct < 0.20:
        flags.append(f"AMBER: PMI adds ${pmi:,.0f}/mo until 20% equity.")
    out = {
        "price": price, "down_payment": round(down, 2), "loan": round(loan, 2), "closing_costs": round(price * closing_pct, 2),
        "cash_needed_at_close": round(cash_needed, 2),
        "monthly": {"principal_interest": round(pi, 2), "property_tax": round(taxes, 2), "insurance": round(ins, 2),
                    "hoa": hoa_monthly, "pmi": round(pmi, 2), "piti": round(piti, 2),
                    "maintenance_reserve": round(price * maintenance_pct / 12, 2), "all_in": round(all_in, 2)},
        "front_end_dti": round(dti_front, 3) if dti_front else None,
        "savings_timeline": {"saved_now": saved, **goal},
        "total_interest_full_term": round(pi * years * 12 - loan, 2),
        "flags": flags,
    }
    return _save(conn, "house", {"price": price, "down_pct": down_pct, "rate": rate}, out)


def max_affordable_house(conn, rate: float = 0.065, down_pct: float = 0.20, max_share_takehome: float = 0.30, **kw) -> dict:
    base = A.baseline(conn)
    lo, hi = 50_000.0, 3_000_000.0
    for _ in range(40):
        mid = (lo + hi) / 2
        r = _house_calc(mid, down_pct, rate, **kw)
        if r <= base["avg_income"] * max_share_takehome:
            lo = mid
        else:
            hi = mid
    return {"max_price": round(lo, -3), "assumes": {"rate": rate, "down_pct": down_pct,
            "all_in_housing_share_of_take_home": max_share_takehome, "take_home_monthly": base["avg_income"]}}


def _house_calc(price, down_pct, rate, years=30, property_tax_rate=0.0085, insurance_annual=1800, hoa_monthly=0,
                pmi_rate=0.007, maintenance_pct=0.01, **_):
    loan = price * (1 - down_pct)
    pmi = loan * pmi_rate / 12 if down_pct < 0.2 else 0
    return (amortized_payment(loan, rate, years) + price * property_tax_rate / 12 + insurance_annual / 12
            + hoa_monthly + pmi + price * maintenance_pct / 12)


# ---------------- retirement check ----------------

def retirement_check(conn, annual_contribution: float | None = None, retirement_spending: float | None = None,
                     retirement_age: int | None = None, social_security: float = 0.0, risk: str | None = None) -> dict:
    prof = F.profile()
    if not prof.get("birth_year"):
        return {"error": "Set birth_year in config/profile.yaml first."}
    nw = A.net_worth_summary(conn)
    base = A.baseline(conn)
    age = date.today().year - prof["birth_year"]
    inp = F.RetirementInputs(
        current_age=age, retirement_age=retirement_age or prof.get("retirement_age", 65),
        end_age=prof.get("life_expectancy", 92), current_balance=nw.get("invested", 0),
        annual_contribution=annual_contribution if annual_contribution is not None else 0.0,
        retirement_spending=retirement_spending or base["avg_expenses"] * 12,
        social_security=social_security, risk=risk or prof.get("risk_tolerance", "moderate"),
    )
    res = F.retirement_monte_carlo(inp)
    res["contribution_for_85pct"] = F.required_contribution(inp, 0.85)
    res["trajectory"] = res["trajectory"].to_dict("records")
    return _save(conn, "retirement", inp.__dict__, res)
