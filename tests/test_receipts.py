import io

import pytest

from finance import db, receipts as R


def _tx(conn, amount_cents, date="2026-11-20", desc="TARGET 1234", payee="Target", cat="Shopping", ext=None):
    acct = db.ensure_account(conn, "file", "card", name="Card")
    db.insert_transaction(conn, account_id=acct, date=date, amount_cents=amount_cents, raw_description=desc, payee=payee,
                          category=cat, category_source="monarch", source="file", external_id=ext or f"{desc}{date}{amount_cents}")
    return conn.execute("SELECT MAX(id) FROM transactions").fetchone()[0]


RECEIPT = {"merchant": "Target", "date": "2026-11-19", "total": 45.66, "tax": 2.01, "items": [
    {"name": "Milk", "amount": 4.29, "category": "Groceries"}, {"name": "Bananas", "amount": 1.87, "category": "Groceries"},
    {"name": "Paper towels", "amount": 12.99, "category": "Shopping"}, {"name": "Dog food", "amount": 24.50, "category": "Pets"}]}


def test_allocate_is_exact_and_proportional():
    a = R.allocate([429, 187, 1299, 2450], 4566)
    assert sum(a) == 4566 and a[3] > a[2] > a[0] > a[1]
    assert R.allocate([0, 0], 101) in ([51, 50], [50, 51])
    assert R.allocate([], 100) == []


def test_match_apply_split_and_undo(conn):
    other = _tx(conn, -4566, date="2026-11-01", payee="Kroger", desc="KROGER")  # same amount, out of date window
    tid = _tx(conn, -4566)
    rid = R.save_receipt(conn, source="photo", parsed=RECEIPT)
    assert R.auto_match(conn, rid) == tid
    out = R.apply(conn, rid)
    assert out["by_category"] == pytest.approx({"Pets": 25.63, "Shopping": 13.59, "Groceries": 6.44}, abs=0.02)
    kids = conn.execute("SELECT category, amount_cents FROM transactions WHERE split_of=?", (tid,)).fetchall()
    assert sum(k[1] for k in kids) == -4566 and {k[0] for k in kids} == {"Pets", "Shopping", "Groceries"}
    assert conn.execute("SELECT excluded FROM transactions WHERE id=?", (tid,)).fetchone()[0] == 1
    assert R.receipt_for_tx(conn, conn.execute("SELECT id FROM transactions WHERE split_of=? LIMIT 1", (tid,)).fetchone()[0]) == rid
    d = R.items_for(conn, "Pets", "2026-11-01", "2026-11-30")
    assert d["items"][0]["name"] == "Dog food" and d["spent"] == pytest.approx(d["itemized"])
    # re-apply after editing is idempotent: still one set of split parts
    R.apply(conn, rid)
    assert conn.execute("SELECT COUNT(*) FROM transactions WHERE split_of=?", (tid,)).fetchone()[0] == 3
    R.unapply(conn, rid)
    assert conn.execute("SELECT COUNT(*) FROM transactions WHERE split_of=?", (tid,)).fetchone()[0] == 0
    row = conn.execute("SELECT excluded, category FROM transactions WHERE id=?", (tid,)).fetchone()
    assert tuple(row) == (0, "Shopping")
    assert other != tid


def test_single_category_receipt_recategorizes_and_tip_is_spread(conn):
    tid = _tx(conn, -6000, payee="Olive Garden", desc="OLIVE GARDEN", cat=None)
    rid = R.save_receipt(conn, source="photo", parsed={"merchant": "Olive Garden", "date": "2026-11-20", "total": 50.00,
                                                        "items": [{"name": "Pasta", "amount": 20, "category": "Restaurants & Bars"},
                                                                  {"name": "Salad", "amount": 25, "category": "Restaurants & Bars"}]})
    assert R.auto_match(conn, rid) is None  # $60 charged incl. tip: needs the user to pick
    c = R.candidates(conn, rid)
    assert c and c[0]["id"] == tid and c[0]["merchant_match"]
    R.update(conn, rid, tx_id=tid)
    R.apply(conn, rid)
    assert conn.execute("SELECT category FROM transactions WHERE id=?", (tid,)).fetchone()[0] == "Restaurants & Bars"
    assert sum(i["alloc"] for i in R.get(conn, rid)["items"]) == pytest.approx(60)
    R.delete(conn, rid)
    assert conn.execute("SELECT category FROM transactions WHERE id=?", (tid,)).fetchone()[0] is None


def test_discount_line_shrinks_items(conn):
    tid = _tx(conn, -900)
    rid = R.save_receipt(conn, source="photo", parsed={"merchant": "Target", "date": "2026-11-20", "total": 9, "items": [
        {"name": "A", "amount": 5, "category": "Groceries"}, {"name": "B", "amount": 5, "category": "Shopping"},
        {"name": "Coupon", "amount": -1, "category": None}]})
    R.auto_match(conn, rid)
    assert R.apply(conn, rid)["by_category"] == {"Groceries": 4.5, "Shopping": 4.5}


AMAZON_CSV = """Website,Order ID,Order Date,Currency,Unit Price,Total Owed,Quantity,Order Status,Ship Date,Product Name
Amazon.com,111-1,2026-11-10T10:00:00Z,USD,10.00,10.70,1,Closed,2026-11-11T08:00:00Z,USB cable
Amazon.com,111-1,2026-11-10T10:00:00Z,USD,20.00,21.40,1,Closed,2026-11-11T08:00:00Z,Dog chew toy
Amazon.com,111-1,2026-11-10T10:00:00Z,USD,5.00,5.35,1,Closed,2026-11-13T08:00:00Z,Batteries
Amazon.com,222-2,2026-11-12T10:00:00Z,USD,9.00,9.63,1,Cancelled,Not Available,Nope
"""


def test_amazon_import_groups_by_shipment_and_matches(conn):
    t1 = _tx(conn, -3210, date="2026-11-12", payee="Amazon", desc="AMZN Mktp US*1")
    t2 = _tx(conn, -535, date="2026-11-14", payee="Amazon", desc="AMZN Mktp US*2")
    ships = R.parse_amazon_csv(AMAZON_CSV)
    assert sorted(s["total_cents"] for s in ships) == [535, 3210]
    r = R.import_amazon(conn, AMAZON_CSV, since="2026-01-01")
    assert r["new"] == 2 and r["matched_new"] == 2
    assert R.import_amazon(conn, AMAZON_CSV, since="2026-01-01")["new"] == 0  # re-upload is safe
    items = R.uncategorized_items(conn)
    assert len(items) == 3
    for iid, name in items:
        conn.execute("UPDATE line_items SET category=? WHERE id=?", ("Pets" if "Dog" in name else "Shopping", iid))
    rev = R.amazon_review(conn)
    assert len(rev["ready"]) == 2
    assert {(m["from"], m["to"]) for m in rev["moves"]} == {("Shopping", "Shopping"), ("Shopping", "Pets")}
    for rid in rev["ready"]:
        R.apply(conn, rid)
    assert conn.execute("SELECT COUNT(*) FROM transactions WHERE split_of=?", (t1,)).fetchone()[0] == 2
    assert conn.execute("SELECT category FROM transactions WHERE id=?", (t2,)).fetchone()[0] == "Shopping"


def test_amazon_rejects_other_csv():
    with pytest.raises(ValueError):
        R.parse_amazon_csv("Date,Amount\n2026-01-01,5\n")


def test_prepare_upload_normalizes_images_and_rejects_junk():
    from PIL import Image
    buf = io.BytesIO(); Image.new("RGB", (3000, 1000), "white").save(buf, "PNG")
    data, mime, ext = R.prepare_upload(buf.getvalue(), "image/png")
    assert mime == "image/jpeg" and ext == ".jpg" and Image.open(io.BytesIO(data)).size == (2000, 667)
    with pytest.raises(ValueError):
        R.prepare_upload(b"not an image", "image/jpeg")
    assert R.prepare_upload(b"%PDF-1.4 ...", "application/pdf")[1] == "application/pdf"
