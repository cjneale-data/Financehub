"""Simple, transparent tax estimator (wages only). Good for comparing scenarios, not for filing."""
from __future__ import annotations

from functools import lru_cache

import yaml

from finance import db


@lru_cache
def params(year: int = 2026) -> dict:
    return yaml.safe_load((db.ROOT / "config" / f"tax_{year}.yaml").read_text(encoding="utf-8"))


def _bracket_tax(taxable: float, brackets) -> float:
    tax, lower = 0.0, 0.0
    for upper, rate in brackets:
        top = taxable if upper is None else min(taxable, upper)
        if top > lower:
            tax += (top - lower) * rate
        if upper is None or taxable <= upper:
            break
        lower = upper
    return tax


def estimate(gross_wages: float, pretax_401k: float = 0, pretax_other: float = 0, filing: str = "single",
             state: str | None = None, year: int = 2026) -> dict:
    """pretax_other = HSA, health/dental premiums (section 125) - reduces income AND FICA.
    pretax_401k reduces income tax but not FICA."""
    p = params(year)
    fica_wages = max(gross_wages - pretax_other, 0)
    fed_taxable = max(fica_wages - pretax_401k - p["federal"]["standard_deduction"][filing], 0)
    federal = _bracket_tax(fed_taxable, p["federal"]["brackets"][filing])
    f = p["fica"]
    ss = min(fica_wages, f["social_security_wage_base"]) * f["social_security_rate"]
    medicare = fica_wages * f["medicare_rate"] + max(fica_wages - f["additional_medicare_threshold"][filing], 0) * f["additional_medicare_rate"]
    st = p["state"].get((state or "").upper()) if state else None
    state_tax = 0.0
    if st:
        state_tax = max(fica_wages - pretax_401k - st["standard_deduction"][filing], 0) * st["flat_rate"]
    total = federal + ss + medicare + state_tax
    take_home = gross_wages - pretax_401k - pretax_other - total
    marginal = next((r for u, r in p["federal"]["brackets"][filing] if u is None or fed_taxable <= u), 0.37)
    return {k: round(v, 4 if "rate" in k else 2) if isinstance(v, float) else v for k, v in {
        "gross": float(gross_wages), "federal": federal, "social_security": ss, "medicare": medicare,
        "state": state_tax, "total_tax": total, "pretax_401k": float(pretax_401k), "pretax_other": float(pretax_other),
        "take_home": take_home, "take_home_monthly": take_home / 12,
        "effective_rate": total / gross_wages if gross_wages else 0.0,
        "marginal_federal": marginal, "marginal_state": st["flat_rate"] if st else 0.0,
    }.items()}
