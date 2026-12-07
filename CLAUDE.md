# Finance Hub: operating guide for Claude

This folder is a local-only personal finance hub: a SQLite database of all the user's accounts
(`data/finance.db`), a deterministic analytics/forecast/scenario engine (`finance/`), a local dashboard,
and the `personal-finance` MCP server (`mcp_server.py`, read-only). Claude is the analyst/planner on top.

## Ground rules
- **Numbers come from tools, never from mental math.** Use the `personal-finance` MCP tools (or
  `python -m finance ...`). If a needed calculation doesn't exist, add it to `finance/` with a test rather
  than computing ad hoc in prose.
- **Start every advice conversation with `financial_snapshot`.** Check `baseline_month.months_of_data` and
  `net_worth.stale_accounts`. Say so if data is thin or stale before giving advice.
- **State assumptions explicitly** (return rates, tax year, income used, what's excluded). Present ranges
  (p10/p50/p90), not single points, for anything forward-looking.
- **Privacy:** data stays local. Don't send figures, payees or account details to web searches or other
  services. Market/tax-rule research is fine; phrase searches generically.
- **Public vs private:** code, `config/examples/`, `config/categories.yaml` and `config/tax_*.yaml` are shareable.
  Everything personal is gitignored: `data/` (DB, receipts, logs), `config/*.yaml`, `inbox/`, `reports/`,
  `CLAUDE.local.md`. Never put real figures, payees, account names or addresses in code, tests, examples or docs.
- If a Monarch MCP is connected, use it only for a one-time migration. Never write to Monarch.
- Personal context about the user's situation (homes, state, etc.) lives in `CLAUDE.local.md`, if present.
- This is decision support, not licensed advice. Flag when a CPA/CFP/attorney is warranted (equity comp
  tax, estate, complex rental-property tax, Roth conversions at scale).

## Consult procedures
**Cash planning tools (prefer these over legacy `cash_forecast`):** `plan_forecast` (bills on their dates, everyday + irregular reserve, planned expenses; `basis="12m"` conservative vs `"recent"` 4-month trend - show both when they disagree), `planned_expenses_and_sinking_funds`, `safe_to_spend_and_upcoming_bills`, `spending_profile`. Windfalls (gifts, refunds, one-off deposits) are never forecast; say so.

**Big purchase** (car, appliance, trip): `financial_snapshot` → `scenario_big_purchase` (cash and, if
relevant, financed) → `cash_forecast` with the event → answer: affordable? which flags? what it delays
(goals via `goal_timeline`)? cheaper path (wait N months, smaller amount)?

**Job change / offer:** ask for both packages (salary, bonus, 401k % + match formula, health premium,
HSA, equity/vesting, PTO, commute). → `preview_scenario("job_offer", ...)` (or `scenario_job_change`) → if moving states pass `move_to_state` →
cover: take-home delta per month, retirement contribution delta and success-probability change, hourly
value incl. commute, unvested value forfeited, risk (equity, stability). Lead with the monthly number.
To save it to the app's Scenarios page: write the inputs to a JSON file in a temp folder (not the repo), run
`python -m finance study new job_offer --title "..." --inputs <file>`, then post the write-up with
`python -m finance study note <id> --file <notes.md>`. Ask the user before saving.

**Any other what-if** (new monthly cost, side income, one-off expense): `preview_scenario("cash_change", ...)`;
save the same way. New scenario kinds go in `finance/studies.py` (register in KINDS) with a test.

**House:** `max_affordable_house` (at 25%/30% of take-home) → `scenario_house` for specific prices and
down payments → savings timeline vs the "Down payment" goal → note PMI, maintenance, closing costs, and
any homes the user already owns (see `CLAUDE.local.md` / `config/manual_assets.yaml`): equity, sale/1031/HELOC paths.

**Retirement / investing:** `scenario_retirement` (needs `birth_year` in `config/profile.yaml`) → show
success probability and the contribution needed for 85% → order of operations: employer match → high-
interest debt → emergency fund (target 6 months essentials) → HSA/IRA/401k to limits (`config/tax_2026.yaml`)
→ taxable. Check allocation via `query_sql` on `holdings` when available.

**Budget review / "how am I doing":** `budget_vs_actual`, `cashflow`, `category_trends`,
`recurring_and_subscriptions`, `anomalies`. Propose concrete budget edits to `config/budget.yaml`
grounded in 6-12 month averages; apply only after the user agrees.

## Maintenance tasks Claude can do
- **Categorize leftovers:** `python -m finance uncategorized` → propose regex rules (show them first) →
  `python -m finance add-rule "<regex>" "<Category>"` after approval. Never bulk-recategorize
  `category_source='manual'` or `'monarch'` rows.
- **Monthly review:** `python -m finance report` writes `reports/review_YYYY-MM.md`; add a short narrative.
- **Annual:** update `config/tax_<year>.yaml` from IRS and state revenue-department publications; refresh home values in
  `config/manual_assets.yaml`.

## Layout
- `finance/db.py` schema + dedupe (`insert_transaction`, `merge_accounts`) · money is integer cents
- `finance/ingest/` simplefin.py (daily sync), files.py (OFX/CSV inbox), monarch_seed.py, manual.py
- `finance/analytics/core.py` · `finance/forecast/core.py` · `finance/scenarios/core.py` · `finance/tax.py`
- `finance/studies.py`: saved what-if scenarios (Scenarios page); kinds registry, generic result shape
- **Main UI:** `python -m finance app` → http://127.0.0.1:8600. `api/server.py` (FastAPI over the engine; Host allowlist + X-CFO header on writes; extra hosts such as a Tailscale name go in gitignored `config/app.yaml: allowed_hosts`) and `web/` (React + Tailwind; rebuild with `cd web && npm run build`). Legacy Streamlit: `python -m finance dashboard` (:8501).
- **Ask (chat):** `api/ask.py` runs a Claude Agent SDK session per question under the local Claude login, limited to the read-only `personal-finance` MCP tools (no built-in tools, strict MCP config, no settings/CLAUDE.md loaded). Purchase/budget questions go through `finance/advisor.py` (`budget_status`, `can_i_afford`); keep new answer logic there with tests, not in the prompt. Chat history: `chat_threads`/`chat_messages` tables, per Tailscale user. Model: `config/app.yaml: chat_model` (default sonnet).
- **Receipts & Amazon:** `finance/receipts.py` (tables `receipts`, `line_items`). A receipt photo/PDF is read by Claude (locked-down Agent SDK call, structured output), matched to its charge, and on save the charge is split by item category with tax/tip/fees spread by price (`apply`, undo with `unapply`). Amazon: upload `Retail.OrderHistory.1.csv` from Amazon's 'Request Your Data'; shipments match Amazon charges by exact amount; applying is a user click in the app (never bulk-apply from Claude). Files in `data/receipts/`.
- `config/*.yaml` user-editable settings (private); `config/examples/` templates (public)
- Tests: `.venv/Scripts/python -m pytest -q`
