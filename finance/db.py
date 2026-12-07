"""SQLite storage. All money is stored as integer cents to avoid float drift."""
from __future__ import annotations

import hashlib
import os
import sqlite3
from contextlib import contextmanager
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DB_PATH = Path(os.environ.get("FINANCE_DB", ROOT / "data" / "finance.db"))

SCHEMA = """
CREATE TABLE IF NOT EXISTS accounts (
    id            TEXT PRIMARY KEY,          -- internal stable id
    name          TEXT NOT NULL,
    institution   TEXT,
    type          TEXT NOT NULL DEFAULT 'depository', -- depository|credit|investment|retirement|loan|mortgage|property|vehicle|other
    subtype       TEXT,
    currency      TEXT NOT NULL DEFAULT 'USD',
    is_asset      INTEGER NOT NULL DEFAULT 1,
    hidden        INTEGER NOT NULL DEFAULT 0,
    closed        INTEGER NOT NULL DEFAULT 0,
    notes         TEXT
);

-- Maps an external source's account id to our internal account (lets Monarch + SimpleFIN + files share one account)
CREATE TABLE IF NOT EXISTS account_links (
    source        TEXT NOT NULL,             -- simplefin|monarch|file|manual
    external_id   TEXT NOT NULL,
    account_id    TEXT NOT NULL REFERENCES accounts(id),
    PRIMARY KEY (source, external_id)
);

CREATE TABLE IF NOT EXISTS balances (
    account_id    TEXT NOT NULL REFERENCES accounts(id),
    date          TEXT NOT NULL,             -- YYYY-MM-DD
    balance_cents INTEGER NOT NULL,          -- signed as reported; liabilities negative
    available_cents INTEGER,
    source        TEXT NOT NULL,
    PRIMARY KEY (account_id, date)
);

CREATE TABLE IF NOT EXISTS transactions (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    account_id      TEXT NOT NULL REFERENCES accounts(id),
    date            TEXT NOT NULL,
    amount_cents    INTEGER NOT NULL,        -- negative = money out
    raw_description TEXT,
    payee           TEXT,
    category        TEXT,
    category_source TEXT,                    -- monarch|rule|manual|claude
    notes           TEXT,
    tags            TEXT,
    pending         INTEGER NOT NULL DEFAULT 0,
    is_transfer     INTEGER NOT NULL DEFAULT 0,
    excluded        INTEGER NOT NULL DEFAULT 0, -- hide from budgets/cashflow
    source          TEXT NOT NULL,
    external_id     TEXT,
    fingerprint     TEXT NOT NULL,           -- account|date|amount|desc hash for cross-source dedupe
    created_at      TEXT NOT NULL DEFAULT (datetime('now')),
    UNIQUE (source, external_id)
);
CREATE INDEX IF NOT EXISTS ix_tx_date ON transactions(date);
CREATE INDEX IF NOT EXISTS ix_tx_acct ON transactions(account_id, date);
CREATE INDEX IF NOT EXISTS ix_tx_fp ON transactions(fingerprint);
CREATE INDEX IF NOT EXISTS ix_tx_cat ON transactions(category);

-- When a transaction from source B is recognised as the same as an existing row from source A,
-- we record an alias instead of inserting a duplicate. One alias per (row, source).
CREATE TABLE IF NOT EXISTS tx_aliases (
    source         TEXT NOT NULL,
    external_id    TEXT NOT NULL,
    transaction_id INTEGER NOT NULL REFERENCES transactions(id),
    PRIMARY KEY (source, external_id)
);

CREATE TABLE IF NOT EXISTS categories (
    name        TEXT PRIMARY KEY,
    group_name  TEXT,
    kind        TEXT NOT NULL DEFAULT 'expense'  -- income|expense|transfer
);

CREATE TABLE IF NOT EXISTS holdings (
    account_id   TEXT NOT NULL REFERENCES accounts(id),
    as_of        TEXT NOT NULL,
    symbol       TEXT,
    description  TEXT,
    shares       REAL,
    cost_basis_cents   INTEGER,
    market_value_cents INTEGER,
    asset_class  TEXT,
    source       TEXT NOT NULL,
    PRIMARY KEY (account_id, as_of, symbol, description)
);

CREATE TABLE IF NOT EXISTS budgets (
    month        TEXT NOT NULL,             -- YYYY-MM
    category     TEXT NOT NULL,
    amount_cents INTEGER NOT NULL,
    PRIMARY KEY (month, category)
);

CREATE TABLE IF NOT EXISTS goals (
    name          TEXT PRIMARY KEY,
    target_cents  INTEGER NOT NULL,
    target_date   TEXT,
    account_id    TEXT,
    priority      INTEGER DEFAULT 1,
    notes         TEXT
);

CREATE TABLE IF NOT EXISTS sync_log (
    id        INTEGER PRIMARY KEY AUTOINCREMENT,
    source    TEXT NOT NULL,
    ran_at    TEXT NOT NULL DEFAULT (datetime('now')),
    status    TEXT NOT NULL,
    detail    TEXT
);

CREATE TABLE IF NOT EXISTS scenarios (
    id        INTEGER PRIMARY KEY AUTOINCREMENT,
    kind      TEXT NOT NULL,
    created_at TEXT NOT NULL DEFAULT (datetime('now')),
    inputs    TEXT NOT NULL,
    outputs   TEXT NOT NULL
);

-- Saved what-if analyses (finance/studies.py): job offers, cash changes. Inputs stay in this local DB.
CREATE TABLE IF NOT EXISTS studies (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    kind       TEXT NOT NULL,
    title      TEXT NOT NULL,
    inputs     TEXT NOT NULL,
    result     TEXT,
    notes      TEXT,
    created_at TEXT NOT NULL DEFAULT (datetime('now')),
    updated_at TEXT NOT NULL DEFAULT (datetime('now'))
);

-- Spending view: excludes transfers, hidden/excluded rows and pending items
CREATE VIEW IF NOT EXISTS v_cashflow AS
SELECT t.*, substr(t.date,1,7) AS month,
       COALESCE(c.kind, CASE WHEN t.amount_cents > 0 THEN 'income' ELSE 'expense' END) AS kind,
       c.group_name
FROM transactions t
JOIN accounts a ON a.id = t.account_id
LEFT JOIN categories c ON c.name = t.category
WHERE t.is_transfer = 0 AND t.excluded = 0 AND t.pending = 0 AND a.hidden = 0
  AND COALESCE(c.kind,'') <> 'transfer';

-- Latest balance per account
CREATE VIEW IF NOT EXISTS v_latest_balance AS
SELECT a.*, b.date AS balance_date, b.balance_cents
FROM accounts a
JOIN balances b ON b.account_id = a.id
WHERE b.date = (SELECT MAX(date) FROM balances b2 WHERE b2.account_id = a.id);
"""


def connect(path: Path | str | None = None, readonly: bool = False) -> sqlite3.Connection:
    p = Path(path or DB_PATH)
    if readonly:
        conn = sqlite3.connect(f"file:{p.as_posix()}?mode=ro", uri=True, check_same_thread=False)
    else:
        p.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(p, check_same_thread=False)
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA foreign_keys=ON")
    conn.row_factory = sqlite3.Row
    return conn


PLANNED = """
CREATE TABLE IF NOT EXISTS planned_expenses (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    name          TEXT NOT NULL,
    amount_cents  INTEGER NOT NULL,          -- full expected cost
    target_date   TEXT NOT NULL,             -- YYYY-MM-DD when the money leaves
    category      TEXT,
    saved_cents   INTEGER NOT NULL DEFAULT 0, -- already set aside for it
    repeat_months INTEGER,                    -- e.g. 12 for annual insurance; NULL = one-off
    financed      INTEGER NOT NULL DEFAULT 0,
    loan_rate     REAL, loan_years REAL, down_cents INTEGER,
    priority      INTEGER NOT NULL DEFAULT 2, -- 1 must, 2 should, 3 nice-to-have
    status        TEXT NOT NULL DEFAULT 'planned', -- planned|done|cancelled
    notes         TEXT
);
"""

# Itemized detail behind a card charge: a photographed receipt or an Amazon shipment.
RECEIPTS = """
CREATE TABLE IF NOT EXISTS receipts (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    source       TEXT NOT NULL,              -- photo|pdf|amazon
    file         TEXT,                       -- data/receipts/<name>, if uploaded
    merchant     TEXT,
    date         TEXT,
    total_cents  INTEGER,                    -- what the receipt says was paid (positive)
    tax_cents    INTEGER,
    order_id     TEXT,                       -- amazon: "<order id>|<ship date>"
    tx_id        INTEGER,                    -- the matched card/bank charge (transactions.id; parent if split)
    status       TEXT NOT NULL DEFAULT 'unmatched',     -- unmatched|matched|applied
    orig_category TEXT,                      -- the charge's category before items were applied (for undo)
    raw          TEXT,
    uploaded_by  TEXT,
    created_at   TEXT NOT NULL DEFAULT (datetime('now')),
    UNIQUE (source, order_id)
);
CREATE INDEX IF NOT EXISTS ix_receipt_tx ON receipts(tx_id);
CREATE TABLE IF NOT EXISTS line_items (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    receipt_id   INTEGER NOT NULL REFERENCES receipts(id) ON DELETE CASCADE,
    position     INTEGER NOT NULL DEFAULT 0,
    name         TEXT NOT NULL,
    qty          REAL,
    amount_cents INTEGER NOT NULL,           -- item price on the receipt (positive)
    category     TEXT,
    alloc_cents  INTEGER                     -- share of the actual charge incl. tax/fees/tip (positive), set on apply
);
CREATE INDEX IF NOT EXISTS ix_li_receipt ON line_items(receipt_id);
"""


def _columns(conn, table) -> set[str]:
    return {r[1] for r in conn.execute(f"PRAGMA table_info({table})")}


def init(conn: sqlite3.Connection) -> None:
    conn.executescript(SCHEMA)
    conn.executescript(PLANNED)
    conn.executescript(RECEIPTS)
    cols = _columns(conn, "transactions")
    if "reviewed" not in cols:
        conn.execute("ALTER TABLE transactions ADD COLUMN reviewed INTEGER NOT NULL DEFAULT 0")
        # history that a human already categorized in Monarch counts as reviewed
        conn.execute("UPDATE transactions SET reviewed=1 WHERE category_source IN ('monarch','manual')")
    if "split_of" not in cols:
        conn.execute("ALTER TABLE transactions ADD COLUMN split_of INTEGER")
    conn.commit()


def split_transaction(conn, tx_id: int, parts: list[tuple[float, str, str | None]]) -> list[int]:
    """Split one transaction into parts [(amount_dollars_signed, category, note), ...] that must sum to it.
    The parent is kept (excluded from reports) so a re-sync never resurrects it; children carry the detail."""
    parent = conn.execute("SELECT * FROM transactions WHERE id=?", (tx_id,)).fetchone()
    if parent is None:
        raise ValueError(f"No transaction {tx_id}")
    cents = [to_cents(a) for a, _, _ in parts]
    if sum(cents) != parent["amount_cents"]:
        raise ValueError(f"Parts sum to {sum(cents)/100:.2f}, transaction is {parent['amount_cents']/100:.2f}")
    conn.execute("DELETE FROM transactions WHERE split_of=?", (tx_id,))
    ids = []
    for i, ((_, cat, note), c) in enumerate(zip(parts, cents)):
        cur = conn.execute(
            """INSERT INTO transactions (account_id, date, amount_cents, raw_description, payee, category, category_source,
                   notes, pending, is_transfer, source, external_id, fingerprint, reviewed, split_of)
               VALUES (?,?,?,?,?,?, 'manual', ?, 0, 0, 'split', ?, ?, 1, ?)""",
            (parent["account_id"], parent["date"], c, parent["raw_description"], parent["payee"], cat, note,
             f"{tx_id}:{i}", fingerprint(parent["account_id"], parent["date"], c, f"split{tx_id}:{i}"), tx_id))
        ids.append(cur.lastrowid)
    conn.execute("UPDATE transactions SET excluded=1, reviewed=1, notes=COALESCE(notes,'') || ' [split]' WHERE id=?", (tx_id,))
    return ids


def unsplit_transaction(conn, tx_id: int) -> None:
    conn.execute("DELETE FROM transactions WHERE split_of=?", (tx_id,))
    conn.execute("UPDATE transactions SET excluded=0, notes=REPLACE(notes,' [split]','') WHERE id=?", (tx_id,))


@contextmanager
def session(path: Path | str | None = None):
    conn = connect(path)
    init(conn)
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def to_cents(value) -> int:
    """Parse '1,234.56', '-12.3', 12.3, '(45.00)' into integer cents without float error."""
    from decimal import Decimal, ROUND_HALF_UP

    if value is None or value == "":
        return 0
    s = str(value).strip().replace(",", "").replace("$", "")
    neg = s.startswith("(") and s.endswith(")")
    s = s.strip("()")
    d = Decimal(s).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    cents = int(d * 100)
    return -cents if neg else cents


def fingerprint(account_id: str, date: str, amount_cents: int, desc: str | None) -> str:
    norm = " ".join((desc or "").upper().split())[:40]
    return hashlib.sha1(f"{account_id}|{date}|{amount_cents}|{norm}".encode()).hexdigest()


def ensure_account(conn, source: str, external_id: str, **fields) -> str:
    """Return internal account id for (source, external_id), creating it if needed."""
    row = conn.execute(
        "SELECT account_id FROM account_links WHERE source=? AND external_id=?", (source, external_id)
    ).fetchone()
    if row:
        return row["account_id"]
    acct_id = fields.pop("id", None) or f"{source}:{external_id}"
    cols = ["id", "name"] + [k for k in fields if k != "name"]
    vals = [acct_id, fields.get("name") or external_id] + [fields[k] for k in fields if k != "name"]
    conn.execute(
        f"INSERT OR IGNORE INTO accounts ({','.join(cols)}) VALUES ({','.join('?' * len(cols))})", vals
    )
    conn.execute(
        "INSERT INTO account_links (source, external_id, account_id) VALUES (?,?,?)",
        (source, external_id, acct_id),
    )
    return acct_id


def link_account(conn, source: str, external_id: str, account_id: str) -> None:
    """Point an external account at an existing internal account (used to merge Monarch history into SimpleFIN accounts)."""
    conn.execute(
        "INSERT OR REPLACE INTO account_links (source, external_id, account_id) VALUES (?,?,?)",
        (source, external_id, account_id),
    )


def upsert_balance(conn, account_id, date, balance_cents, source, available_cents=None):
    conn.execute(
        """INSERT INTO balances (account_id, date, balance_cents, available_cents, source)
           VALUES (?,?,?,?,?)
           ON CONFLICT(account_id, date) DO UPDATE SET
             balance_cents=excluded.balance_cents, available_cents=excluded.available_cents, source=excluded.source""",
        (account_id, date, balance_cents, available_cents, source),
    )


def insert_transaction(conn, *, account_id, date, amount_cents, raw_description, source, external_id=None,
                       payee=None, category=None, category_source=None, notes=None, tags=None,
                       pending=0, is_transfer=0, dedupe_across_sources=True) -> str:
    """Insert one transaction. Returns 'inserted' | 'updated' | 'duplicate'.

    - Same (source, external_id) -> update mutable fields (pending flips, description fixes), never category.
    - Different source but same fingerprint -> treat as duplicate (e.g. Monarch history overlapping SimpleFIN).
    """
    fp = fingerprint(account_id, date, amount_cents, raw_description)
    ext = external_id or fp
    if conn.execute("SELECT 1 FROM tx_aliases WHERE source=? AND external_id=?", (source, ext)).fetchone():
        return "duplicate"
    existing = conn.execute(
        "SELECT id FROM transactions WHERE source=? AND external_id=?", (source, ext)
    ).fetchone()
    if existing:
        conn.execute(
            "UPDATE transactions SET date=?, amount_cents=?, raw_description=?, pending=?, fingerprint=? WHERE id=?",
            (date, amount_cents, raw_description, pending, fp, existing["id"]),
        )
        return "updated"
    if dedupe_across_sources and not pending:
        match = _cross_source_match(conn, account_id, date, amount_cents, source)
        if match:
            conn.execute("INSERT INTO tx_aliases (source, external_id, transaction_id) VALUES (?,?,?)",
                         (source, ext, match))
            # Keep the richer data: an incoming human/Monarch category beats a missing or auto-guessed one.
            if category:
                conn.execute(
                    """UPDATE transactions SET category=?, category_source=?, payee=COALESCE(payee, ?),
                           notes=COALESCE(notes, ?), tags=COALESCE(tags, ?), is_transfer=MAX(is_transfer, ?),
                       reviewed=CASE WHEN ? IN ('monarch','manual') THEN 1 ELSE reviewed END
                       WHERE id=? AND (category IS NULL OR category_source IN ('history','rule'))""",
                    (category, category_source, payee, notes, tags, is_transfer, category_source, match),
                )
            return "duplicate"
    conn.execute(
        """INSERT INTO transactions (account_id, date, amount_cents, raw_description, payee, category,
               category_source, notes, tags, pending, is_transfer, source, external_id, fingerprint, reviewed)
           VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
        (account_id, date, amount_cents, raw_description, payee, category, category_source, notes, tags,
         pending, is_transfer, source, ext, fp, 1 if category_source in ("monarch", "manual") else 0),
    )
    return "inserted"


def _cross_source_match(conn, account_id, date, amount_cents, source) -> int | None:
    """Find an unclaimed row from a different source: same account, same amount, date within +/-4 days.

    Descriptions differ between Monarch (cleaned) and banks (raw), so we match on amount + date window,
    preferring the closest date. A row already aliased by this source can't be claimed twice, so two
    genuine $5.00 coffees on consecutive days stay two transactions.
    """
    from datetime import date as d, timedelta

    dt = d.fromisoformat(date)
    lo, hi = (dt - timedelta(days=4)).isoformat(), (dt + timedelta(days=4)).isoformat()
    row = conn.execute(
        """SELECT t.id FROM transactions t
           WHERE t.account_id=? AND t.amount_cents=? AND t.date BETWEEN ? AND ? AND t.source<>?
             AND t.pending=0
             AND NOT EXISTS (SELECT 1 FROM tx_aliases a WHERE a.transaction_id=t.id AND a.source=?)
           ORDER BY ABS(julianday(t.date) - julianday(?)) LIMIT 1""",
        (account_id, amount_cents, lo, hi, source, source, date),
    ).fetchone()
    return row["id"] if row else None


def merge_accounts(conn, from_id: str, into_id: str) -> dict:
    """Fold account `from_id` into `into_id` (e.g. Monarch history into the live SimpleFIN account).

    Overlapping transactions are de-duplicated: the live row is kept, and it inherits the
    category/payee/notes of the historical row it replaces.
    """
    if not conn.execute("SELECT 1 FROM accounts WHERE id=?", (into_id,)).fetchone():
        raise ValueError(f"Target account {into_id!r} does not exist")
    stats = {"moved": 0, "deduped": 0}
    rows = conn.execute("SELECT * FROM transactions WHERE account_id=? ORDER BY date", (from_id,)).fetchall()
    for r in rows:
        match = None if r["pending"] else _cross_source_match(conn, into_id, r["date"], r["amount_cents"], r["source"])
        if match:
            conn.execute(
                """UPDATE transactions SET category=COALESCE(?, category), category_source=COALESCE(?, category_source),
                       payee=COALESCE(payee, ?), notes=COALESCE(notes, ?), tags=COALESCE(tags, ?),
                       reviewed=MAX(reviewed, ?)
                   WHERE id=? AND (category IS NULL OR category_source IN ('history','rule'))""",
                (r["category"], r["category_source"], r["payee"], r["notes"], r["tags"], r["reviewed"], match),
            )
            conn.execute("INSERT OR IGNORE INTO tx_aliases (source, external_id, transaction_id) VALUES (?,?,?)",
                         (r["source"], r["external_id"], match))
            conn.execute("UPDATE tx_aliases SET transaction_id=? WHERE transaction_id=?", (match, r["id"]))
            conn.execute("DELETE FROM transactions WHERE id=?", (r["id"],))
            stats["deduped"] += 1
        else:
            conn.execute("UPDATE transactions SET account_id=? WHERE id=?", (into_id, r["id"]))
            stats["moved"] += 1
    # balances: keep the live source's reading when both exist for a date
    conn.execute("""INSERT OR IGNORE INTO balances (account_id, date, balance_cents, available_cents, source)
                    SELECT ?, date, balance_cents, available_cents, source FROM balances WHERE account_id=?""",
                 (into_id, from_id))
    conn.execute("DELETE FROM balances WHERE account_id=?", (from_id,))
    conn.execute("UPDATE OR IGNORE holdings SET account_id=? WHERE account_id=?", (into_id, from_id))
    conn.execute("DELETE FROM holdings WHERE account_id=?", (from_id,))
    conn.execute("UPDATE account_links SET account_id=? WHERE account_id=?", (into_id, from_id))
    conn.execute("DELETE FROM accounts WHERE id=?", (from_id,))
    return stats


def log_sync(conn, source, status, detail=""):
    conn.execute("INSERT INTO sync_log (source, status, detail) VALUES (?,?,?)", (source, status, detail))
