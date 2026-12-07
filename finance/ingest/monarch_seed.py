"""One-time migration of Monarch history.

Inputs (drop into ./inbox):
  - Monarch transactions export:  Settings > Data > Download transactions  (columns:
    Date, Merchant, Category, Account, Original Statement, Notes, Amount, Tags[, Owner])
  - Optional balance history:     each account's page > ... > Download balance history
    (columns: Date, Balance, Account)

Categories are seeded from config/categories.yaml (ported from Monarch).
Accounts are created as `monarch:<account name>`; once SimpleFIN is connected, map them with
`python -m finance link-account monarch:<name> <simplefin account id>` to merge history into the live feed.
"""
from __future__ import annotations

import csv
from pathlib import Path

import yaml

from finance import db
from finance.ingest.files import _parse_date

CATEGORIES = db.ROOT / "config" / "categories.yaml"

_TYPE_HINTS = [
    ("credit", 0, ("credit", "card", "visa", "amex", "mastercard")),
    ("mortgage", 0, ("mortgage",)),
    ("loan", 0, ("loan",)),
    ("retirement", 1, ("ira", "401", "403", "roth", "hsa")),
    ("investment", 1, ("brokerage", "portfolio", "stock")),
    ("property", 1, ("ln ", "dr ", " st ", " ave", " rd ", "home")),
]


def seed_categories(conn) -> int:
    groups = yaml.safe_load(CATEGORIES.read_text(encoding="utf-8")) or []
    n = 0
    for g in groups:
        for c in g["categories"]:
            conn.execute(
                "INSERT INTO categories (name, group_name, kind) VALUES (?,?,?) "
                "ON CONFLICT(name) DO UPDATE SET group_name=excluded.group_name, kind=excluded.kind",
                (c, g["group"], g["kind"]),
            )
            n += 1
    return n


def _guess_type(name: str) -> tuple[str, int]:
    low = f" {name.lower()} "
    for t, asset, words in _TYPE_HINTS:
        if any(w in low for w in words):
            return t, asset
    return "depository", 1


def _monarch_account(conn, name: str) -> str:
    atype, is_asset = _guess_type(name)
    return db.ensure_account(conn, "monarch", name, id=f"monarch:{name}", name=name, type=atype, is_asset=is_asset)


def is_monarch_transactions(header: list[str]) -> bool:
    h = {c.strip() for c in header}
    return {"Date", "Merchant", "Category", "Account", "Amount"} <= h


def is_monarch_balances(header: list[str]) -> bool:
    h = {c.strip() for c in header}
    return {"Date", "Balance", "Account"} <= h and "Merchant" not in h


def import_transactions(conn, path: Path) -> dict:
    seed_categories(conn)
    kinds = {r["name"]: r["kind"] for r in conn.execute("SELECT name, kind FROM categories")}
    stats = {"inserted": 0, "updated": 0, "duplicate": 0, "new_categories": 0}
    seen: dict[str, int] = {}
    with open(path, newline="", encoding="utf-8-sig") as f:
        for row in csv.DictReader(f):
            row = {k.strip(): (v or "").strip() for k, v in row.items() if k}
            if not row.get("Date"):
                continue
            if row.get("Pending", "").lower() == "true":
                stats["skipped_pending"] = stats.get("skipped_pending", 0) + 1
                continue  # the live bank feed owns pending items
            acct = _monarch_account(conn, row["Account"])
            cat = row.get("Category") or None
            if cat and cat not in kinds:
                conn.execute("INSERT OR IGNORE INTO categories (name, group_name, kind) VALUES (?, 'Other', 'expense')", (cat,))
                kinds[cat] = "expense"
                stats["new_categories"] += 1
            d = _parse_date(row["Date"], None)
            cents = db.to_cents(row["Amount"])
            desc = row.get("Original Statement") or row.get("Merchant") or ""
            fp = db.fingerprint(acct, d, cents, desc)
            seen[fp] = seen.get(fp, 0) + 1
            r = db.insert_transaction(
                conn, account_id=acct, date=d, amount_cents=cents, raw_description=desc,
                payee=row.get("Merchant") or None,
                category=None if cat == "Uncategorized" else cat,
                category_source="monarch" if cat and cat != "Uncategorized" else None,
                notes=row.get("Notes") or None, tags=row.get("Tags") or None,
                is_transfer=1 if kinds.get(cat) == "transfer" else 0,
                source="monarch", external_id=row.get("Id") or f"{fp}:{seen[fp]}",
            )
            stats[r] += 1
    return stats


def import_balances(conn, path: Path) -> dict:
    n = 0
    with open(path, newline="", encoding="utf-8-sig") as f:
        for row in csv.DictReader(f):
            row = {k.strip(): (v or "").strip() for k, v in row.items() if k}
            if not row.get("Date") or row.get("Balance") in (None, ""):
                continue
            acct = _monarch_account(conn, row["Account"])
            # don't overwrite a live-feed reading for the same day
            conn.execute(
                "INSERT OR IGNORE INTO balances (account_id, date, balance_cents, source) VALUES (?,?,?, 'monarch')",
                (acct, _parse_date(row["Date"], None), db.to_cents(row["Balance"])),
            )
            n += 1
    return {"balances": n}
