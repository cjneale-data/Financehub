"""Local dashboard: python -m finance dashboard  (binds to 127.0.0.1 only)."""
from __future__ import annotations

import re
import sys
from datetime import date, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pandas as pd
import plotly.graph_objects as go
import streamlit as st
import yaml

from finance import categorize, db, planning
from finance.analytics import core as A
from finance.forecast import core as F
from finance.scenarios import core as S

# Validated reference palette (dataviz skill): fixed categorical order, single-hue sequential, reserved status.
BLUE, ORANGE, AQUA, YELLOW = "#2a78d6", "#eb6834", "#1baf7a", "#eda100"
SEQ_LIGHT = "#cde2fb"
GOOD, WARN, SERIOUS, CRIT = "#0ca30c", "#fab219", "#ec835a", "#d03b3b"
SURFACE, INK, INK2, GRID = "#fcfcfb", "#0b0b0b", "#52514e", "#e6e5e1"

st.set_page_config(page_title="Finance Hub", page_icon="📊", layout="wide")


def style(fig: go.Figure, height=360, money=True) -> go.Figure:
    fig.update_layout(
        height=height, margin=dict(l=8, r=8, t=72, b=8), plot_bgcolor=SURFACE, paper_bgcolor=SURFACE,
        title=dict(y=0.98, yanchor="top", x=0, xanchor="left", font=dict(color=INK, size=15)),
        font=dict(color=INK2, size=12), hovermode="x unified", bargap=0.35, bargroupgap=0.08,
        legend=dict(orientation="h", y=1.0, yanchor="bottom", x=0, font=dict(color=INK2)),
        hoverlabel=dict(bgcolor="white", font_color=INK),
    )
    fig.update_xaxes(showgrid=False, linecolor=GRID, tickfont=dict(color=INK2))
    fig.update_yaxes(gridcolor=GRID, zeroline=True, zerolinecolor="#c9c8c3", tickfont=dict(color=INK2),
                     tickformat="$~s" if money else None)
    fig.update_traces(selector=dict(type="bar"), marker_line_color=SURFACE, marker_line_width=2)
    fig.update_traces(selector=dict(type="scatter"), line=dict(width=2))
    return fig


def hbar_axes(fig):
    fig.update_xaxes(tickformat="$~s", gridcolor=GRID)
    fig.update_yaxes(tickprefix=None, tickformat=None, gridcolor=SURFACE)
    return fig


def flag(text: str):
    (st.error if text.startswith("RED") else st.warning if text.startswith("AMBER") else st.success)(
        ("✖ " if text.startswith("RED") else "⚠ " if text.startswith("AMBER") else "✓ ") + text.split(": ", 1)[-1])


@st.cache_resource
def conn():
    c = db.connect()
    db.init(c)
    return c


def money(x):
    return "-" if x is None or pd.isna(x) else (f"-${abs(x):,.0f}" if x < 0 else f"${x:,.0f}")


MONEY = st.column_config.NumberColumn(format="dollar")
c = conn()
has_data = c.execute("SELECT COUNT(*) FROM balances").fetchone()[0] > 0
to_review = c.execute("SELECT COUNT(*) FROM transactions WHERE reviewed=0 AND pending=0 AND excluded=0").fetchone()[0]

PAGES = ["Home", f"Review ({to_review})" if to_review else "Review", "Transactions", "Budget", "Cash flow",
         "Bills & recurring", "Plan (big expenses)", "Forecast", "Net worth", "Goals", "Scenarios", "Rules"]
page = st.sidebar.radio("View", PAGES)
page = page.split(" (")[0] if page.startswith("Review") else page
st.sidebar.caption(f"Data: {db.DB_PATH}")
last = c.execute("SELECT ran_at, status FROM sync_log ORDER BY id DESC LIMIT 1").fetchone()
st.sidebar.caption(f"Last sync: {last['ran_at']} UTC ({last['status']})" if last else "Never synced")

if not has_data:
    st.title("Finance Hub")
    st.info("No data yet. Run `python -m finance init`, then `simplefin-claim`, `sync`, and drop the Monarch CSV "
            "export into ./inbox and run `python -m finance import`.")
    st.stop()

nw = A.net_worth_summary(c)
categories = [r[0] for r in c.execute("SELECT name FROM categories ORDER BY name")]


def tx_editor(df: pd.DataFrame, key: str, extra_editable=()):
    """Inline editor for category / payee / notes / exclude (+ optional columns). Returns (edited, changed rows)."""
    editable = ["category", "payee", "notes", "excluded", *extra_editable]
    edited = st.data_editor(
        df, hide_index=True, width="stretch", key=key,
        disabled=[col for col in df.columns if col not in editable],
        column_config={"category": st.column_config.SelectboxColumn(options=categories),
                       "amount": MONEY, "excluded": st.column_config.CheckboxColumn(help="Hide from budgets & reports"),
                       "reviewed": st.column_config.CheckboxColumn(), "is_transfer": st.column_config.CheckboxColumn()})
    cols = [col for col in editable if col in df.columns]
    diff = (edited[cols].fillna("") != df[cols].fillna("")).any(axis=1)
    return edited, edited[diff]


def save_edits(changed: pd.DataFrame):
    for r in changed.to_dict("records"):
        sets, vals = [], []
        for col in ("category", "payee", "notes", "excluded", "reviewed", "is_transfer"):
            if col in r:
                sets.append(f"{col}=?")
                vals.append(int(r[col]) if col in ("excluded", "reviewed", "is_transfer") else (r[col] or None))
        if "category" in r:
            sets.append("category_source='manual'")
        c.execute(f"UPDATE transactions SET {', '.join(sets)} WHERE id=?", (*vals, r["id"]))
    c.commit()


TX_COLS = """t.id, t.date, a.name AS account, t.amount_cents/100.0 AS amount, t.payee, t.category, t.notes,
             t.excluded, t.raw_description, t.category_source AS cat_src"""

# ======================================================================= Home
if page == "Home":
    st.title("Home")
    ef = A.emergency_fund_months(c)
    sts = planning.safe_to_spend(c)
    k = st.columns(5)
    k[0].metric("Safe to spend (30 days)", money(sts["safe_to_spend"]),
                f"{money(sts['headroom_vs_typical'])} vs your typical {money(sts['typical_everyday_spend'])}",
                delta_color="normal",
                help="Checking balance + paychecks expected in the next 30 days - bills due - planned expenses due - "
                     f"this month's sinking-fund set-asides - a {money(sts['buffer'])} buffer. Savings accounts are not counted.")
    k[1].metric("Net worth", money(nw["net_worth"]))
    k[2].metric("Cash (checking + savings)", money(nw["liquid_cash"]),
                f"{ef['months_covered']} mo of essentials" if ef["months_covered"] else None, delta_color="off")
    k[3].metric("Invested", money(nw["invested"]))
    k[4].metric("To review", to_review)
    if nw.get("stale_accounts"):
        st.warning("⚠ Stale balances: " + ", ".join(nw["stale_accounts"]))

    left, right = st.columns([3, 2])
    with left:
        month = date.today().strftime("%Y-%m")
        st.subheader("Budget this month")
        bva = A.budget_vs_actual(c, month)
        b = bva[(bva.available > 0) | (bva.actual > 0)].copy()
        tot_avail, tot_spent = b.available.clip(lower=0).sum(), b.actual.sum()
        day_frac = date.today().day / pd.Period(month).days_in_month
        st.progress(min(tot_spent / tot_avail, 1.0) if tot_avail else 0.0,
                    text=f"{money(tot_spent)} of {money(tot_avail)} spent (budget incl. rollover balances) · {day_frac:.0%} of month elapsed")
        over = b[(b.remaining < 0) & (b.actual > 0) & (b.variability != "unbudgeted")]
        unbud = b[(b.variability == "unbudgeted") & (b.actual > 0)]
        hot = b[(b["pace"] > 1.25) & (b.remaining >= 0) & (b.actual > 0)] if "pace" in b.columns else b.iloc[0:0]
        for r in over.itertuples():
            st.error(f"✖ {r.category}: {money(-r.remaining)} over")
        for r in hot.itertuples():
            st.warning(f"⚠ {r.category}: {money(r.actual)} spent, on pace to exceed {money(r.available)}")
        if not unbud.empty:
            st.info("ℹ Spending in categories with no budget: " + ", ".join(f"{r.category} {money(r.actual)}" for r in unbud.itertuples()))
        anom = A.anomalies(c)
        if not anom.empty:
            st.subheader("Worth a look")
            st.dataframe(anom[["date", "payee", "category", "amount", "reason"]], hide_index=True, width="stretch",
                         column_config={"amount": MONEY})
    with right:
        st.subheader("Next 14 days")
        ub = planning.upcoming_bills(c, 14)
        if ub.empty:
            st.caption("No scheduled items detected.")
        else:
            ub["when"] = pd.to_datetime(ub.date).dt.strftime("%a %b %d")
            st.dataframe(ub[["when", "payee", "amount", "kind"]], hide_index=True, width="stretch",
                         column_config={"amount": MONEY})
        sf = planning.planned(c)
        if not sf.empty:
            st.subheader("Planned big expenses")
            st.dataframe(sf[["name", "target_date", "amount", "saved"]], hide_index=True, width="stretch",
                         column_config={"amount": MONEY, "saved": MONEY})

# ======================================================================= Review
elif page == "Review":
    st.title("Review new transactions")
    st.caption("New bank transactions land here. Fix category/payee if needed, then mark reviewed. "
               "Categories you set teach the auto-categorizer for that merchant.")
    df = pd.read_sql_query(f"""SELECT t.reviewed, {TX_COLS} FROM transactions t JOIN accounts a ON a.id=t.account_id
                               WHERE t.reviewed=0 AND t.pending=0 AND t.excluded=0 ORDER BY t.date DESC""", c)
    if df.empty:
        st.success("✓ All caught up.")
    else:
        df["reviewed"] = df.reviewed.astype(bool)
        df["excluded"] = df.excluded.astype(bool)
        edited, changed = tx_editor(df, "review", extra_editable=("reviewed",))
        b1, b2 = st.columns(2)
        if b1.button(f"Save changes ({len(changed)})", disabled=changed.empty, type="primary"):
            changed = changed.copy()
            changed.loc[changed.category.notna(), "reviewed"] = True
            save_edits(changed)
            st.rerun()
        if b2.button(f"Mark all {len(df)} reviewed"):
            save_edits(edited.assign(reviewed=True))
            st.rerun()

# ======================================================================= Transactions
elif page == "Transactions":
    st.title("Transactions")
    f = st.columns([3, 2, 2, 1, 1])
    q = f[0].text_input("Search description / payee / notes")
    cat = f[1].selectbox("Category", ["(any)", "(uncategorized)"] + categories)
    accts = ["(any)"] + [r[0] for r in c.execute("SELECT name FROM accounts ORDER BY name")]
    acct = f[2].selectbox("Account", accts)
    days = f[3].number_input("Last N days", 7, 4000, 90)
    show_excluded = f[4].checkbox("Show hidden")
    sql = f"""SELECT {TX_COLS}, t.is_transfer FROM transactions t JOIN accounts a ON a.id=t.account_id
              WHERE t.date >= date('now', ?)"""
    params: list = [f"-{int(days)} days"]
    if q:
        sql += " AND (t.raw_description LIKE ? OR t.payee LIKE ? OR t.notes LIKE ?)"; params += [f"%{q}%"] * 3
    if cat == "(uncategorized)":
        sql += " AND t.category IS NULL AND t.is_transfer=0"
    elif cat != "(any)":
        sql += " AND t.category=?"; params.append(cat)
    if acct != "(any)":
        sql += " AND a.name=?"; params.append(acct)
    if not show_excluded:
        sql += " AND t.excluded=0"
    tx = pd.read_sql_query(sql + " ORDER BY t.date DESC, t.id DESC LIMIT 3000", c, params=params)
    for col in ("excluded", "is_transfer"):
        tx[col] = tx[col].astype(bool)
    st.caption(f"{len(tx)} rows · in {money(tx[tx.amount > 0].amount.sum())} · out {money(tx[tx.amount < 0].amount.sum())}")
    edited, changed = tx_editor(tx, "tx", extra_editable=("is_transfer",))
    if st.button(f"Save changes ({len(changed)})", disabled=changed.empty, type="primary"):
        save_edits(changed.assign(reviewed=True)); st.success("Saved."); st.rerun()

    with st.expander("Split a transaction"):
        sid = st.number_input("Transaction id", min_value=0, step=1)
        row = c.execute("SELECT amount_cents, payee, raw_description FROM transactions WHERE id=?", (int(sid),)).fetchone()
        if row:
            total = row["amount_cents"] / 100
            st.write(f"{row['payee'] or row['raw_description']}: **{money(total)}**")
            parts = st.data_editor(pd.DataFrame([{"amount": total, "category": None, "note": ""}]), num_rows="dynamic",
                                   key="split", column_config={"category": st.column_config.SelectboxColumn(options=categories),
                                                               "amount": MONEY})
            diff = round(parts.amount.sum() - total, 2)
            st.caption("Parts must sum to the original (negative = spending)." + (f" Off by {diff:+.2f}" if diff else " ✓"))
            s1, s2 = st.columns(2)
            if s1.button("Apply split", disabled=bool(diff) or parts.category.isna().any()):
                db.split_transaction(c, int(sid), [(r.amount, r.category, r.note or None) for r in parts.itertuples()])
                c.commit(); st.success("Split saved."); st.rerun()
            if s2.button("Undo split"):
                db.unsplit_transaction(c, int(sid)); c.commit(); st.rerun()

# ======================================================================= Budget
elif page == "Budget":
    st.title("Budget")
    months_avail = [r[0] for r in c.execute("SELECT DISTINCT substr(date,1,7) FROM transactions ORDER BY 1 DESC LIMIT 24")]
    month = st.selectbox("Month", months_avail or [date.today().strftime("%Y-%m")])
    bva = A.budget_vs_actual(c, month)
    budgeted = bva[bva.available > 0]
    k = st.columns(4)
    k[0].metric("Budgeted (incl. rollover)", money(budgeted.available.sum()))
    k[1].metric("Spent", money(bva.actual.sum()))
    k[2].metric("Unbudgeted spending", money(bva[bva.variability == "unbudgeted"].actual.sum()))
    cf = A.monthly_cashflow(c, 24)
    k[3].metric("Income this month", money(cf[cf.month == month].income.sum()))
    if not budgeted.empty:
        bb = budgeted.sort_values("available")
        fig = go.Figure()
        fig.add_bar(y=bb.category, x=bb.available, name="Available", orientation="h", marker_color=SEQ_LIGHT, hovertemplate="%{x:$,.0f}")
        fig.add_bar(y=bb.category, x=bb.actual, name="Spent", orientation="h", marker_color=BLUE, hovertemplate="%{x:$,.0f}")
        fig.update_layout(barmode="overlay", title="Spent vs available", hovermode="y unified")
        st.plotly_chart(hbar_axes(style(fig, 26 * len(bb) + 110)), width="stretch")
    bva["status"] = bva.apply(lambda r: "✖ over" if r.remaining < 0 else ("⚠ unbudgeted" if r.variability == "unbudgeted" else "✓ ok"), axis=1)
    st.dataframe(bva, hide_index=True, width="stretch",
                 column_config={k: MONEY for k in ("budget", "rollover", "actual", "available", "remaining")})

    st.subheader("Edit budget")
    bud = A.load_budget()
    hist = A.category_monthly(c, 6)
    avg6 = hist.mean(axis=1) if not hist.empty else pd.Series(dtype=float)
    kinds = dict(c.execute("SELECT name, kind FROM categories").fetchall())
    rows = []
    for cat in categories:
        if kinds.get(cat) != "expense":
            continue
        spec = (bud.get("expenses") or {}).get(cat)
        spec = spec if isinstance(spec, dict) else ({"amount": spec} if spec is not None else {})
        rows.append({"category": cat, "amount": float(spec.get("amount", 0) or 0),
                     "variability": spec.get("variability", "flexible"), "rollover": bool(spec.get("rollover", False)),
                     "avg_last_6mo": round(float(avg6.get(cat, 0.0)), 2)})
    ed = st.data_editor(pd.DataFrame(rows), hide_index=True, width="stretch", key="budget_ed",
                        disabled=["category", "avg_last_6mo"],
                        column_config={"amount": MONEY, "avg_last_6mo": MONEY,
                                       "variability": st.column_config.SelectboxColumn(options=["fixed", "flexible", "non_monthly"])})
    st.caption(f"Total budgeted: {money(ed.amount.sum())}/mo · 6-mo average spending in these categories: {money(ed.avg_last_6mo.sum())}/mo")
    if st.button("Save budget", type="primary"):
        bud["expenses"] = {r.category: {"amount": round(r.amount, 2), "variability": r.variability, **({"rollover": True} if r.rollover else {})}
                           for r in ed.itertuples() if r.amount > 0 or r.rollover}
        (db.ROOT / "config" / "budget.yaml").write_text("# Monthly budget. Edited from the dashboard.\n" + yaml.safe_dump(bud, sort_keys=False),
                                                        encoding="utf-8")
        st.success("Budget saved."); st.rerun()

# ======================================================================= Cash flow
elif page == "Cash flow":
    st.title("Cash flow")
    months = st.slider("Months", 3, 36, 12)
    cf = A.monthly_cashflow(c, months)
    fig = go.Figure()
    fig.add_bar(x=cf.month, y=cf.income, name="Income", marker_color=BLUE, hovertemplate="%{y:$,.0f}")
    fig.add_bar(x=cf.month, y=cf.expenses, name="Spending", marker_color=ORANGE, hovertemplate="%{y:$,.0f}")
    fig.add_bar(x=cf.month, y=cf.saved_invested, name="Moved to savings/investments", marker_color=AQUA, hovertemplate="%{y:$,.0f}")
    fig.update_layout(barmode="group", title="Income, spending and saving by month")
    st.plotly_chart(style(fig), width="stretch")
    st.dataframe(cf, hide_index=True, width="stretch",
                 column_config={"savings_rate": st.column_config.NumberColumn(format="percent"),
                                **{k: MONEY for k in ("income", "expenses", "saved_invested", "net")}})

    st.subheader("Where the money went")
    mo = st.selectbox("Month", list(cf.month[::-1]))
    flows = pd.read_sql_query("""SELECT kind, COALESCE(category,'Uncategorized') AS category, COALESCE(group_name,'Other') AS grp,
                                        SUM(amount_cents)/100.0 AS amt FROM v_cashflow WHERE month=? GROUP BY 1,2,3""", c, params=(mo,))
    inc = flows[(flows.kind == "income") & (flows.amt > 0)]
    exp = flows[flows.kind == "expense"].assign(amt=lambda d: -d.amt)
    exp_g = exp.groupby("grp").amt.sum().sort_values(ascending=False)
    exp_g = exp_g[exp_g > 0]
    if not inc.empty and not exp_g.empty:
        labels = list(inc.category) + ["Income"] + list(exp_g.index)
        src = list(range(len(inc))) + [len(inc)] * len(exp_g)
        tgt = [len(inc)] * len(inc) + list(range(len(inc) + 1, len(inc) + 1 + len(exp_g)))
        val = list(inc.amt) + list(exp_g.values)
        surplus = inc.amt.sum() - exp_g.sum()
        if surplus > 0:
            labels.append("Left over"); src.append(len(inc)); tgt.append(len(labels) - 1); val.append(surplus)
        node_colors = [BLUE] * len(inc) + [INK2] + [ORANGE] * len(exp_g) + ([AQUA] if surplus > 0 else [])
        fig = go.Figure(go.Sankey(
            node=dict(label=labels, color=node_colors, pad=14, thickness=12, line=dict(color=SURFACE, width=2)),
            link=dict(source=src, target=tgt, value=val, color="rgba(82,81,78,0.18)",
                      hovertemplate="%{source.label} → %{target.label}: %{value:$,.0f}<extra></extra>")))
        fig.update_layout(height=max(360, 24 * len(labels)), margin=dict(l=8, r=8, t=8, b=8), paper_bgcolor=SURFACE,
                          font=dict(color=INK, size=12))
        st.plotly_chart(fig, width="stretch")
        if surplus < 0:
            st.caption(f"Spending exceeded income by {money(-surplus)} this month.")
    cats = A.spending_by_category(c, f"{mo}-01", f"{mo}-31")
    st.dataframe(cats, hide_index=True, width="stretch", column_config={"spent": MONEY})
    with st.expander("Category × month table"):
        st.dataframe(A.category_monthly(c, months), width="stretch")

# ======================================================================= Bills & recurring
elif page == "Bills & recurring":
    st.title("Bills & recurring")
    rec = A.detect_recurring(c)
    if rec.empty:
        st.info("Need ~3+ months of history to detect recurring charges.")
    else:
        act = rec[rec.active]
        k = st.columns(3)
        k[0].metric("Recurring bills", money(-act[act.kind == "expense"].monthly_equiv.sum()) + "/mo")
        k[1].metric("Recurring income", money(act[act.kind == "income"].monthly_equiv.sum()) + "/mo")
        subs = act[(act.kind == "expense") & act.category.isin(["Entertainment & Recreation", "Shopping", "Financial & Legal Services"])]
        k[2].metric("Subscriptions", money(-subs.monthly_equiv.sum()) + "/mo", f"{len(subs)} services", delta_color="off")
        st.subheader("Calendar: next 45 days")
        ub = planning.upcoming_bills(c, 45)
        if not ub.empty:
            ub["running_balance"] = planning.spendable_cash(c) + ub.amount.cumsum()
            ub["when"] = pd.to_datetime(ub.date).dt.strftime("%a %b %d")
            st.dataframe(ub[["when", "payee", "category", "kind", "amount", "running_balance"]], hide_index=True, width="stretch",
                         column_config={"amount": MONEY, "running_balance": st.column_config.NumberColumn(
                             "checking after (bills & pay only)", format="dollar")})
        st.subheader("All detected recurring")
        st.dataframe(rec.drop(columns=["tx_ids"]), hide_index=True, width="stretch",
                     column_config={k: MONEY for k in ("typical_amount", "monthly_equiv", "recent_amount")})
        st.caption("Inactive = missed its expected date by >60%: likely cancelled.")

# ======================================================================= Plan
elif page == "Plan (big expenses)":
    st.title("Plan: big expenses & sinking funds")
    st.caption("List what's coming (car repair, insurance renewal, vacation, roof, laptop). The plan works out what to set "
               "aside each month and feeds the forecast, safe-to-spend and Claude's advice.")
    basis = st.radio("Forecast basis", ["12m", "recent"], horizontal=True,
                     format_func=lambda b: "Conservative: last 12 months incl. lumpy months" if b == "12m" else "Recent trend: last 4 months",
                     help="The 12-month basis reserves for irregular costs you've historically had; 'recent' assumes the last 4 months continue.")
    pl = pd.read_sql_query("SELECT id, name, amount_cents/100.0 AS amount, target_date, saved_cents/100.0 AS saved, "
                           "repeat_months, priority, category, notes, status FROM planned_expenses ORDER BY target_date", c)
    pl["target_date"] = pd.to_datetime(pl.target_date)
    if pl.empty:
        st.info("ℹ No planned expenses yet. Click the + under the table to add one (name, amount, date), then Save plan.")
    ed = st.data_editor(pl, num_rows="dynamic", hide_index=True, width="stretch", key="plan_ed",
                        disabled=["id"], column_order=[col for col in pl.columns if col != "id"],
                        column_config={"amount": MONEY, "saved": st.column_config.NumberColumn("already saved", format="dollar"),
                                       "target_date": st.column_config.DateColumn(),
                                       "repeat_months": st.column_config.NumberColumn("repeats every N months", min_value=1, step=1),
                                       "priority": st.column_config.SelectboxColumn(options=[1, 2, 3], help="1 must, 2 should, 3 nice to have"),
                                       "category": st.column_config.SelectboxColumn(options=categories),
                                       "status": st.column_config.SelectboxColumn(options=["planned", "done", "cancelled"])})
    if st.button("Save plan", type="primary"):
        keep = set()
        for r in ed.itertuples():
            if not isinstance(r.name, str) or not r.name or pd.isna(r.amount) or pd.isna(r.target_date):
                continue
            vals = (r.name, db.to_cents(r.amount), pd.Timestamp(r.target_date).date().isoformat(),
                    db.to_cents(0 if pd.isna(r.saved) else r.saved), None if pd.isna(r.repeat_months) else int(r.repeat_months),
                    2 if pd.isna(r.priority) else int(r.priority), r.category if isinstance(r.category, str) else None,
                    r.notes if isinstance(r.notes, str) else None, r.status if isinstance(r.status, str) else "planned")
            if pd.notna(r.id):
                c.execute("""UPDATE planned_expenses SET name=?, amount_cents=?, target_date=?, saved_cents=?, repeat_months=?,
                             priority=?, category=?, notes=?, status=? WHERE id=?""", (*vals, int(r.id)))
                keep.add(int(r.id))
            else:
                cur = c.execute("""INSERT INTO planned_expenses (name, amount_cents, target_date, saved_cents, repeat_months,
                                   priority, category, notes, status) VALUES (?,?,?,?,?,?,?,?,?)""", vals)
                keep.add(cur.lastrowid)
        for old in set(pl.id.dropna().astype(int)) - keep:
            c.execute("DELETE FROM planned_expenses WHERE id=?", (old,))
        c.commit(); st.success("Plan saved."); st.rerun()

    sf = planning.sinking_funds(c, basis)
    for fl in sf["flags"]:
        flag(fl)
    if sf["items"]:
        items = pd.DataFrame(sf["items"])
        st.dataframe(items[["name", "target_date", "priority", "cash_needed", "saved", "remaining", "months_left",
                            "monthly_set_aside", "cash_p10_that_month", "status"]], hide_index=True, width="stretch",
                     column_config={k: MONEY for k in ("cash_needed", "saved", "remaining", "monthly_set_aside")} |
                                   {"cash_p10_that_month": st.column_config.NumberColumn("cash that month (bad case)", format="dollar")})
    fc = planning.forecast(c, 24, basis=basis)
    m = fc["monthly"]
    fig = go.Figure()
    fig.add_scatter(x=m.month, y=m.p90, line=dict(width=0), showlegend=False, hoverinfo="skip")
    fig.add_scatter(x=m.month, y=m.p10, fill="tonexty", fillcolor="rgba(42,120,214,0.15)", line=dict(width=0),
                    name="Likely range (10th-90th)", hovertemplate="bad case %{y:$,.0f}")
    fig.add_scatter(x=m.month, y=m.p50, name="Expected cash", line_color=BLUE, hovertemplate="expected %{y:$,.0f}")
    pf = fc["planned_flows"]
    if not pf.empty:
        pf["month"] = pd.to_datetime(pf.date).dt.strftime("%Y-%m")
        pts = pf.groupby("month").agg(label=("label", lambda x: "<br>".join(x)), amount=("amount", "sum")).reset_index()
        pts = pts.merge(m[["month", "p50"]], on="month")
        fig.add_scatter(x=pts.month, y=pts.p50, mode="markers", name="Planned expense", text=pts.label,
                        marker=dict(size=11, color=ORANGE, line=dict(color=SURFACE, width=2)),
                        hovertemplate="%{text}<extra>planned</extra>")
    fig.add_hline(y=planning.MIN_CASH_BUFFER, line=dict(color=CRIT, width=1, dash="dot"),
                  annotation_text="buffer", annotation_font_color=INK2)
    fig.update_layout(title="Cash with your plan (checking + savings)")
    st.plotly_chart(style(fig, 420), width="stretch")

    st.subheader("What if I add something?")
    w = st.columns(4)
    wname = w[0].text_input("What", "New purchase")
    wamt = w[1].number_input("Cost", value=5000.0, step=500.0)
    wdate = w[2].date_input("When", value=date.today() + timedelta(days=90))
    if w[3].button("Test it"):
        test = planning.forecast(c, 24, extra_events=[{"date": wdate.isoformat(), "amount": -wamt, "label": wname}], basis=basis)
        st.write(f"Lowest bad-case cash goes from **{money(m.p10.min())}** to **{money(test['monthly'].p10.min())}** "
                 f"({test['summary']['lowest_p10_month']}).")
        if test["monthly"].p10.min() < planning.MIN_CASH_BUFFER:
            st.error("✖ In a bad-case month this would push you under your cash buffer. Save up first, push it later, or shrink it.")
        else:
            st.success("✓ Fits: cash stays above the buffer even in a bad-case month.")
    st.caption("Ask Claude for a full affordability write-up (financing vs cash, what it delays, alternatives).")

# ======================================================================= Forecast
elif page == "Forecast":
    st.title("Cash forecast")
    basis = st.radio("Basis", ["12m", "recent"], horizontal=True,
                     format_func=lambda b: "Conservative (12 months)" if b == "12m" else "Recent trend (4 months)")
    months = st.slider("Months ahead", 6, 60, 24)
    fc = planning.forecast(c, months, basis=basis)
    s = fc["summary"]
    k = st.columns(4)
    k[0].metric("Regular income", money(s["monthly_income"] + s["extra_pay_monthly"]) + "/mo")
    k[1].metric("Bills", money(s["monthly_bills"]) + "/mo")
    k[2].metric("Everyday + irregular", money(s["everyday_monthly"] + s["irregular_monthly"]) + "/mo")
    k[3].metric("Surplus before plans", money(s["monthly_surplus_before_plans"]) + "/mo")
    if s["windfalls_last_12m_not_forecast"]:
        st.info(f"ℹ {money(s['windfalls_last_12m_not_forecast'])} of one-off income in the last 12 months (gifts, refunds, "
                "deposits) is NOT assumed to repeat.")
    m = fc["monthly"]
    fig = go.Figure()
    fig.add_scatter(x=m.month, y=m.p90, line=dict(width=0), showlegend=False, hoverinfo="skip")
    fig.add_scatter(x=m.month, y=m.p10, fill="tonexty", fillcolor="rgba(42,120,214,0.15)", line=dict(width=0), name="10th-90th pct",
                    hovertemplate="p10 %{y:$,.0f}")
    fig.add_scatter(x=m.month, y=m.p50, name="Median", line_color=BLUE, hovertemplate="median %{y:$,.0f}")
    fig.update_layout(title="Projected cash (checking + savings)")
    st.plotly_chart(style(fig, 420), width="stretch")
    st.dataframe(m, hide_index=True, width="stretch",
                 column_config={k: st.column_config.NumberColumn(format="dollar") for k in m.columns if k not in ("month", "prob_below_buffer")}
                 | {"prob_below_buffer": st.column_config.NumberColumn(format="percent")})

# ======================================================================= Net worth
elif page == "Net worth":
    st.title("Net worth")
    start = st.date_input("From", value=pd.Timestamp(date.today()) - pd.DateOffset(years=2))
    hist = A.net_worth_history(c, start.isoformat())
    fig = go.Figure()
    fig.add_bar(x=hist.date, y=hist.assets, name="Assets", marker_color=BLUE, hovertemplate="%{y:$,.0f}")
    fig.add_bar(x=hist.date, y=hist.liabilities, name="Liabilities", marker_color=ORANGE, hovertemplate="%{y:$,.0f}")
    fig.add_scatter(x=hist.date, y=hist.net_worth, name="Net worth", mode="lines+markers", line_color=INK,
                    marker=dict(size=8, line=dict(color=SURFACE, width=2)), hovertemplate="%{y:$,.0f}")
    fig.update_layout(barmode="relative", title="Assets, liabilities and net worth")
    st.plotly_chart(style(fig, 420), width="stretch")
    snap = A.accounts_snapshot(c)
    st.dataframe(snap[["name", "institution", "type", "balance", "balance_date"]], hide_index=True, width="stretch",
                 column_config={"balance": MONEY})
    st.caption("Manual entries (homes, offline accounts, mortgages) live in config/manual_assets.yaml; ownership shares apply.")

# ======================================================================= Goals
elif page == "Goals":
    st.title("Goals")
    goals = yaml.safe_load((db.ROOT / "config" / "goals.yaml").read_text(encoding="utf-8")) or []
    for g in goals:
        cur = st.number_input(f"{g['name']}: current balance", value=float(g.get("current", 0)), step=100.0, key=g["name"])
        t = F.goal_timeline(cur, g["target"], g.get("monthly", 0))
        pct = min(cur / g["target"], 1) if g["target"] else 0
        st.progress(pct, text=f"{g['name']}: {money(cur)} of {money(g['target'])} ({pct:.0%}) · "
                              f"at {money(g.get('monthly', 0))}/mo → {t['date'] or 'never at this rate'}")
    st.caption("Goal targets/contributions live in config/goals.yaml.")

# ======================================================================= Scenarios
elif page == "Scenarios":
    st.title("Scenarios")
    st.caption("Quick calculators. For judgment calls (job offers, timing, tradeoffs), ask Claude in this folder.")
    tab1, tab2, tab3 = st.tabs(["Big purchase", "House", "Retirement"])
    with tab1:
        p = st.number_input("Price", value=5000.0, step=500.0)
        fin = st.checkbox("Finance it")
        down = rate = yrs = None
        if fin:
            down = st.number_input("Down payment", value=p * 0.2)
            rate = st.number_input("APR", value=0.07, format="%.3f")
            yrs = st.number_input("Years", value=5.0)
        run = st.number_input("Added monthly running cost", value=0.0)
        if st.button("Evaluate purchase"):
            r = S.big_purchase(c, p, down if fin else None, rate or 0, yrs or 0, run)
            for f_ in r["flags"]:
                flag(f_)
            st.json({k: v for k, v in r.items() if k != "flags"})
    with tab2:
        price = st.number_input("Home price", value=400000.0, step=10000.0)
        dp = st.slider("Down payment %", 3, 40, 20) / 100
        hr = st.number_input("Mortgage rate", value=0.065, format="%.3f")
        if st.button("Evaluate house"):
            r = S.house_purchase(c, price, dp, hr)
            for f_ in r["flags"]:
                flag(f_)
            st.json(r)
        st.write(S.max_affordable_house(c, hr, dp))
    with tab3:
        base = A.baseline(c)
        contrib = st.number_input("Annual retirement contribution (incl. match)", value=6000.0, step=500.0)
        spend = st.number_input("Retirement spending / yr (today's $)", value=float(round(base.get("avg_expenses", 5000) * 12, -3)))
        ss = st.number_input("Social Security / yr (today's $)", value=0.0, step=1000.0)
        if st.button("Run Monte Carlo"):
            r = S.retirement_check(c, contrib, spend, social_security=ss)
            if "error" in r:
                st.error(r["error"])
            else:
                st.metric("Success probability", f"{r['success_probability']:.0%}")
                st.write(f"Contribution for 85% success: {money(r['contribution_for_85pct'])}/yr")
                tr = pd.DataFrame(r["trajectory"])
                fig = go.Figure()
                fig.add_scatter(x=tr.age, y=tr.p90, line=dict(width=0), showlegend=False, hoverinfo="skip")
                fig.add_scatter(x=tr.age, y=tr.p10, fill="tonexty", fillcolor="rgba(42,120,214,0.15)", line=dict(width=0), name="10th-90th pct")
                fig.add_scatter(x=tr.age, y=tr.p50, name="Median", line_color=BLUE)
                fig.update_layout(title="Portfolio by age (today's dollars)")
                st.plotly_chart(style(fig, 380), width="stretch")

# ======================================================================= Rules
elif page == "Rules":
    st.title("Categorization rules")
    st.caption("Order: your rules → what you categorized this merchant as before → transfer matching → review queue.")
    with st.form("new_rule"):
        r1, r2, r3 = st.columns(3)
        text = r1.text_input("If description/payee contains")
        rcat = r2.selectbox("Set category", categories)
        rpayee = r3.text_input("Rename merchant to (optional)")
        transfer = st.checkbox("It's a transfer between my own accounts")
        apply_past = st.checkbox("Also re-apply to past uncategorized / rule-categorized transactions", value=True)
        if st.form_submit_button("Add rule", type="primary") and text:
            categorize.add_rule(re.escape(text), rcat, rpayee or None, transfer)
            stats = categorize.apply_rules(c, recategorize_rules=apply_past)
            c.commit(); st.success(f"Rule added. {stats}")
    rules = yaml.safe_load(categorize.RULES.read_text(encoding="utf-8")) if categorize.RULES.exists() else []
    st.dataframe(pd.DataFrame(rules or []), hide_index=True, width="stretch")
    st.caption("Edit or reorder in config/rules.yaml (first match wins).")
