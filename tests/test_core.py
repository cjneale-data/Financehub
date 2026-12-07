from datetime import date, timedelta

import pytest

from finance import categorize, db, tax
from finance.analytics import core as A
from finance.forecast import core as F
from finance.ingest import simplefin
from finance.scenarios import core as S


def test_to_cents():
    assert db.to_cents("1,234.56") == 123456
    assert db.to_cents("(45.00)") == -4500
    assert db.to_cents(0.1 + 0.2) == 30
    assert db.to_cents("-12.345") == -1235


def test_cross_source_dedupe_keeps_genuine_repeats(conn):
    acct = db.ensure_account(conn, "simplefin", "A1", name="Checking")
    # Monarch history: two identical $5 coffees two days apart
    for i, d in enumerate(["2026-11-01", "2026-11-03"]):
        db.insert_transaction(conn, account_id=acct, date=d, amount_cents=-500, raw_description="COFFEE",
                              category="Coffee Shops", category_source="monarch", source="monarch", external_id=f"m{i}")
    # SimpleFIN sees the same two plus a third
    r = [db.insert_transaction(conn, account_id=acct, date=d, amount_cents=-500, raw_description="SQ *COFFEE 1234",
                               source="simplefin", external_id=f"s{i}")
         for i, d in enumerate(["2026-11-01", "2026-11-03", "2026-11-05"])]
    assert r == ["duplicate", "duplicate", "inserted"]
    assert conn.execute("SELECT COUNT(*) FROM transactions").fetchone()[0] == 3
    # re-sync is idempotent
    assert db.insert_transaction(conn, account_id=acct, date="2026-11-01", amount_cents=-500, raw_description="x",
                                 source="simplefin", external_id="s0") == "duplicate"


def test_monarch_category_flows_onto_live_row(conn):
    acct = db.ensure_account(conn, "simplefin", "A1", name="Checking")
    db.insert_transaction(conn, account_id=acct, date="2026-11-10", amount_cents=-2599, raw_description="AMZN MKTP",
                          source="simplefin", external_id="s1")
    db.insert_transaction(conn, account_id=acct, date="2026-11-11", amount_cents=-2599, raw_description="Amazon",
                          payee="Amazon", category="Shopping", category_source="monarch", source="monarch", external_id="m1")
    row = conn.execute("SELECT category, category_source FROM transactions").fetchone()
    assert tuple(row) == ("Shopping", "monarch")


def test_merge_accounts(conn):
    m = db.ensure_account(conn, "monarch", "WF Checking", id="monarch:WF Checking", name="WF Checking")
    s = db.ensure_account(conn, "simplefin", "X", name="Checking")
    db.insert_transaction(conn, account_id=m, date="2025-01-05", amount_cents=-1000, raw_description="old",
                          category="Groceries", category_source="monarch", source="monarch", external_id="m1")
    db.insert_transaction(conn, account_id=m, date="2026-11-05", amount_cents=-700, raw_description="overlap",
                          category="Gas", category_source="monarch", source="monarch", external_id="m2")
    db.insert_transaction(conn, account_id=s, date="2026-11-06", amount_cents=-700, raw_description="SHELL 123",
                          source="simplefin", external_id="s1")
    stats = db.merge_accounts(conn, m, s)
    assert stats == {"moved": 1, "deduped": 1}
    rows = conn.execute("SELECT account_id, category, source FROM transactions ORDER BY date").fetchall()
    assert [tuple(r) for r in rows] == [(s, "Groceries", "monarch"), (s, "Gas", "simplefin")]
    assert conn.execute("SELECT COUNT(*) FROM accounts").fetchone()[0] == 1


def test_simplefin_ingest_payload(conn):
    ts = int((date.today() - timedelta(days=2)).strftime("%s")) if False else 1764460800  # 2025-11-30
    payload = {"errors": [], "accounts": [
        {"org": {"name": "Example Bank"}, "id": "ACT-1", "name": "Everyday Checking", "currency": "USD",
         "balance": "2500.10", "balance-date": ts,
         "transactions": [{"id": "T1", "posted": ts, "amount": "-42.10", "description": "CORNER GROCER #123"},
                          {"id": "T2", "posted": 0, "amount": "-9.99", "description": "NETFLIX", "pending": True,
                           "transacted_at": ts}]},
        {"org": {"name": "Example Bank"}, "id": "ACT-2", "name": "Rewards Visa Card", "currency": "USD",
         "balance": "-250.00", "balance-date": ts, "transactions": []},
    ]}
    s = simplefin.ingest(conn, payload)
    assert s["inserted"] == 2
    types = dict(conn.execute("SELECT name, type FROM accounts").fetchall())
    assert types == {"Everyday Checking": "depository", "Rewards Visa Card": "credit"}
    # pending rows are replaced, not duplicated, on the next sync
    simplefin.ingest(conn, payload)
    assert conn.execute("SELECT COUNT(*) FROM transactions").fetchone()[0] == 2


def test_rules_and_transfers(conn, tmp_path, monkeypatch):
    rules = tmp_path / "rules.yaml"
    rules.write_text("- match: corner grocer\n  category: Groceries\n")
    monkeypatch.setattr(categorize, "RULES", rules)
    chk = db.ensure_account(conn, "file", "chk", name="Checking")
    cc = db.ensure_account(conn, "file", "cc", name="Card", type="credit", is_asset=0)
    today = date.today().isoformat()
    db.insert_transaction(conn, account_id=chk, date=today, amount_cents=-4210, raw_description="CORNER GROCER #9", source="file", external_id="1")
    db.insert_transaction(conn, account_id=chk, date=today, amount_cents=-50000, raw_description="CARD PMT", source="file", external_id="2")
    db.insert_transaction(conn, account_id=cc, date=today, amount_cents=50000, raw_description="THANK YOU", source="file", external_id="3")
    st = categorize.apply_rules(conn)
    assert st["rule"] == 1 and st["transfers"] == 1
    assert conn.execute("SELECT COUNT(*) FROM v_cashflow").fetchone()[0] == 1


def test_tax_federal_hand_check():
    t = tax.estimate(100000, pretax_401k=6000, state="NC")
    assert t["federal"] == pytest.approx(11850.0)
    assert t["social_security"] == pytest.approx(6200.0)
    assert t["state"] == pytest.approx((100000 - 6000 - 12750) * 0.0399, abs=0.01)



def test_tax_no_state_by_default():
    assert tax.estimate(100000)["state"] == 0.0

def test_amortization():
    assert S.amortized_payment(300000, 0.065, 30) == pytest.approx(1896.20, abs=0.01)
    assert S.amortized_payment(12000, 0, 1) == pytest.approx(1000)


def test_goal_timeline():
    assert F.goal_timeline(0, 1200, 100, annual_yield=0)["months"] == 12


def test_retirement_mc_monotonic():
    base = dict(current_age=35, retirement_age=65, current_balance=20000, retirement_spending=50000)
    low = F.retirement_monte_carlo(F.RetirementInputs(**base, annual_contribution=5000), n_sims=1500)
    high = F.retirement_monte_carlo(F.RetirementInputs(**base, annual_contribution=30000), n_sims=1500)
    assert high["success_probability"] > low["success_probability"]


def _seed_history(conn):
    chk = db.ensure_account(conn, "file", "chk", name="Checking")
    first = date.today().replace(day=1)
    for m in range(1, 8):
        d = (first - timedelta(days=30 * m)).replace(day=5)
        db.insert_transaction(conn, account_id=chk, date=d.isoformat(), amount_cents=600000, raw_description="PAYROLL",
                              category="Paychecks", category_source="manual", source="file", external_id=f"p{m}")
        db.insert_transaction(conn, account_id=chk, date=d.isoformat(), amount_cents=-400000, raw_description="LIVING",
                              category="Groceries", category_source="manual", source="file", external_id=f"e{m}")
    db.upsert_balance(conn, chk, date.today().isoformat(), 2400000, "file")
    return chk


def test_baseline_and_big_purchase(conn):
    _seed_history(conn)
    b = A.baseline(conn)
    assert b["avg_income"] == 6000 and b["avg_expenses"] == 4000 and b["avg_net"] == 2000
    r = S.big_purchase(conn, 20000)
    assert r["liquid_cash_after"] == 4000
    assert any(f.startswith("RED") for f in r["flags"])  # 1 month of essentials left
    assert S.big_purchase(conn, 1000)["flags"][0].startswith("AMBER")   # 23k / 4k = 5.8 months
    s = S.big_purchase(conn, 0, monthly_running_cost=100)
    assert s["flags"][0].startswith("GREEN") and s["monthly_net_after"] == 1900


def test_readonly_authorizer(conn, tmp_path, monkeypatch):
    import mcp_server
    _seed_history(conn); conn.commit()
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "t.db")
    import json
    assert "error" in json.loads(mcp_server.query_sql("DELETE FROM transactions"))
    assert "error" in json.loads(mcp_server.query_sql("UPDATE accounts SET name='x'"))
    assert json.loads(mcp_server.query_sql("SELECT COUNT(*) n FROM transactions"))["data"][0]["n"] == 14
    snap = json.loads(mcp_server.financial_snapshot())
    assert snap["net_worth"]["liquid_cash"] == 24000


def test_manual_ownership_share(conn, tmp_path, monkeypatch):
    from finance.ingest import manual
    y = tmp_path / "m.yaml"
    y.write_text("""assets:
- {id: 'manual:h2', name: Second home, type: property, value: 300000, ownership: 0.5, as_of: '2026-12-01'}
liabilities:
- {id: 'manual:m2', name: Mortgage 2, type: mortgage, balance: 180000, ownership: 0.5, as_of: '2026-12-01'}
""")
    monkeypatch.setattr(manual, "PATH", y)
    manual.load(conn)
    nw = A.net_worth_summary(conn)
    assert nw["by_type"] == {"property": 150000.0, "mortgage": -90000.0}
    assert nw["real_estate_equity"] == 60000.0
    y.write_text(y.read_text().replace("ownership: 0.5", "ownership: 1.5", 1))
    with pytest.raises(ValueError):
        manual.load(conn)


# ---------------- planning / day-to-day ----------------

def _monthly_life(conn, months=13, pay=300000, rent=-150000, groceries=-80000, lumpy=None):
    """Biweekly-ish pay, monthly rent, weekly groceries. lumpy: {months_ago: -amount_cents}."""
    from finance import planning  # noqa
    chk = db.ensure_account(conn, "file", "chk", name="Checking")
    today = date.today()
    n = 0
    for m in range(months, 0, -1):
        first = (today.replace(day=1) - pd_offset(m)).date()
        for day, amt, desc, cat in ((1, pay, "ACME PAYROLL", "Paychecks"), (15, pay, "ACME PAYROLL", "Paychecks"),
                                    (3, rent, "LANDLORD RENT", "Rent")):
            n += 1
            db.insert_transaction(conn, account_id=chk, date=first.replace(day=day).isoformat(), amount_cents=amt,
                                  raw_description=desc, payee=desc.title(), category=cat, category_source="manual",
                                  source="file", external_id=f"r{n}")
        for d in (7, 14, 21, 28):
            n += 1
            db.insert_transaction(conn, account_id=chk, date=first.replace(day=d).isoformat(), amount_cents=-(3000 + (n * 7919) % 24000),
                                  raw_description=f"STORE {n}", category="Groceries", category_source="manual",
                                  source="file", external_id=f"g{n}")
        if lumpy and m in lumpy:
            n += 1
            db.insert_transaction(conn, account_id=chk, date=first.replace(day=10).isoformat(), amount_cents=lumpy[m],
                                  raw_description="CAR SHOP", category="Auto Maintenance", category_source="manual",
                                  source="file", external_id=f"l{n}")
    db.upsert_balance(conn, chk, today.isoformat(), 500000, "file")
    return chk


def pd_offset(m):
    import pandas as pd
    return pd.DateOffset(months=m)


def test_forecast_reproduces_history(conn):
    from finance import planning
    _monthly_life(conn, lumpy={3: -240000})   # one $2,400 repair in 12 months = $200/mo irregular
    prof = planning.spending_profile(conn)
    hist_mean = sum(prof["non_bill_by_month"].values()) / len(prof["non_bill_by_month"])
    # everyday + irregular must reproduce the real 12-month average (the $2,400 repair included)
    assert prof["everyday_monthly"] + prof["irregular_monthly"] == pytest.approx(hist_mean, abs=1)
    assert prof["irregular_monthly"] > 0
    f = planning.forecast(conn, 12)
    s = f["summary"]
    assert s["monthly_bills"] == pytest.approx(1500, abs=1)            # rent detected as a bill
    # pay 2x3000 (detected biweekly ~= 6500/mo) minus rent, groceries (~800), irregular (200)
    assert 3500 < s["monthly_surplus_before_plans"] < 4600
    recent = planning.forecast(conn, 12, basis="recent")["summary"]
    assert recent["irregular_monthly"] == 0


def test_sinking_fund_and_safe_to_spend(conn):
    from datetime import date as d_
    from finance import planning
    _monthly_life(conn)
    import pandas as pd
    target = (pd.Timestamp(d_.today()) + pd.DateOffset(months=10)).date().isoformat()
    planning.add_planned(conn, "Roof", 12000, target, saved=2000)
    sf = planning.sinking_funds(conn)
    item = sf["items"][0]
    assert item["remaining"] == 10000 and item["months_left"] == 10 and item["monthly_set_aside"] == 1000
    assert sf["flags"][0].startswith("GREEN")
    sts = planning.safe_to_spend(conn)
    assert sts["sinking_fund_set_aside"] == pytest.approx(1000, abs=1)
    # forecast includes the roof as an outflow in its month
    m = planning.forecast(conn, 12)["monthly"]
    assert m.loc[m.month == target[:7], "planned"].iloc[0] == -12000


def test_split_and_review(conn):
    acct = db.ensure_account(conn, "simplefin", "A", name="Checking")
    db.insert_transaction(conn, account_id=acct, date="2026-11-02", amount_cents=-10000, raw_description="TARGET",
                          source="simplefin", external_id="t1")
    tid = conn.execute("SELECT id, reviewed FROM transactions").fetchone()
    assert tid["reviewed"] == 0                      # bank rows land in the review queue
    with pytest.raises(ValueError):
        db.split_transaction(conn, tid["id"], [(-60, "Groceries", None), (-30, "Shopping", None)])
    db.split_transaction(conn, tid["id"], [(-60, "Groceries", None), (-40, "Shopping", None)])
    rows = conn.execute("SELECT category, amount_cents FROM v_cashflow ORDER BY amount_cents").fetchall()
    assert [tuple(r) for r in rows] == [("Groceries", -6000), ("Shopping", -4000)]
    # re-sync of the parent doesn't resurrect it
    db.insert_transaction(conn, account_id=acct, date="2026-11-02", amount_cents=-10000, raw_description="TARGET",
                          source="simplefin", external_id="t1")
    assert conn.execute("SELECT COUNT(*) FROM v_cashflow").fetchone()[0] == 2


def test_recurring_merges_merchant_name_variants(conn):
    acct = db.ensure_account(conn, "file", "c", name="Checking")
    from datetime import timedelta
    today = date.today()
    for i in range(6):
        d = (today - timedelta(days=30 * (i + 1))).isoformat()
        payee = "Acme" if i % 2 else "Acme Mtge Payment"
        db.insert_transaction(conn, account_id=acct, date=d, amount_cents=-185000, raw_description="ACME MTGE",
                              payee=payee, category="Mortgage", category_source="manual", source="file", external_id=f"m{i}")
    rec = A.detect_recurring(conn)
    assert len(rec) == 1 and rec.iloc[0].frequency == "monthly"


def test_rollover_opening_balance(conn, tmp_path, monkeypatch):
    import yaml
    bud = {"expenses": {"Electronics": {"amount": 250, "variability": "non_monthly", "rollover": True}},
           "rollover_opening": {"month": "2026-12", "balances": {"Electronics": 1500.0}}}
    monkeypatch.setattr(A, "load_budget", lambda: bud)
    acct = db.ensure_account(conn, "file", "c", name="Checking")
    db.insert_transaction(conn, account_id=acct, date="2026-12-05", amount_cents=-100000, raw_description="BEST BUY",
                          category="Electronics", category_source="manual", source="file", external_id="e1")
    dec = A.budget_vs_actual(conn, "2026-12").set_index("category").loc["Electronics"]
    assert dec.rollover == 1500.0 and dec.remaining == pytest.approx(1500.0 + 250 - 1000)
    jan = A.budget_vs_actual(conn, "2027-01").set_index("category").loc["Electronics"]
    assert jan.rollover == pytest.approx(1500.0 + 250 - 1000)


def test_semimonthly_pay_is_24_not_26_per_year(conn):
    """Paid on the 5th and 20th (moved earlier for weekends): 24 paychecks a year, not biweekly's 26."""
    from datetime import timedelta
    from finance import planning
    acct = db.ensure_account(conn, "file", "c", name="Checking")
    today = date.today()
    n = 0
    for m in range(8, 0, -1):
        first = (today.replace(day=1) - pd_offset(m)).date()
        for day in (5, 20):
            d = first.replace(day=day)
            d -= timedelta(days=max(d.weekday() - 4, 0))  # weekend -> Friday
            n += 1
            db.insert_transaction(conn, account_id=acct, date=d.isoformat(), amount_cents=359887, raw_description="ACME PAYROLL",
                                  category="Paychecks", category_source="manual", source="file", external_id=f"p{n}")
    rec = A.detect_recurring(conn)
    pay = rec[rec.category == "Paychecks"].iloc[0]
    assert pay.frequency == "semimonthly" and pay.monthly_equiv == pytest.approx(7197.74, abs=0.1)
    sched = planning.recurring_schedule(conn, today, today + timedelta(days=365))
    assert len(sched[sched.kind == "income"]) in (23, 24, 25)
    assert {d.day for d in sched.date} <= {5, 20}


def test_budget_basis_forecast_spends_the_budget(conn, monkeypatch):
    """basis='budget': bills keep their dates, everything else is spent at budget, with no double count of
    bills inside budgeted categories, and investing leaves checking too."""
    from finance import planning
    _monthly_life(conn, months=8)
    monkeypatch.setattr(A, "load_budget", lambda: {"expenses": {"Rent": {"amount": 1500}, "Groceries": {"amount": 400}},
                                                    "plan": {"investing": 100}})
    fc = planning.forecast(conn, 24, basis="budget", n_sims=200)
    s = fc["summary"]
    d = s["budget_detail"]
    assert d["lines"]["Rent"]["spend"] == pytest.approx(0, abs=1)        # rent is already a scheduled bill
    assert d["lines"]["Groceries"]["spend"] == 400
    assert s["everyday_monthly"] == pytest.approx(500, abs=1)           # groceries + investing
    assert s["irregular_monthly"] == 0
    assert s["monthly_surplus_base_pay_only"] == pytest.approx(
        s["monthly_surplus_before_plans"] - s["extra_pay_monthly"], abs=1)


def test_utility_bills_forecast_by_season(conn):
    """A utility that costs more in winter is forecast at each month's own level, not the latest bill all year."""
    from datetime import timedelta
    from finance import planning
    acct = db.ensure_account(conn, "file", "c", name="Checking")
    today = date.today()
    for m in range(14, 0, -1):
        d = (today.replace(day=1) - pd_offset(m)).date().replace(day=9)
        amt = -30000 if d.month in (12, 1, 2) else -12000
        db.insert_transaction(conn, account_id=acct, date=d.isoformat(), amount_cents=amt, raw_description="POWER CO",
                              category="Gas & Electric", category_source="manual", source="file", external_id=f"u{m}")
    sched = planning.recurring_schedule(conn, today, today + timedelta(days=365))
    by_month = {d.month: a for d, a in zip(sched.date, sched.amount)}
    assert by_month[7] == pytest.approx(-120) and by_month[1] == pytest.approx(-300)


def test_merchants_sharing_a_first_word_stay_separate(conn):
    """Acme Fiber ($60) and Acme Cloud ($4.99) must not merge into one 'Acme' bill."""
    acct = db.ensure_account(conn, "file", "c", name="Checking")
    today = date.today()
    n = 0
    for m in range(8, 0, -1):
        d = (today.replace(day=1) - pd_offset(m)).date().replace(day=5)
        for payee, amt in (("Acme Fiber", -6000), ("Acme Cloud", -499)):
            n += 1
            db.insert_transaction(conn, account_id=acct, date=d.isoformat(), amount_cents=amt, raw_description="RECURRING PAYMENT",
                                  payee=payee, category="Internet & Cable", category_source="manual", source="file", external_id=f"g{n}")
    rec = A.detect_recurring(conn)
    amounts = sorted(rec.typical_amount.round(2).tolist())
    assert amounts == [-60.0, -4.99]


def test_renamed_merchant_stays_one_bill(conn):
    """Same mortgage under an old import name, then a new bank name: one bill, still active."""
    acct = db.ensure_account(conn, "file", "c", name="Checking")
    today = date.today()
    for m in range(10, 0, -1):
        d = (today.replace(day=1) - pd_offset(m)).date().replace(day=6)
        db.insert_transaction(conn, account_id=acct, date=d.isoformat(), amount_cents=-185000, raw_description="MORTGAGE PMT",
                              payee="Acme" if m > 4 else "Acme Mtge Payment", category="Mortgage",
                              category_source="manual", source="file", external_id=f"r{m}")
    rec = A.detect_recurring(conn)
    mort = rec[rec.category == "Mortgage"]
    assert len(mort) == 1 and bool(mort.iloc[0].active) and mort.iloc[0].occurrences == 10
