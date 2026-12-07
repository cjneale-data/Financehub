import pandas as pd
import pytest

from finance import goals as G


def test_required_monthly_no_yield_and_with_yield():
    assert G.required_monthly(0, 1200, 12) == pytest.approx(100)
    assert G.required_monthly(2000, 1000, 12) == 0
    assert G.required_monthly(0, 1200, 12, 0.05) < 100


def _s(vals, start="2027-01"):
    return pd.Series(vals, index=pd.period_range(start, periods=len(vals), freq="M").strftime("%Y-%m"))


def test_allocate_earliest_deadline_first_and_carries_short_months():
    goals = [{"name": "Later", "target": 300, "current": 0, "deadline": "2027-06"},
             {"name": "Soon", "target": 200, "current": 0, "deadline": "2027-02"}]
    r = G.allocate(goals, _s([100, 100, -50, 100, 100, 100]))
    k = {g["name"]: g for g in r["goals"]}
    assert k["Soon"]["reached"] == "2027-02" and k["Soon"]["on_time"]
    # 100+100 to Soon; -50 carried; then 50+100+100 = 250 to Later by June -> 50 short
    assert k["Later"]["reached"] is None and k["Later"]["short_at_deadline"] == pytest.approx(50)


def test_allocate_reports_late_date():
    goals = [{"name": "A", "target": 500, "current": 100, "deadline": "2027-02"}]
    r = G.allocate(goals, _s([100, 100, 100, 100, 100]))
    g = r["goals"][0]
    assert not g["on_time"] and g["reached"] == "2027-04" and g["short_at_deadline"] == pytest.approx(200)


def test_load_goals_normalizes_config(conn, tmp_path):
    p = tmp_path / "goals.yaml"
    p.write_text("- name: A\n  target: 100\n  deadline: 2027-03\n  current: 5\n", encoding="utf-8")
    g = G.load_goals(conn, p)[0]
    assert g["deadline"] == "2027-03" and g["current"] == 5 and g["target"] == 100.0
