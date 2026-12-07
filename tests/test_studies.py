import pytest

from finance import studies
from finance.forecast import core as F
from test_core import _monthly_life


@pytest.fixture
def life(conn, monkeypatch):
    monkeypatch.setattr(F, "profile", lambda: {"filing_status": "single", "state": None})
    _monthly_life(conn)
    return conn


def test_job_offer_raise_improves_cash(life):
    r = studies.preview(life, "job_offer", {"cur_salary": 80000, "new_salary": 95000, "start_date": "2027-01-01"})
    m = {x["label"]: x for x in r["metrics"]}
    assert m["Take-home change"]["value"] > 0 and m["Take-home change"]["tone"] == "good"
    assert m["Cash in 24 months"]["value"] > 0
    assert len(r["forecast"]["rows"]) == len(r["forecast"]["compare_p50"]) == 24
    gross = next(row for row in r["table"]["rows"] if row[0].startswith("Gross"))
    assert gross[1:] == [80000, 95000, 15000]


def test_job_offer_match_counts_in_total_value(life):
    base = {"cur_salary": 90000, "new_salary": 90000, "cur_k401_pct": 6, "new_k401_pct": 6}
    r = studies.preview(life, "job_offer", {**base, "new_match_pct": 100, "new_match_cap_pct": 5})
    assert r["raw"]["offer"]["employer_match"] == pytest.approx(4500)
    assert r["raw"]["delta"]["take_home_monthly"] == pytest.approx(0, abs=0.01)
    assert r["raw"]["delta"]["total_value_annual"] == pytest.approx(4500, abs=0.01)


def test_job_offer_forfeit_and_costs_hit_first_year(life):
    r = studies.preview(life, "job_offer", {"cur_salary": 90000, "new_salary": 92000, "relocation_cost": 3000,
                                            "unvested_forfeited": 10000})
    first = next(x for x in r["metrics"] if x["label"] == "First-year cash impact")
    assert first["value"] < 0
    with pytest.raises(ValueError):
        studies.preview(life, "job_offer", {"cur_salary": 90000})


def test_cash_change_and_storage(life):
    s = studies.create(life, "cash_change", "Daycare", {"monthly_change": -1200, "start_date": "2027-02-01", "months": 24})
    assert s["result"]["metrics"][0]["value"] < 0 and "less" in s["result"]["headline"]
    assert [x["title"] for x in studies.list_all(life)] == ["Daycare"]
    studies.update(life, s["id"], notes="Ask about the sibling discount.")
    assert studies.get(life, s["id"])["notes"].startswith("Ask")
    smaller = studies.update(life, s["id"], inputs={"monthly_change": -600, "start_date": "2027-02-01", "months": 24})
    assert smaller["result"]["metrics"][0]["value"] > s["result"]["metrics"][0]["value"]
    studies.delete(life, s["id"])
    assert studies.list_all(life) == []
    with pytest.raises(ValueError):
        studies.preview(life, "nope", {})
