"""Local stdio MCP server: gives Claude Code read-only access to the finance DB + the scenario engine.

Safety:
- DB opened with SQLite `mode=ro` AND an authorizer that rejects anything but reads.
- No network access from here; nothing leaves the machine except the tool results Claude asks for.
- Scenario tools compute with deterministic code; Claude interprets, never does the arithmetic.
"""
from __future__ import annotations

import json
import sqlite3
from contextlib import contextmanager
import sys
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import pandas as pd
import yaml
from mcp.server.mcpserver import MCPServer

from finance import advisor, db, planning, problems, tax
from finance.analytics import core as A
from finance.forecast import core as F
from finance.scenarios import core as S

mcp = MCPServer("personal-finance", instructions="Read-only access to the user's local personal finance database plus deterministic planning calculators. Call financial_snapshot first.")

_ALLOWED = {sqlite3.SQLITE_SELECT, sqlite3.SQLITE_READ, sqlite3.SQLITE_FUNCTION, sqlite3.SQLITE_RECURSIVE}


_READ_PRAGMAS = {"database_list", "table_info", "table_xinfo", "index_list"}


def _authorizer(action, arg1=None, arg2=None, *_):
    if action in _ALLOWED:
        return sqlite3.SQLITE_OK
    # introspection pragmas only, and only when reading (arg2 is the value being set)
    if action == sqlite3.SQLITE_PRAGMA and arg1 in _READ_PRAGMAS and arg2 is None:
        return sqlite3.SQLITE_OK
    return sqlite3.SQLITE_DENY


@contextmanager
def _conn():
    conn = db.connect(readonly=True)
    conn.set_authorizer(_authorizer)
    try:
        yield conn
    finally:
        conn.close()


def _out(obj) -> str:
    if isinstance(obj, pd.DataFrame):
        return obj.to_json(orient="records", date_format="iso")
    return json.dumps(obj, default=str)


def _cfg(name: str):
    p = db.ROOT / "config" / name
    return yaml.safe_load(p.read_text(encoding="utf-8")) if p.exists() else None


@mcp.tool()
def financial_snapshot() -> str:
    """START HERE for any advice question. Net worth, every account balance, liquid cash, emergency-fund
    coverage, typical monthly income/spending (last 6 complete months), goals, and the user's planning profile."""
    with _conn() as c:
        snap = A.accounts_snapshot(c)
        nw = A.net_worth_summary(c)
        goals = _cfg("goals.yaml") or []
        return _out({
            "as_of": date.today().isoformat(),
            "net_worth": nw,
            "accounts": snap[["name", "institution", "type", "balance", "balance_date"]].to_dict("records") if not snap.empty else [],
            "baseline_month": A.baseline(c),
            "emergency_fund": A.emergency_fund_months(c),
            "goals": goals,
            "profile": F.profile(),
            "budget": A.load_budget(),
        })


@mcp.tool()
def schema() -> str:
    """Tables/views and columns, for writing query_sql. Money columns are *_cents (integers)."""
    with _conn() as c:
        rows = c.execute("SELECT name, sql FROM sqlite_master WHERE type IN ('table','view') AND name NOT LIKE 'sqlite_%'").fetchall()
        return "\n\n".join(f"-- {r['name']}\n{r['sql']}" for r in rows)


@mcp.tool()
def query_sql(sql: str, limit: int = 500) -> str:
    """Run a read-only SELECT. Amounts are integer cents (negative = money out). Use v_cashflow for spending
    analysis (already excludes transfers/pending/hidden). Returns up to `limit` rows as JSON."""
    with _conn() as c:
        try:
            df = pd.read_sql_query(sql, c)
        except Exception as e:  # authorizer denials surface here
            return json.dumps({"error": str(e)})
        return _out({"rows": len(df), "truncated": len(df) > limit, "data": json.loads(df.head(limit).to_json(orient="records"))})


@mcp.tool()
def cashflow(months: int = 12) -> str:
    """Monthly income, spending, net and savings rate."""
    with _conn() as c:
        return _out(A.monthly_cashflow(c, months))


@mcp.tool()
def spending_by_category(start_date: str, end_date: str) -> str:
    """Spending per category between two ISO dates (inclusive)."""
    with _conn() as c:
        return _out(A.spending_by_category(c, start_date, end_date))


@mcp.tool()
def category_trends(months: int = 12) -> str:
    """Category x month spending matrix."""
    with _conn() as c:
        return A.category_monthly(c, months).to_json(orient="index")


@mcp.tool()
def budget_status(category: str | None = None, month: str | None = None) -> str:
    """How much is left in a budget. category is matched loosely ("grocery" -> Groceries); omit it for the whole
    month. Returns budget, rollover, spent, remaining, per-day allowance for the rest of the month, 6-month
    average and this month's transactions in that category. Use for "how much is left for X?"."""
    with _conn() as c:
        return _out(advisor.budget_status(c, category, month))


@mcp.tool()
def problem_areas() -> str:
    """What is threatening the budget plan, ranked by $/month: recurring bills over their budget or without one,
    price changes, bills that stopped (cancelled, or paid from an unlinked account), subscriptions, budget lines
    with nothing to pay, spending habits the plan needs to change (typical month vs budget, this month's pace),
    seasonal bills without rollover, rollover pots in the red, planned items due soon. Use for "what's hurting my
    budget?" / "where can I save?"."""
    with _conn() as c:
        return _out(problems.problem_areas(c))


@mcp.tool()
def can_i_afford(amount: float, date: str | None = None, category: str | None = None, label: str = "purchase") -> str:
    """Will a one-off purchase keep me cash-positive? amount in dollars (positive), date YYYY-MM-DD (default today),
    optional budget category. Returns verdict (yes / yes_with_caveats / tight / no), plain reasons and cautions,
    the category budget after, 30-day safe-to-spend, day-by-day checking low point, and 2-year forecast impact on
    both bases including planned expenses it would put at risk. Use for "can I afford / should I buy X?"."""
    with _conn() as c:
        return _out(advisor.can_i_afford(c, amount, date, category, label))


@mcp.tool()
def budget_vs_actual(month: str | None = None) -> str:
    """Budget, rollover, actual and remaining per category for YYYY-MM (default: this month). `pace` > 1 means
    spending faster than the month is elapsing."""
    with _conn() as c:
        return _out(A.budget_vs_actual(c, month))


@mcp.tool()
def recurring_and_subscriptions() -> str:
    """Detected recurring income/bills/subscriptions with frequency, typical amount and next expected date."""
    with _conn() as c:
        r = A.detect_recurring(c)
        return _out(r.drop(columns=["tx_ids"]) if not r.empty else r)


@mcp.tool()
def anomalies(days: int = 45) -> str:
    """Unusually large or unfamiliar recent expenses."""
    with _conn() as c:
        return _out(A.anomalies(c, days))


@mcp.tool()
def net_worth_history(start_date: str | None = None) -> str:
    """Monthly net worth, assets and liabilities."""
    with _conn() as c:
        return _out(A.net_worth_history(c, start_date))


@mcp.tool()
def plan_forecast(months: int = 24, basis: str = "12m", what_if_json: str = "[]") -> str:
    """PRIMARY forecast. Month-by-month cash built from: detected paychecks and bills on their real dates,
    everyday spending, an irregular-cost reserve, and the user's planned big expenses (sinking funds).
    basis: '12m' (conservative, matches last 12 months incl. lumpy months), 'recent' (last 4 months), or
    'budget' (spend exactly config/budget.yaml + investing; bills on their dates). Show 'budget' vs '12m' to
    contrast the plan with the track record.
    what_if_json: [{"date": "YYYY-MM-DD", "amount": -5000, "label": "..."}] to test a purchase.
    Present both bases when they disagree; windfalls (gifts, refunds) are excluded from income."""
    with _conn() as c:
        r = planning.forecast(c, months, json.loads(what_if_json or "[]"), basis=basis)
        r["monthly"] = r["monthly"].to_dict("records")
        r["planned_flows"] = r["planned_flows"].to_dict("records")
        return _out(r)


@mcp.tool()
def planned_expenses_and_sinking_funds(basis: str = "12m") -> str:
    """The user's planned large expenses with monthly set-aside needed, bad-case cash in the month each lands,
    status (on track / tight / at risk), and whether all set-asides fit the typical surplus. To add one,
    run `python -m finance plan-add` (ask the user first)."""
    with _conn() as c:
        return _out(planning.sinking_funds(c, basis))


@mcp.tool()
def safe_to_spend_and_upcoming_bills(days: int = 30) -> str:
    """Checking balance, bills due before next paycheck, safe-to-spend until payday, and the bill calendar."""
    with _conn() as c:
        return _out({"safe_to_spend": planning.safe_to_spend(c),
                     "upcoming": planning.upcoming_bills(c, days).to_dict("records")})


@mcp.tool()
def spending_profile(basis: str = "12m") -> str:
    """How spending splits into everyday vs irregular, extra pay (bonuses), and one-off windfalls in the last 12 months."""
    with _conn() as c:
        return _out(planning.spending_profile(c, basis))


@mcp.tool()
def cash_forecast(months: int = 24, events_json: str = "[]", monthly_net_override: float | None = None) -> str:
    """(Legacy, simple average-based) liquid-cash projection; prefer plan_forecast. events_json: list of
    {"month": months_from_now, "amount": +in/-out dollars, "label": str, "recurring_months": int}."""
    events = [F.Event(**e) for e in json.loads(events_json or "[]")]
    with _conn() as c:
        return _out(F.cash_forecast(c, months, events, monthly_net_override=monthly_net_override))


@mcp.tool()
def scenario_big_purchase(price: float, down_payment: float | None = None, loan_rate: float = 0.0,
                          loan_years: float = 0.0, monthly_running_cost: float = 0.0, months_from_now: int = 0,
                          label: str = "purchase") -> str:
    """Can I afford X? Cash (default) or financed. monthly_running_cost = insurance/maintenance/etc. that comes
    with it. Returns reserve impact, cash-flow change, 24-month cash forecast and RED/AMBER/GREEN flags."""
    with _conn() as c:
        return _out(S.big_purchase(c, price, down_payment, loan_rate, loan_years, monthly_running_cost, months_from_now, label))


@mcp.tool()
def scenario_job_change(current_json: str, offer_json: str, move_to_state: str | None = None) -> str:
    """Compare two compensation packages after tax. Each JSON object may include: salary, bonus, k401_pct (employee
    contribution as fraction), match_pct (e.g. 0.5 = 50% match), match_cap_pct (fraction of salary matched),
    health_premium_annual (employee pre-tax cost), hsa_employer, other_benefits_annual, commute_cost_annual,
    commute_hours_week, equity_annual, pto_days, vesting_months_lost. Uses config/tax_2026.yaml."""
    with _conn() as c:
        return _out(S.job_change(c, json.loads(current_json), json.loads(offer_json), move_state=move_to_state))


@mcp.tool()
def scenario_house(price: float, down_pct: float = 0.20, rate: float = 0.065, years: int = 30,
                   property_tax_rate: float = 0.0085, insurance_annual: float = 1800, hoa_monthly: float = 0,
                   gross_income_annual: float | None = None, savings_balance: float | None = None,
                   monthly_saving: float | None = None) -> str:
    """Full monthly cost (PITI + PMI + maintenance), cash to close, DTI, and how long until the down payment
    is saved at the current savings rate."""
    with _conn() as c:
        return _out(S.house_purchase(c, price, down_pct, rate, years, property_tax_rate, insurance_annual, hoa_monthly,
                                     gross_income_annual=gross_income_annual, savings_balance=savings_balance,
                                     monthly_saving=monthly_saving))


@mcp.tool()
def max_affordable_house(rate: float = 0.065, down_pct: float = 0.20, max_share_of_take_home: float = 0.30) -> str:
    """Highest price where all-in housing stays under a share of current take-home pay."""
    with _conn() as c:
        return _out(S.max_affordable_house(c, rate, down_pct, max_share_of_take_home))


@mcp.tool()
def scenario_retirement(annual_contribution: float | None = None, retirement_spending: float | None = None,
                        retirement_age: int | None = None, social_security: float = 0.0, risk: str | None = None) -> str:
    """Monte Carlo retirement check in today's dollars (5,000 paths). risk: conservative|moderate|aggressive.
    Returns success probability, balance percentiles, and the contribution needed for 85% success."""
    with _conn() as c:
        return _out(S.retirement_check(c, annual_contribution, retirement_spending, retirement_age, social_security, risk))


@mcp.tool()
def tax_estimate(gross_wages: float, pretax_401k: float = 0, pretax_other: float = 0,
                 filing: str = "single", state: str | None = None) -> str:
    """Federal + FICA + state estimate for wages (2026 tables). state defaults to config/profile.yaml's state."""
    return _out(tax.estimate(gross_wages, pretax_401k, pretax_other, filing, state or F.profile().get("state")))


@mcp.tool()
def goal_timeline(current: float, target: float, monthly: float, annual_yield: float = 0.035) -> str:
    """Months until a savings goal is reached with monthly deposits."""
    return _out(F.goal_timeline(current, target, monthly, annual_yield))


@mcp.tool()
def itemized_spending(category: str, month: str) -> str:
    """Item-level detail inside one budget category for a month (YYYY-MM), from saved receipts and Amazon orders:
    each item's share of the charge incl. tax, plus how much of the category is itemized. Use for "what did I buy
    in Shopping / at Amazon this month?"."""
    from finance import receipts as RC
    end = pd.Period(month, "M").end_time.date().isoformat()
    with _conn() as c:
        return _out(RC.items_for(c, category, f"{month}-01", end))


@mcp.tool()
def goal_feasibility(goals: list[dict], annual_yield: float = 0.0, seed_from_checking: float = 0.0) -> str:
    """Can the On-budget plan fund dated savings goals? goals: [{"name", "target", "current", "deadline": "YYYY-MM"}].
    Funds earliest deadline first from each month's plan surplus; reports the date each goal is reached and the
    shortfall at each deadline for three cases: plan with average bonuses, base pay only, spending gaps unchanged.
    Use for "can I save $X for Y by Z?" with several goals at once."""
    from finance import goals as G
    with _conn() as c:
        r = G.goal_feasibility(c, goals, annual_yield, seed_from_checking=seed_from_checking)
    for v in r["cases"].values():
        v.pop("path", None)
    return _out(r)


@mcp.tool()
def scenario_kinds() -> str:
    """Kinds of saved what-if scenarios (job_offer, cash_change, ...) with their input fields. Percent fields are
    whole numbers (6 = 6%). Use with preview_scenario; to SAVE one to the app the user runs
    `python -m finance study new <kind> --title ... --inputs file.json` (this server is read-only)."""
    from finance import studies
    return _out(studies.kinds())


@mcp.tool()
def list_scenarios() -> str:
    """Saved what-if scenarios (Scenarios page in the app): id, kind, title, headline."""
    from finance import studies
    with _conn() as c:
        return _out(studies.list_all(c))


@mcp.tool()
def get_scenario(scenario_id: int) -> str:
    """One saved scenario: its inputs, full computed result (metrics, comparison table, forecast) and notes."""
    from finance import studies
    with _conn() as c:
        return _out(studies.get(c, scenario_id))


@mcp.tool()
def preview_scenario(kind: str, inputs_json: str) -> str:
    """Run a what-if scenario without saving it. kind from scenario_kinds(); inputs_json is a JSON object of field
    values, e.g. job_offer: {"cur_salary": 90000, "new_salary": 105000, "new_k401_pct": 6, "new_match_pct": 50,
    "new_match_cap_pct": 6, "start_date": "2027-03-01", "signing_bonus": 5000}."""
    from finance import studies
    with _conn() as c:
        return _out(studies.preview(c, kind, json.loads(inputs_json)))


if __name__ == "__main__":
    mcp.run()
