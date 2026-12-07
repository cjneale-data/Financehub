"""Local JSON API over the finance engine, plus the built web app.

Run:  python -m finance app        (http://127.0.0.1:8600)
Security: binds to 127.0.0.1 only; rejects foreign Host headers (DNS rebinding) and requires an
X-CFO header on every write (a page on another site can't send it without a CORS preflight we never allow).
"""
from __future__ import annotations

import html
import json
import math
import re
import sys
from datetime import date, timedelta
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import numpy as np
import pandas as pd
import yaml
from fastapi import Depends, FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.middleware.trustedhost import TrustedHostMiddleware
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from api import ask as chat
from finance import advisor, categorize, db, planning, problems, studies
from finance import receipts as RC
from finance.analytics import core as A
from finance.forecast import core as F
from finance.scenarios import core as S

DIST = db.ROOT / "web" / "dist"
# Personal settings (app name, extra hostnames such as your private Tailscale name "mypc.tailXXXX.ts.net")
# live in the gitignored config/app.yaml. See config/examples/app.yaml.
_APPCFG = db.ROOT / "config" / "app.yaml"
_settings = (yaml.safe_load(_APPCFG.read_text(encoding="utf-8")) or {}) if _APPCFG.exists() else {}
APP_NAME = _settings.get("app_name") or "Finance Hub"
_extra = _settings.get("allowed_hosts") or []
app = FastAPI(title=APP_NAME, docs_url=None, redoc_url=None, openapi_url=None)
app.add_middleware(TrustedHostMiddleware, allowed_hosts=["127.0.0.1", "localhost", *_extra])

_c = db.connect()
db.init(_c)
chat.init(_c)
_c.close()


@app.middleware("http")
async def write_guard(request: Request, call_next):
    if request.method not in ("GET", "HEAD", "OPTIONS") and request.headers.get("x-cfo") != "1":
        return JSONResponse({"detail": "missing X-CFO header"}, status_code=403)
    return await call_next(request)


def conn():
    c = db.connect()
    try:
        yield c
    finally:
        c.close()


# ------------------------------------------------------------------ json helpers

def clean(o: Any):
    if isinstance(o, pd.DataFrame):
        return json.loads(o.to_json(orient="records", date_format="iso"))
    if isinstance(o, pd.Series):
        return clean(o.to_dict())
    if isinstance(o, dict):
        return {str(k): clean(v) for k, v in o.items()}
    if isinstance(o, (list, tuple)):
        return [clean(v) for v in o]
    if isinstance(o, (np.integer,)):
        return int(o)
    if isinstance(o, (np.floating, float)):
        f = float(o)
        return None if math.isnan(f) or math.isinf(f) else round(f, 2)
    if isinstance(o, (np.bool_,)):
        return bool(o)
    if isinstance(o, (date, pd.Timestamp)):
        return o.isoformat()[:10]
    return o


def rows(c, sql, params=()):
    return [dict(r) for r in c.execute(sql, params).fetchall()]


# ------------------------------------------------------------------ overview

@app.get("/api/summary")
def summary(c=Depends(conn)):
    nw = A.net_worth_summary(c)
    last = c.execute("SELECT ran_at, status FROM sync_log ORDER BY id DESC LIMIT 1").fetchone()
    return clean({
        "net_worth": nw, "emergency": A.emergency_fund_months(c), "safe_to_spend": planning.safe_to_spend(c),
        "to_review": c.execute("SELECT COUNT(*) FROM transactions WHERE reviewed=0 AND pending=0 AND excluded=0").fetchone()[0],
        "last_sync": dict(last) if last else None, "today": date.today().isoformat(),
    })


@app.get("/api/categories")
def categories(c=Depends(conn)):
    return rows(c, "SELECT name, group_name, kind FROM categories ORDER BY group_name, name")


@app.get("/api/accounts")
def accounts(c=Depends(conn)):
    df = A.accounts_snapshot(c)
    return clean(df[df.hidden == 0] if not df.empty else df)


@app.get("/api/upcoming")
def upcoming(days: int = 14, c=Depends(conn)):
    ub = planning.upcoming_bills(c, days)
    out = clean(ub)
    bal = planning.spendable_cash(c)
    for r in out:
        bal += r["amount"] or 0
        r["balance_after"] = round(bal, 2)
    return out


@app.get("/api/anomalies")
def anomalies(c=Depends(conn)):
    return clean(A.anomalies(c))


@app.get("/api/budget")
def budget(month: str | None = None, c=Depends(conn)):
    month = month or date.today().strftime("%Y-%m")
    bva = A.budget_vs_actual(c, month)
    groups = dict(c.execute("SELECT name, group_name FROM categories").fetchall())
    bva["group"] = bva.category.map(groups).fillna("Other")
    hist = A.category_monthly(c, 6)
    avg6 = hist.mean(axis=1) if not hist.empty else pd.Series(dtype=float)
    bva["avg_6mo"] = bva.category.map(avg6).fillna(0)
    days = pd.Period(month).days_in_month
    elapsed = (date.today().day / days) if month == date.today().strftime("%Y-%m") else (1.0 if month < date.today().strftime("%Y-%m") else 0.0)
    months = [r[0] for r in c.execute("SELECT DISTINCT substr(date,1,7) FROM transactions ORDER BY 1 DESC LIMIT 24")]
    return clean({"month": month, "elapsed": elapsed, "rows": bva, "months": months})


class BudgetLine(BaseModel):
    category: str
    amount: float


@app.put("/api/budget")
def save_budget(lines: list[BudgetLine]):
    """Updates amounts only; keeps each category's variability / rollover settings from budget.yaml."""
    bud = A.load_budget()
    exp = dict(bud.get("expenses") or {})
    for ln in lines:
        old = exp.get(ln.category)
        old = old if isinstance(old, dict) else ({"amount": old} if old is not None else {})
        if ln.amount <= 0 and not old.get("rollover"):
            exp.pop(ln.category, None)
        else:
            exp[ln.category] = {**old, "amount": round(max(ln.amount, 0), 2), "variability": old.get("variability", "flexible")}
    bud["expenses"] = exp
    (db.ROOT / "config" / "budget.yaml").write_text("# Monthly budget. Edited from the app.\n" + yaml.safe_dump(bud, sort_keys=False),
                                                    encoding="utf-8")
    return {"ok": True}


@app.get("/api/cashflow")
def cashflow(months: int = 12, c=Depends(conn)):
    return clean(A.monthly_cashflow(c, months))


@app.get("/api/spending")
def spending(month: str, c=Depends(conn)):
    return clean(A.spending_by_category(c, f"{month}-01", f"{month}-31"))


@app.get("/api/networth")
def networth(c=Depends(conn)):
    start = (pd.Timestamp(date.today()) - pd.DateOffset(years=2)).date().isoformat()
    return clean(A.net_worth_history(c, start))


@app.get("/api/recurring")
def recurring(c=Depends(conn)):
    rec = A.detect_recurring(c)
    return clean(rec.drop(columns=["tx_ids"]) if not rec.empty else rec)


# ------------------------------------------------------------------ transactions

TX_SQL = """SELECT t.id, t.date, t.account_id, a.name AS account, t.amount_cents/100.0 AS amount, t.payee, t.raw_description,
                   t.category, c.group_name, t.notes, t.excluded, t.is_transfer, t.reviewed, t.pending, t.category_source,
                   t.split_of, (SELECT r.id FROM receipts r WHERE r.tx_id=COALESCE(t.split_of, t.id) LIMIT 1) AS receipt_id
            FROM transactions t JOIN accounts a ON a.id=t.account_id LEFT JOIN categories c ON c.name=t.category"""


@app.get("/api/transactions")
def transactions(q: str = "", category: str = "", account: str = "", days: int = 90, review: bool = False,
                 hidden: bool = False, limit: int = 500, month: str = "", c=Depends(conn)):
    where, p = [], []
    if month:
        where.append("t.date BETWEEN ? AND ? AND t.excluded=0"); p += [f"{month}-01", f"{month}-31"]
    elif review:
        where.append("t.reviewed=0 AND t.pending=0 AND t.excluded=0")
    else:
        where.append("t.date >= date('now', ?)"); p.append(f"-{int(days)} days")
        if not hidden:
            where.append("t.excluded=0")
    if q:
        where.append("(t.raw_description LIKE ? OR t.payee LIKE ? OR t.notes LIKE ? OR t.category LIKE ?)"); p += [f"%{q}%"] * 4
    if category == "__none__":
        where.append("t.category IS NULL AND t.is_transfer=0")
    elif category:
        where.append("t.category=?"); p.append(category)
    if account:
        where.append("t.account_id=?"); p.append(account)
    out = rows(c, f"{TX_SQL} WHERE {' AND '.join(where)} ORDER BY t.date DESC, t.id DESC LIMIT ?", (*p, limit))
    hm = categorize.history_map(c) if review else {}
    for r in out:
        r["amount"] = round(r["amount"], 2)
        if review:
            key = categorize.normalize_payee(r["payee"] or r["raw_description"])
            r["suggested"] = hm.get(key) or hm.get(categorize.normalize_payee(r["raw_description"]))
    return out


class TxPatch(BaseModel):
    category: str | None = None
    payee: str | None = None
    notes: str | None = None
    excluded: bool | None = None
    reviewed: bool | None = None
    is_transfer: bool | None = None
    clear_category: bool = False


@app.patch("/api/transactions/{tx_id}")
def patch_tx(tx_id: int, body: TxPatch, c=Depends(conn)):
    sets, vals = [], []
    data = body.model_dump(exclude_unset=True)
    if body.clear_category:
        sets.append("category=NULL, category_source=NULL")
    for k in ("category", "payee", "notes"):
        if k in data and data[k] is not None:
            sets.append(f"{k}=?"); vals.append(data[k] or None)
            if k == "category":
                sets.append("category_source='manual'")
    for k in ("excluded", "reviewed", "is_transfer"):
        if k in data and data[k] is not None:
            sets.append(f"{k}=?"); vals.append(int(data[k]))
    if not sets:
        raise HTTPException(400, "nothing to update")
    n = c.execute(f"UPDATE transactions SET {', '.join(sets)} WHERE id=?", (*vals, tx_id)).rowcount
    c.commit()
    if not n:
        raise HTTPException(404, "not found")
    return rows(c, f"{TX_SQL} WHERE t.id=?", (tx_id,))[0]


class Ids(BaseModel):
    ids: list[int]


@app.post("/api/transactions/mark-reviewed")
def mark_reviewed(body: Ids, c=Depends(conn)):
    c.executemany("UPDATE transactions SET reviewed=1 WHERE id=?", [(i,) for i in body.ids])
    c.commit()
    return {"ok": True, "n": len(body.ids)}


class SplitPart(BaseModel):
    amount: float
    category: str
    note: str | None = None


@app.post("/api/transactions/{tx_id}/split")
def split(tx_id: int, parts: list[SplitPart], c=Depends(conn)):
    try:
        ids = db.split_transaction(c, tx_id, [(p.amount, p.category, p.note) for p in parts])
    except ValueError as e:
        raise HTTPException(400, str(e))
    c.commit()
    return {"ok": True, "ids": ids}


@app.delete("/api/transactions/{tx_id}/split")
def unsplit(tx_id: int, c=Depends(conn)):
    db.unsplit_transaction(c, tx_id)
    c.commit()
    return {"ok": True}


# ------------------------------------------------------------------ receipts & Amazon orders

def _receipt(c, rid: int, with_candidates: bool = True):
    r = RC.get(c, rid)
    if r is None:
        raise HTTPException(404, "receipt not found")
    if with_candidates and r["status"] != "applied":
        r["candidates"] = RC.candidates(c, rid)
    if r["tx_id"]:
        try:
            r["preview"] = {k: v for k, v in RC.preview(c, rid).items() if not k.startswith("_")}
        except ValueError:
            r["preview"] = None
    return clean(r)


@app.post("/api/receipts")
async def upload_receipt(request: Request, file: UploadFile = File(...), tx_id: int | None = Form(None), c=Depends(conn)):
    raw = await file.read(RC.MAX_BYTES + 1)
    try:
        data, mime, ext = RC.prepare_upload(raw, file.content_type or "")
    except ValueError as e:
        raise HTTPException(400, str(e))
    try:
        parsed = await RC.extract(data, mime, RC.spend_categories(c), chat._cfg().get("chat_model", "sonnet"))
    except Exception as e:  # login expired, rate limit, unreadable photo
        raise HTTPException(502, f"Couldn't read the receipt: {str(e)[:200]}")
    name = RC.store_file(data, ext)
    rid = RC.save_receipt(c, source="pdf" if ext == ".pdf" else "photo", parsed=parsed, file=name, uploaded_by=who(request))
    if tx_id:
        try:
            RC.update(c, rid, tx_id=tx_id)
        except ValueError as e:
            c.rollback()
            raise HTTPException(400, str(e))
    else:
        RC.auto_match(c, rid)
    c.commit()
    return _receipt(c, rid)


@app.get("/api/receipts")
def list_receipts(status: str | None = None, source: str | None = None, c=Depends(conn)):
    return clean(RC.listing(c, status, source))


@app.get("/api/receipts/{rid}")
def receipt(rid: int, c=Depends(conn)):
    return _receipt(c, rid)


@app.get("/api/receipts/{rid}/file")
def receipt_file(rid: int, c=Depends(conn)):
    r = c.execute("SELECT file FROM receipts WHERE id=?", (rid,)).fetchone()
    if not r or not r["file"]:
        raise HTTPException(404, "no file")
    f = (RC.RECEIPT_DIR / r["file"]).resolve()
    if f.parent != RC.RECEIPT_DIR.resolve() or not f.exists():
        raise HTTPException(404, "no file")
    return FileResponse(f, headers={"Cache-Control": "private, max-age=3600"})


class ReceiptItem(BaseModel):
    name: str
    amount: float
    qty: float | None = None
    category: str | None = None


class ReceiptSave(BaseModel):
    tx_id: int | None = None
    merchant: str | None = None
    date: str | None = None
    total: float | None = None
    items: list[ReceiptItem] | None = None
    apply: bool = True


@app.put("/api/receipts/{rid}")
def save_receipt(rid: int, body: ReceiptSave, c=Depends(conn)):
    if RC.get(c, rid) is None:
        raise HTTPException(404, "receipt not found")
    try:
        RC.update(c, rid, items=[i.model_dump() for i in body.items] if body.items is not None else None, tx_id=body.tx_id,
                  merchant=body.merchant, date_=body.date, total=body.total)
        result = RC.apply(c, rid) if body.apply else None
    except ValueError as e:
        c.rollback()
        raise HTTPException(400, str(e))
    c.commit()
    out = _receipt(c, rid, with_candidates=False)
    out["applied"] = clean(result)
    return out


@app.delete("/api/receipts/{rid}")
def delete_receipt(rid: int, c=Depends(conn)):
    RC.delete(c, rid)
    c.commit()
    return {"ok": True}


@app.post("/api/receipts/{rid}/undo")
def undo_receipt(rid: int, c=Depends(conn)):
    RC.unapply(c, rid)
    c.commit()
    return _receipt(c, rid)


@app.get("/api/items")
def items(category: str, month: str, c=Depends(conn)):
    end = (pd.Period(month, "M").end_time.date()).isoformat()
    return clean(RC.items_for(c, category, f"{month}-01", end))


@app.post("/api/amazon/import")
async def amazon_import(request: Request, file: UploadFile = File(...), since: str | None = Form(None), c=Depends(conn)):
    raw = await file.read(40 * 1024 * 1024 + 1)
    if len(raw) > 40 * 1024 * 1024:
        raise HTTPException(400, "File is over 40 MB.")
    try:
        r = RC.import_amazon(c, raw.decode("utf-8-sig", errors="replace"), since, uploaded_by=who(request))
    except ValueError as e:
        raise HTTPException(400, str(e))
    c.commit()
    todo = RC.uncategorized_items(c)
    if todo:
        try:
            cats = await RC.categorize_names([n for _, n in todo], RC.spend_categories(c), chat._cfg().get("chat_model", "sonnet"))
            c.executemany("UPDATE line_items SET category=? WHERE id=?", [(cat, iid) for (iid, _), cat in zip(todo, cats) if cat])
            c.commit()
        except Exception as e:
            r["categorize_error"] = str(e)[:200]
    return clean({**r, "review": RC.amazon_review(c)})


@app.get("/api/amazon/review")
def amazon_review(c=Depends(conn)):
    return clean(RC.amazon_review(c))


@app.post("/api/amazon/apply")
def amazon_apply(body: Ids, c=Depends(conn)):
    ready = set(RC.amazon_review(c)["ready"])
    done = 0
    for rid in body.ids:
        if rid in ready:
            RC.apply(c, rid)
            done += 1
    c.commit()
    return {"ok": True, "applied": done}


class Rule(BaseModel):
    contains: str
    category: str
    payee: str | None = None
    transfer: bool = False
    apply_past: bool = True


@app.post("/api/rules")
def add_rule(r: Rule, c=Depends(conn)):
    if not r.contains.strip():
        raise HTTPException(400, "empty match")
    categorize.add_rule(re.escape(r.contains.strip()), r.category, r.payee or None, r.transfer)
    stats = categorize.apply_rules(c, recategorize_rules=r.apply_past)
    c.commit()
    return {"ok": True, "stats": stats}


@app.get("/api/rules")
def list_rules():
    return categorize.load_rules()


# ------------------------------------------------------------------ planning

@app.get("/api/forecast")
def forecast(basis: str = "12m", months: int = 24, c=Depends(conn)):
    fc = planning.forecast(c, months, basis=basis)
    return clean({"monthly": fc["monthly"], "summary": fc["summary"], "planned_flows": fc["planned_flows"]})


class WhatIf(BaseModel):
    name: str
    amount: float
    date: str
    basis: str = "12m"


@app.post("/api/forecast/whatif")
def whatif(w: WhatIf, c=Depends(conn)):
    base = planning.forecast(c, 24, basis=w.basis)
    test = planning.forecast(c, 24, basis=w.basis, extra_events=[{"date": w.date, "amount": -abs(w.amount), "label": w.name}])
    lo_b, lo_t = float(base["monthly"].p10.min()), float(test["monthly"].p10.min())
    return clean({"monthly": test["monthly"], "lowest_before": lo_b, "lowest_after": lo_t,
                  "lowest_month": test["summary"]["lowest_p10_month"], "fits": lo_t >= planning.MIN_CASH_BUFFER,
                  "buffer": planning.MIN_CASH_BUFFER})


@app.get("/api/plan")
def plan(basis: str = "12m", c=Depends(conn)):
    items = rows(c, """SELECT id, name, amount_cents/100.0 AS amount, target_date, saved_cents/100.0 AS saved, repeat_months,
                              priority, category, notes, status FROM planned_expenses ORDER BY target_date""")
    sf = planning.sinking_funds(c, basis)
    status = {i["id"]: i for i in sf["items"]}
    for it in items:
        s = status.get(it["id"], {})
        it.update({k: s.get(k) for k in ("monthly_set_aside", "months_left", "remaining", "cash_p10_that_month")})
        it["health"] = s.get("status", it["status"])
    return clean({"items": items, "flags": sf["flags"], "total_monthly_set_aside": sf["total_monthly_set_aside"],
                  "monthly_surplus_before_plans": sf["monthly_surplus_before_plans"], "buffer": planning.MIN_CASH_BUFFER})


class PlanItem(BaseModel):
    id: int | None = None
    name: str
    amount: float
    target_date: str
    saved: float = 0
    repeat_months: int | None = None
    priority: int = 2
    category: str | None = None
    notes: str | None = None
    status: str = "planned"


@app.post("/api/plan")
def upsert_plan(p: PlanItem, c=Depends(conn)):
    vals = (p.name, db.to_cents(p.amount), p.target_date, db.to_cents(p.saved), p.repeat_months, p.priority,
            p.category, p.notes, p.status)
    if p.id:
        c.execute("""UPDATE planned_expenses SET name=?, amount_cents=?, target_date=?, saved_cents=?, repeat_months=?,
                     priority=?, category=?, notes=?, status=? WHERE id=?""", (*vals, p.id))
        pid = p.id
    else:
        pid = c.execute("""INSERT INTO planned_expenses (name, amount_cents, target_date, saved_cents, repeat_months,
                           priority, category, notes, status) VALUES (?,?,?,?,?,?,?,?,?)""", vals).lastrowid
    c.commit()
    return {"ok": True, "id": pid}


@app.delete("/api/plan/{pid}")
def delete_plan(pid: int, c=Depends(conn)):
    c.execute("DELETE FROM planned_expenses WHERE id=?", (pid,))
    c.commit()
    return {"ok": True}


@app.get("/api/goals")
def goals(c=Depends(conn)):
    from finance import goals as G
    r = G.goals_status(c)
    for g in r["goals"]:
        if not g.get("deadline"):
            g["eta"] = F.goal_timeline(g["current"], g["target"], float(g.get("monthly", 0)))["date"]
    return clean(r)


@app.get("/api/scenario/purchase")
def purchase(price: float, financed: bool = False, down: float = 0, rate: float = 0.07, years: float = 5,
             running: float = 0, c=Depends(conn)):
    return clean(S.big_purchase(c, price, down if financed else None, rate if financed else 0, years if financed else 0, running))


# ------------------------------------------------------------------ ask (chat)

def who(request: Request) -> str:
    """Tailscale Serve adds the signed-in tailnet user; direct local use is 'this PC'."""
    return request.headers.get("tailscale-user-login") or "this PC"


@app.get("/api/me")
def me(request: Request):
    return {"user": who(request), "name": request.headers.get("tailscale-user-name") or who(request), "app_name": APP_NAME}


# ------------------------------------------------------------------ scenarios (saved what-if studies)

class StudyIn(BaseModel):
    kind: str | None = None
    title: str | None = None
    inputs: dict | None = None
    notes: str | None = None


def _study_call(fn):
    try:
        return clean(fn())
    except KeyError as e:
        raise HTTPException(404, str(e).strip("'\""))
    except ValueError as e:
        raise HTTPException(400, str(e))


@app.get("/api/studies/kinds")
def study_kinds():
    return clean(studies.kinds())


@app.get("/api/studies")
def study_list(c=Depends(conn)):
    return clean(studies.list_all(c))


@app.get("/api/studies/{sid}")
def study_get(sid: int, c=Depends(conn)):
    return _study_call(lambda: studies.get(c, sid))


@app.post("/api/studies/preview")
def study_preview(b: StudyIn, c=Depends(conn)):
    return _study_call(lambda: studies.preview(c, b.kind or "", b.inputs or {}))


@app.post("/api/studies")
def study_create(b: StudyIn, c=Depends(conn)):
    return _study_call(lambda: studies.create(c, b.kind or "", b.title or "", b.inputs or {}, b.notes))


@app.put("/api/studies/{sid}")
def study_update(sid: int, b: StudyIn, c=Depends(conn)):
    return _study_call(lambda: studies.update(c, sid, b.title, b.inputs, b.notes))


@app.post("/api/studies/{sid}/rerun")
def study_rerun(sid: int, c=Depends(conn)):
    return _study_call(lambda: studies.rerun(c, sid))


@app.delete("/api/studies/{sid}")
def study_delete(sid: int, c=Depends(conn)):
    studies.delete(c, sid)
    return {"ok": True}


@app.get("/api/problems")
def problem_areas(c=Depends(conn)):
    return clean(problems.problem_areas(c))


@app.get("/api/quick")
def quick(c=Depends(conn)):
    """Instant answers for the chat panel: no model call."""
    sts = planning.safe_to_spend(c)
    month = advisor.budget_status(c)
    groc = advisor.budget_status(c, "groceries")
    week = planning.upcoming_bills(c, 7)
    bills7 = float(-week[week.amount < 0].amount.sum()) if not week.empty else 0.0
    out = [
        {"id": "safe", "label": "Safe to spend", "value": sts["safe_to_spend"], "sub": "next 30 days"},
        {"id": "left", "label": "Left in budget", "value": round(month["total_available"] - month["total_spent"], 2),
         "sub": f"incl. rollovers · {month['days_left_in_month']} days left"},
        {"id": "bills", "label": "Bills next 7 days", "value": round(bills7, 2), "sub": f"{int((week.amount < 0).sum()) if not week.empty else 0} scheduled"},
    ]
    if "error" not in groc and groc.get("has_budget"):
        per_day = groc.get("per_day_left")
        sub = (f"${per_day:,.0f}/day · " if per_day else "") + f"spent ${groc['spent']:,.0f}"
        out.insert(1, {"id": "groceries", "label": f"{groc['category']} left", "value": groc["remaining"], "sub": sub})
    return clean(out)


class Ask(BaseModel):
    question: str
    thread_id: str | None = None


@app.post("/api/ask")
async def ask_endpoint(body: Ask, request: Request):
    q = body.question.strip()
    if not q or len(q) > 2000:
        raise HTTPException(400, "question must be 1-2000 characters")
    user = who(request)

    async def stream():
        c = db.connect()
        try:
            async for ev in chat.ask(c, user, q, body.thread_id):
                yield f"data: {json.dumps(ev)}\n\n"
        finally:
            c.close()
    return StreamingResponse(stream(), media_type="text/event-stream", headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


@app.get("/api/chat/threads")
def threads(request: Request, c=Depends(conn)):
    return rows(c, "SELECT id, title, updated_at FROM chat_threads WHERE user=? ORDER BY updated_at DESC LIMIT 30", (who(request),))


@app.get("/api/chat/threads/{tid}")
def thread(tid: str, request: Request, c=Depends(conn)):
    t = c.execute("SELECT id, title FROM chat_threads WHERE id=? AND user=?", (tid, who(request))).fetchone()
    if not t:
        raise HTTPException(404)
    msgs = rows(c, "SELECT role, content, meta, created_at FROM chat_messages WHERE thread_id=? ORDER BY id", (tid,))
    for m in msgs:
        m["meta"] = json.loads(m["meta"]) if m["meta"] else None
    return {"id": t["id"], "title": t["title"], "messages": msgs}


@app.delete("/api/chat/threads/{tid}")
def delete_thread(tid: str, request: Request, c=Depends(conn)):
    c.execute("DELETE FROM chat_messages WHERE thread_id IN (SELECT id FROM chat_threads WHERE id=? AND user=?)", (tid, who(request)))
    c.execute("DELETE FROM chat_threads WHERE id=? AND user=?", (tid, who(request)))
    c.commit()
    return {"ok": True}


# ------------------------------------------------------------------ web app

if DIST.exists():
    app.mount("/assets", StaticFiles(directory=DIST / "assets"), name="assets")


@app.get("/{path:path}", include_in_schema=False)
def spa(path: str):
    if path.startswith("api/"):
        raise HTTPException(404)
    f = DIST / path
    if path and f.is_file() and DIST in f.resolve().parents:
        return FileResponse(f)
    if (DIST / "index.html").exists():
        page = (DIST / "index.html").read_text(encoding="utf-8")
        name = html.escape(APP_NAME)
        page = page.replace("<title>Finance Hub</title>", f"<title>{name}</title>").replace(
            'name="apple-mobile-web-app-title" content="Finances"', f'name="apple-mobile-web-app-title" content="{name}"')
        return HTMLResponse(page, headers={"Cache-Control": "no-cache"})
    return JSONResponse({"detail": "web app not built: cd web && npm run build"}, status_code=503)
