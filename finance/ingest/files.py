"""Import OFX/QFX/QBO and CSV statements dropped into ./inbox.

Files are moved to data/raw/imported/ after a successful import so nothing is imported twice.
CSV layouts are described in config/importers.yaml (one entry per institution / filename pattern).
"""
from __future__ import annotations

import csv
import fnmatch
import shutil
from datetime import datetime
from pathlib import Path

import yaml

from finance import db

INBOX = db.ROOT / "inbox"
CONFIG = db.ROOT / "config" / "importers.yaml"


def import_ofx(conn, path: Path) -> dict:
    import ofxparse

    with open(path, "rb") as f:
        ofx = ofxparse.OfxParser.parse(f)
    stats = {"inserted": 0, "updated": 0, "duplicate": 0}
    for acct in ofx.accounts:
        inst = getattr(getattr(acct, "institution", None), "organization", None) or path.stem
        ext_id = f"{getattr(acct, 'routing_number', '') or ''}-{acct.account_id}"
        is_cc = acct.type == ofxparse.AccountType.CreditCard
        is_inv = acct.type == ofxparse.AccountType.Investment
        acct_id = db.ensure_account(
            conn, "file", ext_id, name=f"{inst} ...{str(acct.account_id)[-4:]}", institution=inst,
            type="credit" if is_cc else "investment" if is_inv else "depository", is_asset=0 if is_cc else 1,
        )
        stmt = acct.statement
        bal = getattr(stmt, "balance", None)
        if bal is not None:
            bdate = getattr(stmt, "balance_date", None) or getattr(stmt, "end_date", None) or datetime.now()
            db.upsert_balance(conn, acct_id, bdate.date().isoformat(), db.to_cents(bal), "file")
        for tx in getattr(stmt, "transactions", []):
            amount = getattr(tx, "amount", None)
            if amount is None:  # investment transactions
                amount = getattr(tx, "total", 0)
            desc = " ".join(filter(None, [getattr(tx, "payee", ""), getattr(tx, "memo", "")])).strip()
            r = db.insert_transaction(
                conn, account_id=acct_id, date=tx.date.date().isoformat(), amount_cents=db.to_cents(amount),
                raw_description=desc, source="file", external_id=f"{ext_id}:{tx.id}",
            )
            stats[r] += 1
        for pos in getattr(stmt, "positions", []) or []:
            conn.execute(
                """INSERT OR REPLACE INTO holdings (account_id, as_of, symbol, description, shares, market_value_cents, source)
                   VALUES (?,?,?,?,?,?, 'file')""",
                (acct_id, pos.date.date().isoformat() if pos.date else datetime.now().date().isoformat(),
                 pos.security, pos.security, float(pos.units), db.to_cents(pos.market_value)),
            )
    return stats


def _load_layouts() -> list[dict]:
    if not CONFIG.exists():
        return []
    return yaml.safe_load(CONFIG.read_text(encoding="utf-8")) or []


def _parse_date(s: str, fmt: str | None) -> str:
    s = s.strip()
    fmts = [fmt] if fmt else ["%m/%d/%Y", "%Y-%m-%d", "%m/%d/%y", "%d-%b-%Y", "%b %d, %Y"]
    for f in fmts:
        try:
            return datetime.strptime(s, f).date().isoformat()
        except ValueError:
            continue
    raise ValueError(f"Unrecognised date {s!r}")


def import_csv(conn, path: Path, layout: dict) -> dict:
    """layout keys: account, name, institution, type, date, amount | (debit, credit), description,
    date_format, invert (bool: bank shows spending as positive), skip_rows."""
    acct_id = db.ensure_account(
        conn, "file", layout["account"], name=layout.get("name", layout["account"]),
        institution=layout.get("institution"), type=layout.get("type", "depository"),
        is_asset=0 if layout.get("type") in ("credit", "loan", "mortgage") else 1,
    )
    stats = {"inserted": 0, "updated": 0, "duplicate": 0}
    with open(path, newline="", encoding="utf-8-sig") as f:
        for _ in range(layout.get("skip_rows", 0)):
            next(f)
        seen: dict[str, int] = {}
        for row in csv.DictReader(f):
            row = {k.strip(): (v or "").strip() for k, v in row.items() if k}
            if not row.get(layout["date"]):
                continue
            if "amount" in layout:
                cents = db.to_cents(row[layout["amount"]])
            else:
                cents = db.to_cents(row.get(layout["credit"]) or 0) - abs(db.to_cents(row.get(layout["debit"]) or 0))
            if layout.get("invert"):
                cents = -cents
            d = _parse_date(row[layout["date"]], layout.get("date_format"))
            desc = row.get(layout.get("description", "Description"), "")
            # CSVs have no ids: derive one, numbering identical same-day rows so both survive
            fp = db.fingerprint(acct_id, d, cents, desc)
            seen[fp] = seen.get(fp, 0) + 1
            r = db.insert_transaction(conn, account_id=acct_id, date=d, amount_cents=cents, raw_description=desc,
                                      source="file", external_id=f"{fp}:{seen[fp]}")
            stats[r] += 1
    return stats


def import_inbox(conn) -> list[tuple[str, dict]]:
    results = []
    done = db.DB_PATH.parent / "raw" / "imported"
    done.mkdir(parents=True, exist_ok=True)
    layouts = _load_layouts()
    for path in sorted(INBOX.glob("*")):
        if not path.is_file():
            continue
        ext = path.suffix.lower()
        if ext in (".ofx", ".qfx", ".qbo"):
            stats = import_ofx(conn, path)
        elif ext == ".csv":
            from finance.ingest import monarch_seed
            with open(path, newline="", encoding="utf-8-sig") as f:
                header = next(csv.reader(f), [])
            if monarch_seed.is_monarch_transactions(header):
                stats = monarch_seed.import_transactions(conn, path)
                shutil.move(str(path), done / f"{datetime.now():%Y%m%d%H%M%S}_{path.name}")
                results.append((path.name, stats))
                continue
            if monarch_seed.is_monarch_balances(header):
                stats = monarch_seed.import_balances(conn, path)
                shutil.move(str(path), done / f"{datetime.now():%Y%m%d%H%M%S}_{path.name}")
                results.append((path.name, stats))
                continue
            layout = next((l for l in layouts if "account" in l and fnmatch.fnmatch(path.name.lower(), l["match"].lower())), None)
            if not layout:
                results.append((path.name, {"error": "no layout in config/importers.yaml matches this filename"}))
                continue
            stats = import_csv(conn, path, layout)
        else:
            results.append((path.name, {"error": f"unsupported file type {ext}"}))
            continue
        shutil.move(str(path), done / f"{datetime.now():%Y%m%d%H%M%S}_{path.name}")
        results.append((path.name, stats))
    from finance import categorize
    categorize.apply_rules(conn)
    return results
