"""CLI:  python -m finance <command>

Setup:     init (creates config/*.yaml from config/examples, sets up the DB) | simplefin-claim <setup-token> | simplefin-forget
Data:      sync [--days N] | import | assets | link-account <from_id> <into_id> | accounts
Review:    status | uncategorized [--limit N] | categorize <category> <tx_id...> | add-rule <regex> <category>
Reports:   snapshot | budget [YYYY-MM] | cashflow [--months N] | recurring | anomalies | report
Planning:  plan | plan-add <name> <amount> <YYYY-MM-DD> [--saved X --repeat-months N --priority 1-3] |
           forecast [--months N --basis 12m|recent] | bills
Scenarios: study kinds | study list | study show <id> | study new <kind> --title T --inputs FILE.json |
           study rerun <id> | study note <id> --file NOTES.md | study delete <id>
Ops:       backup [dest_dir] | dashboard | app
"""
from __future__ import annotations

import argparse
import json
import sys

import pandas as pd

from finance import categorize, db

pd.set_option("display.width", 160)
pd.set_option("display.max_columns", 20)
pd.set_option("display.max_rows", 200)


def _print(obj):
    if isinstance(obj, pd.DataFrame):
        print(obj.to_string(index=False) if not obj.empty else "(none)")
    else:
        print(json.dumps(obj, indent=2, default=str))


def main(argv=None):
    for stream in (sys.stdout, sys.stderr):  # Windows console defaults to cp1252; merchant names include emoji/accents
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except AttributeError:
            pass
    ap = argparse.ArgumentParser(prog="finance", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("init")
    p = sub.add_parser("simplefin-claim"); p.add_argument("token")
    sub.add_parser("simplefin-forget")
    p = sub.add_parser("sync"); p.add_argument("--days", type=int, default=30)
    sub.add_parser("import")
    sub.add_parser("assets")
    p = sub.add_parser("link-account"); p.add_argument("from_id"); p.add_argument("into_id")
    sub.add_parser("accounts")
    sub.add_parser("status")
    p = sub.add_parser("uncategorized"); p.add_argument("--limit", type=int, default=50)
    p = sub.add_parser("categorize"); p.add_argument("category"); p.add_argument("ids", nargs="+", type=int)
    p = sub.add_parser("add-rule"); p.add_argument("match"); p.add_argument("category")
    p.add_argument("--payee"); p.add_argument("--transfer", action="store_true")
    sub.add_parser("snapshot")
    p = sub.add_parser("budget"); p.add_argument("month", nargs="?")
    p = sub.add_parser("cashflow"); p.add_argument("--months", type=int, default=12)
    sub.add_parser("recurring")
    sub.add_parser("anomalies")
    sub.add_parser("report")
    p = sub.add_parser("plan-add", help="add a planned big expense")
    p.add_argument("name"); p.add_argument("amount", type=float); p.add_argument("date", help="YYYY-MM-DD")
    p.add_argument("--saved", type=float, default=0); p.add_argument("--repeat-months", type=int)
    p.add_argument("--priority", type=int, default=2); p.add_argument("--category"); p.add_argument("--notes")
    sub.add_parser("plan")
    p = sub.add_parser("forecast"); p.add_argument("--months", type=int, default=12); p.add_argument("--basis", default="12m")
    sub.add_parser("bills")
    p = sub.add_parser("backup"); p.add_argument("dest", nargs="?")
    sub.add_parser("dashboard")
    sub.add_parser("app")
    p = sub.add_parser("study", help="saved what-if scenarios (Scenarios page)")
    p.add_argument("action", choices=["kinds", "list", "show", "new", "rerun", "note", "delete"])
    p.add_argument("arg", nargs="?", help="kind (for new) or scenario id")
    p.add_argument("--title", default=""); p.add_argument("--inputs", help="JSON file of field values")
    p.add_argument("--file", help="markdown notes file (for note)")
    a = ap.parse_args(argv)

    if a.cmd == "simplefin-claim":
        from finance.ingest import simplefin
        simplefin.claim(a.token)
        print("SimpleFIN access stored in your OS keychain (Windows Credential Manager / macOS Keychain). Next: python -m finance sync --days 90")
        return
    if a.cmd == "simplefin-forget":
        from finance.ingest import simplefin
        simplefin.forget(); print("Removed stored SimpleFIN access URL."); return
    if a.cmd == "dashboard":
        import subprocess
        subprocess.run([sys.executable, "-m", "streamlit", "run", str(db.ROOT / "dashboard" / "app.py"),
                        "--server.address", "127.0.0.1", "--server.headless", "true",
                        "--browser.gatherUsageStats", "false", "--client.toolbarMode", "minimal"])
        return
    if a.cmd == "app":
        import uvicorn
        sys.path.insert(0, str(db.ROOT))
        print("Finance Hub: http://127.0.0.1:8600")
        uvicorn.run("api.server:app", host="127.0.0.1", port=8600, log_level="warning")
        return
    if a.cmd == "backup":
        from finance import backup
        print(backup.run(a.dest)); return

    with db.session() as conn:
        if a.cmd == "init":
            import shutil

            from finance.ingest import manual, monarch_seed
            for ex in sorted((db.ROOT / "config" / "examples").glob("*.yaml")):
                target = db.ROOT / "config" / ex.name
                if not target.exists():
                    shutil.copy(ex, target)
                    print(f"created config/{ex.name} from the example - edit it with your own numbers")
            print(f"categories: {monarch_seed.seed_categories(conn)}")
            print(f"manual assets: {manual.load(conn)}")
            print(f"DB at {db.DB_PATH}")
        elif a.cmd == "sync":
            from finance.ingest import simplefin
            _print(simplefin.sync(conn, days=a.days))
        elif a.cmd == "import":
            from finance.ingest import files
            for name, stats in files.import_inbox(conn):
                print(name, stats)
        elif a.cmd == "assets":
            from finance.ingest import manual
            _print(manual.load(conn))
        elif a.cmd == "study":
            from pathlib import Path

            from finance import studies
            if a.action == "kinds":
                _print(studies.kinds())
            elif a.action == "list":
                _print(pd.DataFrame(studies.list_all(conn)))
            elif a.action == "new":
                inputs = json.loads(Path(a.inputs).read_text(encoding="utf-8")) if a.inputs else {}
                s = studies.create(conn, a.arg, a.title, inputs)
                print(f"saved scenario #{s['id']}: {s['result']['headline']}")
            elif a.action == "note":
                studies.update(conn, int(a.arg), notes=Path(a.file).read_text(encoding="utf-8"))
                print(f"notes saved to scenario #{a.arg}")
            elif a.action == "rerun":
                print(studies.rerun(conn, int(a.arg))["result"]["headline"])
            elif a.action == "delete":
                studies.delete(conn, int(a.arg)); print(f"deleted scenario #{a.arg}")
            else:
                s = studies.get(conn, int(a.arg)); s["result"].pop("raw", None); _print(s)
        elif a.cmd == "link-account":
            _print(db.merge_accounts(conn, a.from_id, a.into_id))
        elif a.cmd == "accounts":
            _print(pd.read_sql_query(
                """SELECT a.id, a.name, a.institution, a.type, a.is_asset AS asset, a.hidden,
                          (SELECT COUNT(*) FROM transactions t WHERE t.account_id=a.id) AS txns,
                          (SELECT MIN(date) FROM transactions t WHERE t.account_id=a.id) AS first_tx,
                          (SELECT MAX(date) FROM transactions t WHERE t.account_id=a.id) AS last_tx
                   FROM accounts a ORDER BY a.institution, a.name""", conn))
        elif a.cmd == "status":
            _print(pd.read_sql_query("SELECT source, ran_at, status, substr(detail,1,90) AS detail FROM sync_log ORDER BY id DESC LIMIT 10", conn))
            print()
            _print({r[0]: r[1] for r in conn.execute(
                "SELECT COALESCE(category_source,'uncategorized'), COUNT(*) FROM transactions GROUP BY 1")})
        elif a.cmd == "uncategorized":
            _print(pd.read_sql_query(
                """SELECT t.id, t.date, a.name AS account, t.amount_cents/100.0 AS amount, t.raw_description, t.payee
                   FROM transactions t JOIN accounts a ON a.id=t.account_id
                   WHERE t.category IS NULL AND t.is_transfer=0 ORDER BY t.date DESC LIMIT ?""", conn, params=(a.limit,)))
        elif a.cmd == "categorize":
            print(categorize.set_category(conn, a.ids, a.category), "updated")
        elif a.cmd == "add-rule":
            categorize.add_rule(a.match, a.category, a.payee, a.transfer)
            _print(categorize.apply_rules(conn))
        elif a.cmd == "plan-add":
            from finance import planning
            pid = planning.add_planned(conn, a.name, a.amount, a.date, a.category, a.saved, a.repeat_months, a.priority, a.notes)
            print(f"added planned expense #{pid}")
            _print(planning.sinking_funds(conn))
        elif a.cmd == "plan":
            from finance import planning
            _print(planning.sinking_funds(conn))
        elif a.cmd == "forecast":
            from finance import planning
            f = planning.forecast(conn, a.months, basis=a.basis)
            _print(f["summary"]); _print(f["monthly"])
        elif a.cmd == "bills":
            from finance import planning
            _print(planning.safe_to_spend(conn)); _print(planning.upcoming_bills(conn, 30))
        elif a.cmd in ("snapshot", "budget", "cashflow", "recurring", "anomalies", "report"):
            from finance.analytics import core as A
            if a.cmd == "snapshot":
                _print(A.accounts_snapshot(conn)[["name", "type", "balance", "balance_date"]])
                _print(A.net_worth_summary(conn))
                _print(A.emergency_fund_months(conn))
            elif a.cmd == "budget":
                _print(A.budget_vs_actual(conn, a.month))
            elif a.cmd == "cashflow":
                _print(A.monthly_cashflow(conn, a.months))
            elif a.cmd == "recurring":
                _print(A.detect_recurring(conn))
            elif a.cmd == "anomalies":
                _print(A.anomalies(conn))
            elif a.cmd == "report":
                from finance import report
                print(report.monthly(conn))


if __name__ == "__main__":
    main()
