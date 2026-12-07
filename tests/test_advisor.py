from datetime import date, timedelta

import pytest

from finance import advisor, db
from finance.analytics import core as A
from test_core import _monthly_life


@pytest.fixture
def life(conn, monkeypatch):
    monkeypatch.setattr(A, "load_budget", lambda: {"expenses": {"Groceries": {"amount": 900}, "Rent": {"amount": 1500}}})
    _monthly_life(conn)
    return conn


def test_budget_status_fuzzy_category(life):
    s = advisor.budget_status(life, "grocery")
    assert s["category"] == "Groceries" and s["has_budget"]
    assert s["remaining"] == pytest.approx(900 - s["spent"])
    assert s["avg_last_6_months"] > 0
    assert advisor.budget_status(life, "zzzz")["error"]
    whole = advisor.budget_status(life)
    assert whole["total_available"] == pytest.approx(2400)


def test_can_i_afford_small_vs_huge(life):
    small = advisor.can_i_afford(life, 50, category="Groceries")
    assert small["verdict"] in ("yes", "yes_with_caveats")
    assert small["checking"]["lowest_after"] == pytest.approx(small["checking"]["lowest_before"] - 50, abs=0.05)
    huge = advisor.can_i_afford(life, 50_000)
    assert huge["verdict"] == "no" and huge["checking"]["lowest_after"] < 0
    assert any("negative" in c for c in huge["cautions"])


def test_can_i_afford_flags_planned_items(life):
    from finance import planning
    when = (date.today() + timedelta(days=75)).isoformat()
    planning.add_planned(life, "Roof", 8000, when)
    # the roof alone fits; a purchase right before it that eats nearly all the bad-case headroom puts it at risk.
    # Size the purchase from the forecast (the fixture's cash level depends on today's date).
    buy_on = (date.today() + timedelta(days=40)).isoformat()
    probe = advisor.can_i_afford(life, 1, buy_on)["forecast"]
    headroom = min(probe[b]["lowest_bad_case_before"] for b in ("recent", "12m"))
    assert not probe["recent"]["planned_items_put_at_risk"]
    r = advisor.can_i_afford(life, headroom - 500, buy_on)
    hurt = r["forecast"]["recent"]["planned_items_put_at_risk"] + r["forecast"]["12m"]["planned_items_put_at_risk"]
    assert "Roof" in hurt


def test_checking_path_starts_today(life):
    p = advisor._checking_path(life, 10)
    assert p[0][0] == date.today() and len(p) == 11
    assert p[-1][1] < p[0][1] + 6000  # everyday spending pulls it down between paychecks


def test_mcp_tools_work_under_readonly_guard(life, monkeypatch, tmp_path):
    """Every planning tool must run through the MCP server's read-only authorizer (regression: PRAGMA was denied)."""
    import json
    import mcp_server as m
    path = life.execute("PRAGMA database_list").fetchone()[2]
    life.commit()
    monkeypatch.setattr(db, "DB_PATH", type(db.DB_PATH)(path))
    for fn, args in ((m.safe_to_spend_and_upcoming_bills, ()), (m.can_i_afford, (100,)), (m.budget_status, ("groceries",)),
                     (m.plan_forecast, ()), (m.planned_expenses_and_sinking_funds, ()), (m.financial_snapshot, ()),
                     (m.recurring_and_subscriptions, ()), (m.problem_areas, ()), (m.plan_forecast, (24, "budget"))):
        assert json.loads(fn(*args)) is not None, fn.__name__
    # writes stay blocked
    out = m.query_sql("DELETE FROM transactions")
    assert "not authorized" in out.lower() or "error" in out.lower() or "only" in out.lower()
    assert life.execute("SELECT COUNT(*) FROM transactions").fetchone()[0] > 0
