"""Scenarios ("studies"): saved, private what-if analyses shown on the app's Scenarios page.

A study = a kind (job offer, cash change, ...) + your inputs + the computed result + optional notes
(e.g. a write-up Claude posts with `python -m finance study note`). Everything is stored in the local
database (data/finance.db), never in the repo.

Adding a new kind: write `run(conn, inputs) -> result` and register a `Kind` in KINDS. The web form is
generated from `fields`, and the result page renders the generic result shape:

    {"headline": str,
     "metrics": [{"label", "value", "format": money|pct|number|text, "tone": good|warn|crit|neutral, "sub"?}],
     "table": {"columns": [...], "rows": [[label, v1, v2, ...]], "format": money,
               "lower_is_better": [row labels whose increase is bad]}   (optional)
     "forecast": {"rows": [{month, p10, p50, p90}], "compare_p50": [...], "buffer": float}   (optional)
     "flags": [str], "assumptions": [str]}
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import date
from typing import Callable

import pandas as pd

from finance import planning
from finance.forecast import core as F



@dataclass
class Field:
    key: str
    label: str
    type: str = "money"          # money | percent | number | date | text | state
    default: object = None
    group: str = ""
    help: str = ""


@dataclass
class Kind:
    id: str
    title: str
    description: str
    fields: list[Field]
    run: Callable[[object, dict], dict]
    defaults: Callable[[], dict] = field(default=lambda: {})


# ------------------------------------------------------------------ helpers

def _num(inputs: dict, key: str, default: float = 0.0) -> float:
    v = inputs.get(key)
    if v is None or v == "":
        return default
    return float(v)


def _pct(inputs: dict, key: str, default: float = 0.0) -> float:
    """Percent fields are entered as whole numbers (6 = 6%)."""
    return _num(inputs, key, default * 100) / 100


def _month_starts(start: date, months: int) -> list[str]:
    return [(pd.Timestamp(start.year, start.month, 1) + pd.DateOffset(months=i)).strftime("%Y-%m-15") for i in range(months)]


def _forecast_pair(conn, events: list[dict], basis: str, months: int = 24) -> dict:
    """Baseline forecast vs forecast with the study's cash events."""
    base = planning.forecast(conn, months, basis=basis)
    test = planning.forecast(conn, months, basis=basis, extra_events=events)
    bm, tm = base["monthly"], test["monthly"]
    return {
        "rows": [{"month": r.month, "p10": float(r.p10), "p50": float(r.p50), "p90": float(r.p90)} for r in tm.itertuples()],
        "compare_p50": [float(x) for x in bm.p50],
        "buffer": planning.MIN_CASH_BUFFER,
        "lowest_p10_before": float(bm.p10.min()), "lowest_p10_after": float(tm.p10.min()),
        "end_p50_before": float(bm.p50.iloc[-1]), "end_p50_after": float(tm.p50.iloc[-1]),
    }


def _usd(x: float) -> str:
    return f"-${-x:,.0f}" if x < 0 else f"${x:,.0f}"


def _tone(x: float) -> str:
    return "good" if x > 0 else "crit" if x < 0 else "neutral"


# ------------------------------------------------------------------ kind: job offer

_COMP = [  # (key suffix, label, type, help)
    ("salary", "Base salary", "money", "Annual, before tax"),
    ("bonus", "Annual bonus", "money", "Expected cash bonus per year"),
    ("k401_pct", "Your 401(k) contribution", "percent", "% of salary you put in"),
    ("match_pct", "Employer match rate", "percent", "e.g. 50 = they add 50 cents per dollar"),
    ("match_cap_pct", "Match applies up to", "percent", "% of salary that gets matched"),
    ("health_premium_annual", "Your health premiums", "money", "Annual, pre-tax, your share"),
    ("hsa_employer", "Employer HSA contribution", "money", "Annual"),
    ("other_benefits_annual", "Other benefits value", "money", "Annual (stipends, ESPP discount, etc.)"),
    ("equity_annual", "Equity vesting per year", "money", "Value of RSUs/options vesting yearly"),
    ("commute_cost_annual", "Commute cost", "money", "Annual (gas, parking, transit)"),
    ("commute_hours_week", "Commute hours per week", "number", ""),
    ("pto_days", "PTO days", "number", ""),
]


def _job_fields() -> list[Field]:
    out = []
    for prefix, group in (("cur_", "Current job"), ("new_", "New offer")):
        for k, label, t, h in _COMP:
            out.append(Field(prefix + k, label, t, 15 if k == "pto_days" else None, group, h))
    out += [
        Field("start_date", "Start date", "date", None, "Switch", "When the new paycheck starts"),
        Field("signing_bonus", "Signing bonus", "money", None, "Switch", "One-time, before tax"),
        Field("relocation_cost", "Moving / switching costs", "money", None, "Switch", "One-time out of pocket"),
        Field("unvested_forfeited", "Unvested value you'd forfeit", "money", None, "Switch",
              "Bonus, RSUs or 401(k) match you lose by leaving"),
        Field("move_state", "New state (if moving)", "state", None, "Switch", "Two-letter code; needs a row in config/tax_<year>.yaml"),
        Field("basis", "Spending basis", "text", "12m", "Switch", "12m (conservative) or recent (last 4 months)"),
    ]
    return out


def _job_defaults() -> dict:
    p = F.profile()
    m = p.get("employer_401k_match") or {}
    d = {"cur_salary": p.get("gross_salary"), "cur_pto_days": 15, "new_pto_days": 15, "basis": "12m",
         "start_date": (pd.Timestamp(date.today()) + pd.DateOffset(months=1)).strftime("%Y-%m-01")}
    if p.get("current_401k_contribution_pct") is not None:
        d["cur_k401_pct"] = round(float(p["current_401k_contribution_pct"]) * 100, 2)
    if m.get("pct_matched") is not None:
        d["cur_match_pct"] = round(float(m["pct_matched"]) * 100, 2)
    if m.get("up_to_pct_of_salary") is not None:
        d["cur_match_cap_pct"] = round(float(m["up_to_pct_of_salary"]) * 100, 2)
    return {k: v for k, v in d.items() if v is not None}


def _comp(inputs: dict, prefix: str) -> dict:
    c = {}
    for k, _label, t, _h in _COMP:
        c[k] = _pct(inputs, prefix + k) if t == "percent" else _num(inputs, prefix + k, 15 if k == "pto_days" else 0)
    return c


def run_job_offer(conn, inputs: dict) -> dict:
    from finance.scenarios import core as S

    cur, new = _comp(inputs, "cur_"), _comp(inputs, "new_")
    if not new["salary"]:
        raise ValueError("Enter the offer's base salary.")
    move = (inputs.get("move_state") or "").strip().upper() or None
    r = S.job_change(conn, cur, new, move_state=move)
    a, b, d = r["current"], r["offer"], r["delta"]
    start = pd.Timestamp(inputs.get("start_date") or date.today()).date()
    basis = inputs.get("basis") or "12m"

    # one-time items: signing bonus taxed at the offer's marginal rates (federal + state + FICA)
    marg = b["tax"]["marginal_federal"] + b["tax"]["marginal_state"] + 0.0765
    signing_net = _num(inputs, "signing_bonus") * (1 - marg)
    relocation = _num(inputs, "relocation_cost")
    forfeited = _num(inputs, "unvested_forfeited")

    dates = _month_starts(start, 24)
    events = [{"date": dt, "amount": d["take_home_monthly"], "label": "Pay change"} for dt in dates]
    if signing_net:
        events.append({"date": dates[1] if len(dates) > 1 else dates[0], "amount": signing_net, "label": "Signing bonus (net)"})
    if relocation:
        events.append({"date": dates[0], "amount": -relocation, "label": "Switching costs"})
    fc = _forecast_pair(conn, events, basis)

    first_year = d["take_home_annual"] + signing_net - relocation - forfeited
    rows = [
        ["Gross pay (salary + bonus)", a["gross"], b["gross"]],
        ["Take-home / month (after commute)", a["take_home_monthly"], b["take_home_monthly"]],
        ["Taxes / year", a["tax"]["total_tax"], b["tax"]["total_tax"]],
        ["Into retirement / year (you + match)", a["retirement_contrib_total"], b["retirement_contrib_total"]],
        ["Employer match / year", a["employer_match"], b["employer_match"]],
        ["Equity after tax / year", a["equity_after_tax"], b["equity_after_tax"]],
        ["Total value / year", a["total_annual_value"], b["total_annual_value"]],
        ["Value per hour worked (incl. commute)", a["effective_hourly_value"], b["effective_hourly_value"]],
    ]
    table = {"columns": ["", "Current", "Offer", "Change"],
             "rows": [[lbl, x, y, (y - x) if x is not None and y is not None else None] for lbl, x, y in rows],
             "format": "money", "lower_is_better": ["Taxes / year"]}

    metrics = [
        {"label": "Take-home change", "value": d["take_home_monthly"], "format": "money", "tone": _tone(d["take_home_monthly"]),
         "sub": "per month, after tax and commute"},
        {"label": "Total compensation change", "value": d["total_value_annual"], "format": "money",
         "tone": _tone(d["total_value_annual"]), "sub": "per year, incl. retirement, benefits, equity"},
        {"label": "First-year cash impact", "value": round(first_year, 2), "format": "money", "tone": _tone(first_year),
         "sub": "take-home change + net signing bonus - switching costs - forfeited value"},
        {"label": "Cash in 24 months", "value": fc["end_p50_after"] - fc["end_p50_before"], "format": "money",
         "tone": _tone(fc["end_p50_after"] - fc["end_p50_before"]), "sub": "median, vs staying"},
    ]
    if r.get("retirement_success"):
        rs = r["retirement_success"]
        metrics.append({"label": "Retirement success odds", "value": rs["offer"], "format": "pct",
                        "tone": _tone(rs["offer"] - rs["current_job"]),
                        "sub": f"vs {rs['current_job']:.0%} staying (Monte Carlo)"})

    flags = list(r.get("notes", []))
    if fc["lowest_p10_after"] < fc["buffer"] <= fc["lowest_p10_before"]:
        flags.append(f"The switch pushes your bad-case (p10) cash below the {_usd(fc['buffer'])} cushion at some point in 24 months.")
    if forfeited and first_year < 0 < d["take_home_annual"] + signing_net:
        flags.append("The forfeited unvested value outweighs the first-year gain; the switch pays off only after year one.")
    if d["take_home_monthly"] > 0 and d["retirement_contrib_annual"] < 0:
        flags.append("More take-home but less going into retirement; check you can raise your own contribution to make it up.")
    if d["take_home_monthly"] < 0 < d["total_value_annual"]:
        flags.append("Less cash each month but more total value (retirement/benefits/equity); budget for the lower paycheck.")

    sign = "+" if d["take_home_monthly"] >= 0 else "-"
    headline = (f"The offer changes take-home by {sign}${abs(d['take_home_monthly']):,.0f}/month "
                f"and total compensation by {'+' if d['total_value_annual'] >= 0 else '-'}${abs(d['total_value_annual']):,.0f}/year.")
    prof = F.profile()
    return {
        "headline": headline, "metrics": metrics, "table": table, "forecast": fc, "flags": flags,
        "assumptions": [
            f"Taxes: {prof.get('filing_status', 'single')} filer, "
            f"{(prof.get('state') or 'no') + ' state' if not move else 'current state -> ' + move} tax, "
            "wages only, standard deduction (config/tax_<year>.yaml). An estimate, not a filing.",
            "Signing bonus taxed at the offer's marginal federal + state + FICA rates.",
            "Equity valued at today's price, after tax; it can go down.",
            f"Cash forecast uses your {'12-month' if basis == '12m' else 'recent 4-month'} spending and adds the pay change from "
            f"{start:%B %Y}. Windfalls are not forecast.",
            "Value per hour assumes 40 hours/week plus commute, minus PTO.",
        ],
        "raw": r,
    }


# ------------------------------------------------------------------ kind: cash change (generic)

def _cash_fields() -> list[Field]:
    return [
        Field("one_time_amount", "One-time amount", "money", None, "Change", "Negative = money out (e.g. -5000)"),
        Field("one_time_date", "One-time date", "date", None, "Change"),
        Field("monthly_change", "Monthly change", "money", None, "Change",
              "Negative = new cost (daycare, car payment), positive = new income (side job, raise after tax)"),
        Field("start_date", "Monthly change starts", "date", None, "Change"),
        Field("months", "For how many months", "number", 24, "Change", "Leave 24 for ongoing"),
        Field("basis", "Spending basis", "text", "12m", "Change", "12m (conservative) or recent"),
    ]


def run_cash_change(conn, inputs: dict) -> dict:
    one, monthly = _num(inputs, "one_time_amount"), _num(inputs, "monthly_change")
    if not one and not monthly:
        raise ValueError("Enter a one-time amount, a monthly change, or both.")
    basis = inputs.get("basis") or "12m"
    events = []
    if one:
        events.append({"date": inputs.get("one_time_date") or date.today().isoformat(), "amount": one, "label": "One-time"})
    if monthly:
        start = pd.Timestamp(inputs.get("start_date") or date.today()).date()
        for dt in _month_starts(start, int(_num(inputs, "months", 24))):
            events.append({"date": dt, "amount": monthly, "label": "Monthly change"})
    fc = _forecast_pair(conn, events, basis)
    diff = fc["end_p50_after"] - fc["end_p50_before"]
    flags = []
    if fc["lowest_p10_after"] < fc["buffer"]:
        flags.append(f"In a bad-case month (p10) cash dips to {_usd(fc['lowest_p10_after'])}, below the {_usd(fc['buffer'])} cushion.")
    return {
        "headline": f"After 24 months you'd have about {_usd(abs(diff))} {'more' if diff >= 0 else 'less'} cash than without this change.",
        "metrics": [
            {"label": "Cash in 24 months", "value": diff, "format": "money", "tone": _tone(diff), "sub": "median, vs no change"},
            {"label": "Lowest bad-case cash", "value": fc["lowest_p10_after"], "format": "money",
             "tone": "crit" if fc["lowest_p10_after"] < fc["buffer"] else "good", "sub": f"was {_usd(fc['lowest_p10_before'])}"},
        ],
        "forecast": fc, "flags": flags,
        "assumptions": [f"Forecast uses your {'12-month' if basis == '12m' else 'recent 4-month'} spending; bills on their dates."],
    }


KINDS: dict[str, Kind] = {
    "job_offer": Kind("job_offer", "Job offer", "Compare a new job's pay and benefits with your current one, after tax, "
                      "and see the effect on monthly cash, retirement and your 2-year cash forecast.",
                      _job_fields(), run_job_offer, _job_defaults),
    "cash_change": Kind("cash_change", "Cash what-if", "Any one-time and/or monthly change (new car payment, daycare, "
                        "side income, a big trip) projected through your 2-year cash forecast.",
                        _cash_fields(), run_cash_change),
}


# ------------------------------------------------------------------ storage

def kinds() -> list[dict]:
    return [{"id": k.id, "title": k.title, "description": k.description, "defaults": k.defaults(),
             "fields": [f.__dict__ for f in k.fields]} for k in KINDS.values()]


def preview(conn, kind: str, inputs: dict) -> dict:
    if kind not in KINDS:
        raise ValueError(f"Unknown kind '{kind}'. Options: {', '.join(KINDS)}")
    return KINDS[kind].run(conn, inputs)


def create(conn, kind: str, title: str, inputs: dict, notes: str | None = None) -> dict:
    result = preview(conn, kind, inputs)
    cur = conn.execute("INSERT INTO studies (kind, title, inputs, result, notes) VALUES (?,?,?,?,?)",
                       (kind, title.strip() or KINDS[kind].title, json.dumps(inputs), json.dumps(result, default=str), notes))
    conn.commit()
    return get(conn, cur.lastrowid)


def update(conn, sid: int, title: str | None = None, inputs: dict | None = None, notes: str | None = None) -> dict:
    s = get(conn, sid)
    if inputs is not None:
        result = preview(conn, s["kind"], inputs)
        conn.execute("UPDATE studies SET inputs=?, result=?, updated_at=datetime('now') WHERE id=?",
                     (json.dumps(inputs), json.dumps(result, default=str), sid))
    if title is not None:
        conn.execute("UPDATE studies SET title=?, updated_at=datetime('now') WHERE id=?", (title.strip(), sid))
    if notes is not None:
        conn.execute("UPDATE studies SET notes=?, updated_at=datetime('now') WHERE id=?", (notes, sid))
    conn.commit()
    return get(conn, sid)


def rerun(conn, sid: int) -> dict:
    return update(conn, sid, inputs=get(conn, sid)["inputs"])


def get(conn, sid: int) -> dict:
    r = conn.execute("SELECT id, kind, title, inputs, result, notes, created_at, updated_at FROM studies WHERE id=?",
                     (sid,)).fetchone()
    if not r:
        raise KeyError(f"No scenario #{sid}")
    return {"id": r[0], "kind": r[1], "title": r[2], "inputs": json.loads(r[3]), "result": json.loads(r[4]) if r[4] else None,
            "notes": r[5], "created_at": r[6], "updated_at": r[7]}


def list_all(conn) -> list[dict]:
    out = []
    for r in conn.execute("SELECT id, kind, title, result, notes, created_at, updated_at FROM studies ORDER BY updated_at DESC"):
        res = json.loads(r[3]) if r[3] else {}
        out.append({"id": r[0], "kind": r[1], "title": r[2], "headline": res.get("headline"), "has_notes": bool(r[4]),
                    "created_at": r[5], "updated_at": r[6]})
    return out


def delete(conn, sid: int) -> None:
    conn.execute("DELETE FROM studies WHERE id=?", (sid,))
    conn.commit()
