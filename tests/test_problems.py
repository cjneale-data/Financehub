from datetime import date

import pytest

from finance import db, problems
from finance.analytics import core as A
from test_core import _monthly_life, pd_offset


def _bill(conn, acct, payee, cat, amounts_by_months_ago, day=12, desc="AUTOPAY"):
    today = date.today()
    for m, amt in amounts_by_months_ago.items():
        d = (today.replace(day=1) - pd_offset(m)).date().replace(day=day)
        db.insert_transaction(conn, account_id=acct, date=d.isoformat(), amount_cents=amt, raw_description=f"{desc} {payee.upper()}",
                              payee=payee, category=cat, category_source="manual", source="file",
                              external_id=f"{payee}{m}")


@pytest.fixture
def life(conn, monkeypatch):
    acct = _monthly_life(conn, months=10)
    _bill(conn, acct, "StreamCo", "Entertainment & Recreation", {m: (-1599 if m > 1 else -2299) for m in range(9, 0, -1)})
    _bill(conn, acct, "GymCo", "Fitness", {m: -2000 for m in range(9, 4, -1)})            # stopped 4 months ago
    _bill(conn, acct, "Monarch", "Financial & Legal Services", {m: -1499 for m in range(9, 0, -1)}, day=14)
    monkeypatch.setattr(A, "load_budget", lambda: {"expenses": {
        "Rent": {"amount": 1400, "variability": "fixed"},            # rent bill is $1,500: over budget
        "Groceries": {"amount": 300, "variability": "flexible"},     # typical ~$600: habit gap
        "Fitness": {"amount": 20, "variability": "fixed"},           # gym stopped: stale
        "Auto Maintenance": {"amount": 50, "variability": "non_monthly", "rollover": True},
    }, "rollover_opening": {"month": date.today().strftime("%Y-%m"), "balances": {"Auto Maintenance": -400}}})
    return conn


def _kinds(r):
    return {i["kind"]: i for i in r["items"]}


def test_finds_each_problem_type(life):
    r = problems.problem_areas(life)
    k = _kinds(r)
    assert k["bill_over_budget"]["category"] == "Rent" and k["bill_over_budget"]["impact_monthly"] == pytest.approx(100, abs=1)
    assert k["habit_gap"]["category"] == "Groceries" and k["habit_gap"]["impact_monthly"] > 200
    assert k["price_increase"]["title"].startswith("StreamCo") and k["price_increase"]["impact_monthly"] == pytest.approx(7, abs=0.1)
    assert k["stale_budget"]["category"] == "Fitness" and k["stale_budget"]["impact_monthly"] == -20
    assert k["bill_missing"]["title"].startswith("GymCo")
    assert k["subscription_replaced"]["title"].startswith("Monarch")
    assert k["negative_rollover"]["category"] == "Auto Maintenance"
    assert k["bill_no_budget"]["category"] in ("Entertainment & Recreation", "Financial & Legal Services")


def test_ranked_by_severity_then_impact(life):
    r = problems.problem_areas(life)
    order = {"crit": 0, "warn": 1, "info": 2, "good": 3}
    keys = [(order[i["severity"]], -abs(i["impact_monthly"])) for i in r["items"]]
    assert keys == sorted(keys)
    assert r["monthly_at_stake"] == pytest.approx(sum(i["impact_monthly"] for i in r["items"] if i["impact_monthly"] > 0), abs=0.01)
