"""SimpleFIN Bridge sync (https://www.simplefin.org/protocol.html).

Security model:
- You link banks on bridge.simplefin.org; this code never sees bank usernames/passwords.
- A one-time *setup token* is exchanged for an *access URL* (contains read-only Basic-auth creds).
- The access URL is stored only in your OS keychain (Windows Credential Manager / macOS Keychain) via `keyring`. Revoke it any time on the Bridge site.
"""
from __future__ import annotations

import base64
import json
import re
from datetime import date, datetime, timedelta, timezone
from urllib.parse import urlsplit, urlunsplit

import httpx
import keyring

from finance import db

KEYRING_SERVICE = "personal-finance-simplefin"
KEYRING_USER = "access_url"
MAX_WINDOW_DAYS = 45  # Bridge warns above 45 days per request


def claim(setup_token: str) -> None:
    """Exchange a setup token for an access URL and store it in the OS credential store."""
    claim_url = base64.b64decode(setup_token.strip()).decode()
    if not claim_url.startswith("https://"):
        raise ValueError("Setup token did not decode to an https URL - check you copied it fully.")
    resp = httpx.post(claim_url, timeout=30)
    resp.raise_for_status()
    access_url = resp.text.strip()
    keyring.set_password(KEYRING_SERVICE, KEYRING_USER, access_url)


def forget() -> None:
    keyring.delete_password(KEYRING_SERVICE, KEYRING_USER)


def _access() -> tuple[str, tuple[str, str]]:
    access_url = keyring.get_password(KEYRING_SERVICE, KEYRING_USER)
    if not access_url:
        raise RuntimeError("No SimpleFIN access URL stored. Run: python -m finance simplefin-claim <setup-token>")
    parts = urlsplit(access_url)
    base = urlunsplit((parts.scheme, parts.hostname + (f":{parts.port}" if parts.port else ""), parts.path, "", ""))
    return base.rstrip("/"), (parts.username or "", parts.password or "")


def fetch(start: date, end: date | None = None, balances_only: bool = False) -> dict:
    base, auth = _access()
    params = {"start-date": int(datetime.combine(start, datetime.min.time(), timezone.utc).timestamp()),
              "pending": 1}
    if end:
        params["end-date"] = int(datetime.combine(end, datetime.min.time(), timezone.utc).timestamp())
    if balances_only:
        params["balances-only"] = 1
    resp = httpx.get(f"{base}/accounts", params=params, auth=auth, timeout=120)
    if resp.status_code == 403:
        raise RuntimeError("SimpleFIN returned 403: access revoked or token invalid. Re-claim a new setup token.")
    resp.raise_for_status()
    return resp.json()


_LIABILITY = re.compile(r"credit|card|visa|mastercard|amex|loan|mortgage|heloc|line of credit|sapphire|freedom", re.I)
_RETIRE = re.compile(r"401|403b|ira|roth|pension|tsp|retire|hsa", re.I)
_INVEST = re.compile(r"brokerage|invest|individual|joint|trust|stock|etf", re.I)


def infer_type(name: str, has_holdings: bool) -> tuple[str, int]:
    if re.search(r"mortgage", name, re.I):
        return "mortgage", 0
    if re.search(r"loan|heloc|line of credit", name, re.I):
        return "loan", 0
    if _LIABILITY.search(name):
        return "credit", 0
    if _RETIRE.search(name):
        return "retirement", 1
    if has_holdings or _INVEST.search(name):
        return "investment", 1
    return "depository", 1


def _iso(ts) -> str:
    return datetime.fromtimestamp(int(ts), tz=timezone.utc).date().isoformat()


def ingest(conn, payload: dict) -> dict:
    stats = {"accounts": 0, "inserted": 0, "updated": 0, "duplicate": 0, "errors": payload.get("errors", [])}
    for acct in payload.get("accounts", []):
        org = acct.get("org") or {}
        holdings = acct.get("holdings") or []
        atype, is_asset = infer_type(acct.get("name", ""), bool(holdings))
        acct_id = db.ensure_account(
            conn, "simplefin", acct["id"], name=acct.get("name"), institution=org.get("name") or org.get("domain"),
            type=atype, is_asset=is_asset, currency=acct.get("currency", "USD") if len(acct.get("currency", "USD")) == 3 else "USD",
        )
        stats["accounts"] += 1
        if acct.get("balance-date"):
            db.upsert_balance(conn, acct_id, _iso(acct["balance-date"]), db.to_cents(acct.get("balance")), "simplefin",
                              db.to_cents(acct["available-balance"]) if acct.get("available-balance") else None)

        # Pending items often get new ids once posted: drop our stale pending rows and re-add current ones.
        conn.execute("DELETE FROM transactions WHERE account_id=? AND source='simplefin' AND pending=1", (acct_id,))
        for tx in acct.get("transactions", []):
            pending = 1 if tx.get("pending") or not tx.get("posted") else 0
            when = tx.get("transacted_at") if pending else tx.get("posted")
            when = when or tx.get("posted") or tx.get("transacted_at")
            desc = tx.get("description") or tx.get("payee") or ""
            result = db.insert_transaction(
                conn, account_id=acct_id, date=_iso(when), amount_cents=db.to_cents(tx.get("amount")),
                raw_description=desc, payee=tx.get("payee"), notes=tx.get("memo") or None,
                source="simplefin", external_id=str(tx["id"]), pending=pending,
            )
            stats[result] += 1

        if holdings:
            as_of = _iso(acct.get("balance-date") or datetime.now(timezone.utc).timestamp())
            for h in holdings:
                conn.execute(
                    """INSERT OR REPLACE INTO holdings (account_id, as_of, symbol, description, shares,
                           cost_basis_cents, market_value_cents, source) VALUES (?,?,?,?,?,?,?, 'simplefin')""",
                    (acct_id, as_of, h.get("symbol"), h.get("description") or h.get("symbol") or "",
                     float(h["shares"]) if h.get("shares") not in (None, "") else None,
                     db.to_cents(h.get("cost_basis")) if h.get("cost_basis") not in (None, "") else None,
                     db.to_cents(h.get("market_value")) if h.get("market_value") not in (None, "") else None),
                )
    return stats


def sync(conn, days: int = 30, save_raw: bool = True) -> dict:
    """Pull the last `days` of data in windows the Bridge accepts."""
    total = {"accounts": 0, "inserted": 0, "updated": 0, "duplicate": 0, "errors": []}
    end = date.today() + timedelta(days=1)
    start = end - timedelta(days=days)
    cursor = start
    while cursor < end:
        win_end = min(cursor + timedelta(days=MAX_WINDOW_DAYS), end)
        payload = fetch(cursor, win_end)
        if save_raw:
            raw_dir = db.DB_PATH.parent / "raw" / "simplefin"
            raw_dir.mkdir(parents=True, exist_ok=True)
            (raw_dir / f"{date.today()}_{cursor}.json").write_text(json.dumps(payload), encoding="utf-8")
        s = ingest(conn, payload)
        for k in ("inserted", "updated", "duplicate"):
            total[k] += s[k]
        total["accounts"] = max(total["accounts"], s["accounts"])
        total["errors"] += s["errors"]
        cursor = win_end
    from finance import categorize
    categorize.apply_rules(conn)
    db.log_sync(conn, "simplefin", "ok" if not total["errors"] else "warn", json.dumps(total))
    return total
