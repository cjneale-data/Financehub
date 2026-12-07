"""Load config/manual_assets.yaml (homes, cars, mortgages with no feed) into accounts + balances.

`ownership` (0-1, default 1) scales both the asset value and its loan, so net worth carries only
your share. The full figures stay in the YAML for scenario math (e.g. the whole mortgage payment
still counts toward lender debt-to-income ratios if you are jointly liable).
"""
from __future__ import annotations

from datetime import date

import yaml

from finance import db

PATH = db.ROOT / "config" / "manual_assets.yaml"


def load(conn) -> dict:
    if not PATH.exists():
        return {"loaded": 0, "skipped": []}
    data = yaml.safe_load(PATH.read_text(encoding="utf-8")) or {}
    loaded, skipped = 0, []
    for kind, value_key, is_asset in (("assets", "value", 1), ("liabilities", "balance", 0)):
        for item in data.get(kind) or []:
            val = item.get(value_key)
            notes = item.get("notes")
            if float(item.get("ownership", 1)) < 1:
                notes = f"{float(item['ownership']):.0%} owned; full {value_key} {val}" + (f". {notes}" if notes else "")
            acct_id = db.ensure_account(conn, "manual", item["id"], id=item["id"], name=item["name"],
                                        type=item.get("type", "other"), is_asset=is_asset,
                                        institution=item.get("source"), notes=notes)
            conn.execute("UPDATE accounts SET name=?, type=?, is_asset=?, notes=? WHERE id=?",
                         (item["name"], item.get("type", "other"), is_asset, notes, acct_id))
            if val is None:
                skipped.append(item["name"])
                continue
            as_of = str(item.get("as_of") or date.today().isoformat())
            share = float(item.get("ownership", 1))
            if not 0 < share <= 1:
                raise ValueError(f"{item['name']}: ownership must be between 0 and 1, got {share}")
            cents = db.to_cents(float(val) * share)
            db.upsert_balance(conn, acct_id, as_of, -abs(cents) if not is_asset else cents, "manual")
            loaded += 1
    return {"loaded": loaded, "skipped": skipped}


def liability_terms() -> list[dict]:
    """Rate/payment details for scenario math (debt payoff, refinancing)."""
    if not PATH.exists():
        return []
    data = yaml.safe_load(PATH.read_text(encoding="utf-8")) or {}
    return [l for l in data.get("liabilities") or [] if l.get("balance") is not None]
