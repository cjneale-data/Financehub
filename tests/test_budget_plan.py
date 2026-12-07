from datetime import date

import pytest

from finance import budget_plan as BP, db
from finance.analytics import core as A
from test_core import _monthly_life, pd_offset


@pytest.fixture
def life(conn, monkeypatch):
    monkeypatch.setattr(A, "load_budget", lambda: {"expenses": {"Groceries": {"amount": 500}}})
    _monthly_life(conn, months=13, lumpy={4: -240000})  # rent 1500, groceries ~?, one $2,400 car repair
    acct = conn.execute("SELECT id FROM accounts").fetchone()[0]
    today = date.today()
    n = 0
    for m in range(12, 0, -1):  # restaurants + shopping each month, plus investing contributions
        first = (today.replace(day=1) - pd_offset(m)).date()
        visits = [(d, -13000, "BISTRO", "Restaurants & Bars") for d in (3, 11, 24)] +                  [(d, -20000, "STORE MART", "Shopping") for d in (6, 15, 27)] + [(14, -20000, "VANGUARD BUY ACH", "Financial Fees")]
        for day, amt, desc, cat in visits:
            n += 1
            wobble = 1 + ((n * 37) % 9 - 4) / 8 if cat != "Financial Fees" else 1
            db.insert_transaction(conn, account_id=acct, date=first.replace(day=day).isoformat(), amount_cents=int(amt * wobble),
                                  raw_description=desc, category=cat, category_source="manual", source="file", external_id=f"x{n}")
    return conn


def test_types_and_saving_split(life):
    spend, saving = BP.history(life)
    assert "Financial Fees" not in spend.index          # brokerage contributions are saving, not spending
    assert saving.mean() == pytest.approx(200, abs=1)
    st = BP.classify(life, spend)
    assert st.loc["Rent", "type"] == "fixed"
    assert st.loc["Auto Maintenance", "type"] == "set-aside"
    assert st.loc["Restaurants & Bars", "type"] == "flexible"


def test_plan_fits_income_with_margin(life):
    # tight income forces cuts
    p = BP.propose(life, base_income=3600, saving_monthly=200, margin=250)
    lines = p["lines"].set_index("category")
    assert p["total_budget"] + 200 + 250 <= 3600 + 1 or p["shortfall_after_max_trims"] > 0
    assert lines.loc["Rent", "proposed"] == 1500                       # bills untouched
    assert lines.loc["Auto Maintenance", "proposed"] == pytest.approx(200, abs=5)   # 2400/12 set aside
    assert bool(lines.loc["Auto Maintenance", "rollover"])
    # cuts respect caps: restaurants can't drop more than 35% from a typical month
    assert lines.loc["Restaurants & Bars", "proposed"] >= lines.loc["Restaurants & Bars", "typical_month"] * 0.65 - 5


def test_no_cuts_when_income_is_ample(life):
    p = BP.propose(life, base_income=20000, saving_monthly=200, margin=250)
    lines = p["lines"].set_index("category")
    assert p["cut_needed_from_typical"] == 0 and p["meets_target"]
    assert lines.loc["Restaurants & Bars", "proposed"] == pytest.approx(lines.loc["Restaurants & Bars", "typical_month"], abs=5)


def test_overrides_and_exclusions(life):
    rid = life.execute("SELECT id FROM transactions WHERE raw_description='CAR SHOP'").fetchone()[0]
    p = BP.propose(life, base_income=5000, exclude_ids=(rid,), overrides={"Groceries": 700})
    lines = p["lines"].set_index("category")
    assert "Auto Maintenance" not in lines.index
    assert lines.loc["Groceries", "proposed"] == 700
    y = BP.to_budget_yaml(p, keep={"rollover_opening": {"month": "2026-12"}})
    assert y["rollover_opening"] and y["expenses"]["Groceries"]["amount"] == 700
