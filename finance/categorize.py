"""Categorization pipeline (deterministic first, Claude only proposes for leftovers).

1. Explicit rules in config/rules.yaml (regex on description/payee, optional account/amount filters)
2. History: reuse the category most often used for the same normalized payee (learns from Monarch history)
3. Transfer matching: equal-and-opposite amounts between your own accounts within 3 days
Anything still uncategorized shows up in `python -m finance uncategorized` for review.
"""
from __future__ import annotations

import re
from collections import Counter, defaultdict
from datetime import date, timedelta

import yaml

from finance import db

RULES = db.ROOT / "config" / "rules.yaml"

_NOISE = re.compile(
    r"\b(POS|DEBIT|CREDIT|PURCHASE|CARD|ACH|PPD|WEB|ID|CKCD|RECURRING|PAYMENT|AUTHORIZED|ON|\d{2}/\d{2})\b"
    r"|#\S+|\*+|\b\d{4,}\b|x{2,}\d+", re.I)


def normalize_payee(desc: str | None) -> str:
    s = _NOISE.sub(" ", (desc if isinstance(desc, str) else "").upper())
    s = re.sub(r"[^A-Z& ]", " ", s)
    s = " ".join(s.split())
    return " ".join(s.split()[:3])


def load_rules() -> list[dict]:
    if not RULES.exists():
        return []
    rules = yaml.safe_load(RULES.read_text(encoding="utf-8")) or []
    for r in rules:
        r["_re"] = re.compile(r["match"], re.I)
    return rules


def _rule_for(rules, desc, payee, account_id, cents):
    text = f"{desc or ''} {payee or ''}"
    for r in rules:
        if not r["_re"].search(text):
            continue
        if r.get("account") and r["account"] != account_id:
            continue
        if "min" in r and cents / 100 < r["min"]:
            continue
        if "max" in r and cents / 100 > r["max"]:
            continue
        return r
    return None


def history_map(conn) -> dict[str, str]:
    """payee -> dominant category, only where history is consistent (>=2 uses, >=80% agreement)."""
    counts: dict[str, Counter] = defaultdict(Counter)
    for row in conn.execute(
        "SELECT raw_description, payee, category FROM transactions WHERE category IS NOT NULL "
        "AND category_source IN ('monarch','manual','rule','claude')"
    ):
        counts[normalize_payee(row["payee"] or row["raw_description"])][row["category"]] += 1
        if row["payee"]:
            counts[normalize_payee(row["raw_description"])][row["category"]] += 1
    out = {}
    for key, c in counts.items():
        if not key:
            continue
        cat, n = c.most_common(1)[0]
        if n >= 2 and n / sum(c.values()) >= 0.8:
            out[key] = cat
    return out


def payee_aliases(conn) -> dict[str, str]:
    """normalized raw bank text -> clean merchant name, learned from rows that have both (Monarch history)."""
    counts: dict[str, Counter] = defaultdict(Counter)
    for r in conn.execute("SELECT raw_description, payee FROM transactions WHERE payee IS NOT NULL AND raw_description IS NOT NULL"):
        counts[normalize_payee(r["raw_description"])][r["payee"]] += 1
    return {k: c.most_common(1)[0][0] for k, c in counts.items() if k}


def fill_payees(conn) -> int:
    aliases = payee_aliases(conn)
    n = 0
    for t in conn.execute("SELECT id, raw_description FROM transactions WHERE payee IS NULL").fetchall():
        name = aliases.get(normalize_payee(t["raw_description"]))
        if name:
            conn.execute("UPDATE transactions SET payee=? WHERE id=?", (name, t["id"]))
            n += 1
    return n


def apply_rules(conn, recategorize_rules: bool = False) -> dict:
    rules = load_rules()
    stats = Counter()
    stats["payees_filled"] = fill_payees(conn)
    hist = history_map(conn)
    where = "category IS NULL" + (" OR category_source='rule'" if recategorize_rules else "")
    for t in conn.execute(f"SELECT id, account_id, raw_description, payee, amount_cents FROM transactions WHERE {where}").fetchall():
        r = _rule_for(rules, t["raw_description"], t["payee"], t["account_id"], t["amount_cents"])
        if r:
            conn.execute(
                "UPDATE transactions SET category=?, category_source='rule', payee=COALESCE(?, payee), "
                "tags=COALESCE(tags, ?), is_transfer=CASE WHEN ? THEN 1 ELSE is_transfer END WHERE id=?",
                (r.get("category"), r.get("payee"), r.get("tags"), bool(r.get("transfer")), t["id"]),
            )
            stats["rule"] += 1
            continue
        key = normalize_payee(t["payee"] or t["raw_description"])
        if key in hist:
            conn.execute("UPDATE transactions SET category=?, category_source='history' WHERE id=?", (hist[key], t["id"]))
            stats["history"] += 1
    stats["transfers"] = match_transfers(conn)
    return dict(stats)


def match_transfers(conn, days: int = 3, lookback_days: int = 120) -> int:
    """Flag pairs of equal/opposite amounts between two different own accounts as transfers."""
    since = (date.today() - timedelta(days=lookback_days)).isoformat()
    rows = conn.execute(
        "SELECT id, account_id, date, amount_cents FROM transactions "
        "WHERE is_transfer=0 AND pending=0 AND date>=? AND amount_cents<0", (since,)
    ).fetchall()
    n = 0
    for out in rows:
        d = date.fromisoformat(out["date"])
        match = conn.execute(
            """SELECT id FROM transactions WHERE is_transfer=0 AND pending=0 AND account_id<>? AND amount_cents=?
               AND date BETWEEN ? AND ? ORDER BY ABS(julianday(date)-julianday(?)) LIMIT 1""",
            (out["account_id"], -out["amount_cents"], (d - timedelta(days=days)).isoformat(),
             (d + timedelta(days=days)).isoformat(), out["date"]),
        ).fetchone()
        if match:
            conn.execute("UPDATE transactions SET is_transfer=1 WHERE id IN (?,?)", (out["id"], match["id"]))
            conn.execute("UPDATE transactions SET category=COALESCE(category,'Transfer') WHERE id IN (?,?)",
                         (out["id"], match["id"]))
            n += 1
    return n


def set_category(conn, tx_ids: list[int], category: str, source: str = "manual") -> int:
    q = f"UPDATE transactions SET category=?, category_source=? WHERE id IN ({','.join('?' * len(tx_ids))})"
    return conn.execute(q, [category, source, *tx_ids]).rowcount


def add_rule(match: str, category: str, payee: str | None = None, transfer: bool = False) -> None:
    rules = yaml.safe_load(RULES.read_text(encoding="utf-8")) if RULES.exists() else []
    rules = rules or []
    rule = {"match": match, "category": category}
    if payee:
        rule["payee"] = payee
    if transfer:
        rule["transfer"] = True
    rules.append(rule)
    RULES.write_text(yaml.safe_dump(rules, sort_keys=False), encoding="utf-8")
