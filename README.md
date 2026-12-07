# Finance Hub

**A personal finance app that runs on your own computer, with Claude as your analyst.**

Finance Hub pulls in your bank, card, loan and investment accounts, categorizes your spending, tracks a
budget, forecasts your cash two years out, and runs "what if" scenarios (like a job offer) against your real
numbers. You open it in a browser on your computer, or on your phone from anywhere, privately, through
Tailscale. Claude (through Claude Code) can read your data with read-only tools and answer questions like
*"Can I afford a $3,000 trip in March?"* or *"What does this job offer actually do to my monthly cash?"*

There's no company server and no account to create. Your data is a single SQLite file on your machine.

> **Not financial advice.** This is a decision-support tool. The tax math is a wages-only estimate. Talk to a
> CPA/CFP for equity compensation, estate planning, rental-property taxes or large Roth conversions.

---

## Contents

1. [What you get](#1-what-you-get)
2. [How your privacy works](#2-how-your-privacy-works)
3. [What you need](#3-what-you-need)
4. [Install (about 15 minutes)](#4-install)
5. [Connect your accounts](#5-connect-your-accounts)
6. [Make it yours (config files)](#6-make-it-yours)
7. [Open the app](#7-open-the-app)
8. [Keep it running and syncing every day](#8-keep-it-running-and-syncing-every-day)
9. [Use it from your phone (Tailscale)](#9-use-it-from-your-phone)
10. [Use it with Claude](#10-use-it-with-claude)
11. [Scenarios: job offers and other what-ifs](#11-scenarios)
12. [Backups and restore](#12-backups-and-restore)
13. [Everyday commands](#13-everyday-commands)
14. [Troubleshooting](#14-troubleshooting)
15. [How the code is organized and how to extend it](#15-how-the-code-is-organized)

---

## 1. What you get

| Page | What it does |
|---|---|
| **Home** | Net worth, safe-to-spend for the next 30 days, upcoming bills, recent activity |
| **Review** | New transactions to check, with suggested categories. Fix one and it can become a rule |
| **Ask** | Chat with Claude about your money, from your phone too. It answers from your real numbers |
| **Activity** | Search, filter, recategorize and split transactions; attach receipts |
| **Plan** | Big upcoming expenses, how much to set aside for each, and a 2-year cash forecast (with bad/good cases) |
| **Budget** | Budget vs actual by category, with rollover for lumpy categories |
| **Scenarios** | Saved what-ifs: job offers, new monthly costs, side income. Each one is a forecast against your real data |
| **Issues** | Stale accounts, uncategorized spending, unusual charges, budget problem areas |

Plus a command-line tool (`python -m finance ...`), encrypted daily backups, receipt itemizing (photo → line
items → split charge), Amazon order matching, and a read-only MCP server so Claude Code can analyze your data.

---

## 2. How your privacy works

**What stays on your computer**
- All your financial data: `data/finance.db` (accounts, transactions, balances, budgets, scenarios, chat history).
- Your settings: `config/*.yaml` (budget, goals, home values, salary, rules).
- Bank credentials: you never give this app your bank passwords. SimpleFIN gives it a *read-only* access
  token, which is stored in your operating system's keychain (Windows Credential Manager / macOS Keychain).

**What goes out, and only when you use it**
- **SimpleFIN** sends your transactions *to* your computer during a sync.
- **Claude:** when you ask a question (the Ask page or Claude Code), the figures needed to answer it go to
  Anthropic under your own Claude account, the same as any Claude conversation. Receipt photos you upload are
  read by Claude the same way. If you never use Ask/receipts/Claude Code, nothing goes to Claude.
- **Tailscale** (optional) connects your phone straight to your computer over an encrypted private network.
  The app is never exposed to the public internet.

**What's public in this repo vs private on your machine**

| Public (in git) | Private (gitignored, never committed) |
|---|---|
| All code: `finance/`, `api/`, `web/`, `mcp_server.py` | `data/`: your database, receipts, logs, chat history |
| `config/examples/`: templates with made-up numbers | `config/*.yaml`: your real settings, budget, goals, assets, rules |
| `config/categories.yaml`, `config/tax_2026.yaml` (public tax tables) | `inbox/`: bank files you download |
| `CLAUDE.md`: generic instructions for Claude | `reports/`: generated monthly reviews |
| Tests, using made-up data | `CLAUDE.local.md`: your personal notes for Claude |

The `.gitignore` works like a deny-list: **every** YAML in `config/` is ignored except the two shared files,
so a new personal config file can't be committed by accident. If you fork this repo, run `git status` before
every commit and make sure nothing from `data/` or `config/*.yaml` shows up.

---

## 3. What you need

| Thing | Why | Cost |
|---|---|---|
| A computer that's on most of the time (Windows 10/11 is the main target; macOS/Linux work with small changes noted below) | Runs the app and the daily sync | |
| [Python 3.11+](https://www.python.org/downloads/) (on Windows, tick **"Add python.exe to PATH"** during install) | The engine | Free |
| [Node.js 20+](https://nodejs.org/) | Builds the web app (once, and after updates) | Free |
| [Git](https://git-scm.com/downloads) | Download the code | Free |
| [SimpleFIN Bridge](https://beta-bridge.simplefin.org) account | Read-only connection to your banks | About $15/year (check their site) |
| [Claude Code](https://claude.com/claude-code) with a Claude subscription *(optional but recommended)* | The analyst: Ask chat, receipts, scenario write-ups | Your Claude plan |
| [Tailscale](https://tailscale.com/) *(optional)* | Open the app on your phone, anywhere | Free for personal use |

No SimpleFIN? You can still use the app by downloading OFX/QFX/CSV files from your bank (see section 5).

---

## 4. Install

Open **PowerShell** (Windows) or **Terminal** (macOS/Linux) and run these one block at a time.

**4.1 Download the code**
```powershell
cd $HOME
git clone https://github.com/cjneale-data/Financehub.git finance
cd finance
```

**4.2 Create a private Python environment and install the engine**
```powershell
# Windows
python -m venv .venv
.venv\Scripts\python -m pip install -r requirements.txt
```
```bash
# macOS / Linux
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
```
> On macOS/Linux, wherever this guide says `.venv\Scripts\python`, use `.venv/bin/python`.

**4.3 Build the web app**
```powershell
cd web
npm install
npm run build
cd ..
```

**4.4 Create your private config and the database**
```powershell
.venv\Scripts\python -m finance init
```
This copies every template from `config/examples/` into `config/` (only files you don't already have) and
creates `data/finance.db`. The copies are yours and git ignores them.

**4.5 Check that everything works**
```powershell
.venv\Scripts\python -m pytest -q
```
You should see all tests pass. The tests use made-up data and never touch your database.

---

## 5. Connect your accounts

### Option A: SimpleFIN (automatic, recommended)
1. Go to **https://beta-bridge.simplefin.org**, create an account and subscribe.
2. Click **Connect an institution** and add each bank, credit card, loan and brokerage you use.
3. Click **Create a setup token** (or **New app connection**) and copy the long token.
4. Claim it. This swaps the one-time token for a read-only access URL kept in your OS keychain:
   ```powershell
   .venv\Scripts\python -m finance simplefin-claim PASTE_TOKEN_HERE
   ```
5. Pull the last 90 days:
   ```powershell
   .venv\Scripts\python -m finance sync --days 90
   ```
6. See what came in: `.venv\Scripts\python -m finance accounts`

To disconnect later, revoke the app on the SimpleFIN site and run `python -m finance simplefin-forget`.

### Option B: Bank files (OFX/QFX/CSV)
1. Download transactions from your bank's website. Prefer **OFX/QFX** ("Quicken" / "Money" format), which
   needs no setup.
2. Put the files in the `inbox/` folder (create it if it isn't there).
3. Run `.venv\Scripts\python -m finance import`.
4. For **CSV** files, describe the columns once in `config/importers.yaml` (the example shows how).

### Option C: Coming from Monarch Money (keeps your history and categories)
1. In Monarch: **Settings → Data → Download transactions**. Optionally download each account's balance history too.
2. Put the CSVs in `inbox/` and run `.venv\Scripts\python -m finance import`.
3. Connect the same accounts through SimpleFIN (Option A) for ongoing syncing.
4. Merge each Monarch account into its live twin so history and new data line up. List both with
   `python -m finance accounts`, then for each pair:
   ```powershell
   .venv\Scripts\python -m finance link-account "monarch:<Monarch account name>" "<SimpleFIN account id>"
   ```
   Overlapping transactions are de-duplicated and keep your Monarch categories.

### Things with no bank feed (homes, cars, a 401k SimpleFIN misses)
Edit `config/manual_assets.yaml` (values, mortgage balance/rate/payment, ownership share) and run:
```powershell
.venv\Scripts\python -m finance assets
```
Update the value and `as_of` date every few months. Each update becomes a point in your net-worth history.

---

## 6. Make it yours

All of these live in `config/`, are private, and are plain text. Edit them in any text editor (Notepad works).

| File | What to put in it | Needed for |
|---|---|---|
| `app.yaml` | `app_name` (e.g. "Sam's Finances"), the model for Ask, and your Tailscale hostname | App name, phone access |
| `profile.yaml` | Birth year, state, filing status, salary, 401(k) %, employer match | Retirement, tax, job-offer scenarios |
| `budget.yaml` | Monthly income and a budget per category | Budget page, "On budget" forecast |
| `goals.yaml` | Savings goals with targets and deadlines | Goal tracking in Plan |
| `manual_assets.yaml` | Homes, cars, mortgages, offline accounts | Net worth |
| `rules.yaml` | Regex rules that auto-categorize transactions | Fewer transactions to review |
| `importers.yaml` | CSV column layouts | Option B CSV imports |

**Your state's income tax:** `config/tax_2026.yaml` includes federal tables, FICA, contribution limits and an
example flat-tax state. If your state isn't listed, add a row under `state:` (rate and standard deduction from
your state's revenue department) and set `state:` in `profile.yaml`. Without a row, state tax is treated as $0.
Update the file each January.

**Don't want to write a budget by hand?** Ask Claude: *"Propose a budget from my last 12 months of spending
that leaves $300/month extra."* It proposes, you approve, and it writes `budget.yaml`.

---

## 7. Open the app

```powershell
.venv\Scripts\python -m finance app
```
Then open **http://127.0.0.1:8600**. Leave that window open while you use it, or set it up to run on its own
(next section).

The app only listens on your own computer (127.0.0.1). Other devices on your Wi-Fi can't reach it. Phones
reach it through Tailscale (section 9).

---

## 8. Keep it running and syncing every day

### Windows (one command)
```powershell
powershell -ExecutionPolicy Bypass -File scripts\install_windows_tasks.ps1
```
This creates two scheduled tasks for your user (no admin needed):
- **FinanceHub App** starts the app when you log in and restarts it if it ever stops. Log: `data\app.log`.
- **FinanceHub Daily Sync** runs `sync_daily.cmd` at 6:30 AM: SimpleFIN sync for the last 10 days (so
  late-posting transactions are caught), inbox import, then an encrypted backup. If the PC was asleep or
  off, it runs as soon as it can. Log: `data\sync.log`.

Change the time with `-SyncTime "7:15AM"`. Remove both with
`Unregister-ScheduledTask -TaskName "FinanceHub App","FinanceHub Daily Sync"`.

**Is the daily sync working?** Run `.venv\Scripts\python -m finance status` to see the latest syncs. The
sidebar in the app also shows "Synced <time>". Check `data\sync.log` for errors.

> Both tasks run while you're logged in. To let the computer reach the app while you're away, set it to never
> sleep (Settings → System → Power) or at least stay awake while plugged in.

### macOS
Use `launchd`. Create `~/Library/LaunchAgents/finance.app.plist` that runs
`<repo>/.venv/bin/python <repo>/run_app.pyw` with `RunAtLoad` and `KeepAlive` set, and a second one that runs
`python -m finance sync --days 10 && python -m finance import && python -m finance backup` with a
`StartCalendarInterval` of 6:30. Load them with `launchctl load <plist>`.

### Linux
Use a `systemd --user` service for `run_app.pyw` and a timer (or `cron`) for the sync commands above.

---

## 9. Use it from your phone

Tailscale makes a private, encrypted network between *your* devices. Your phone talks straight to your
computer, and nobody else can reach the app.

1. Install Tailscale on the computer and on your phone, and sign in to both with the same account.
2. On the computer, publish the app on your private network (HTTPS, tailnet-only):
   ```powershell
   tailscale serve --bg 8600
   ```
   It prints an address like `https://mypc.tail1234.ts.net`.
3. Tell the app to accept that name. In `config/app.yaml`:
   ```yaml
   allowed_hosts:
     - mypc.tail1234.ts.net
   ```
   Then restart the app (or log out and back in if you use the scheduled task).
4. On your phone, open `https://mypc.tail1234.ts.net`. Use **Share → Add to Home Screen** and it opens like an app.

Use `tailscale serve`, **never** `tailscale funnel`. Funnel would put the app on the public internet.

The app rejects requests for any hostname not on its list, and every change it makes requires a special
header that other websites can't send. This protects you from malicious web pages even on your own computer.

---

## 10. Use it with Claude

### In Claude Code (the deep-analysis mode)
Open Claude Code **in the repo folder**. The included `.mcp.json` connects a read-only `personal-finance`
server: Claude can query your data and run the deterministic calculators, but it can't change anything
through it. `CLAUDE.md` tells Claude how to behave: numbers only from tools, ranges instead of single
points, assumptions stated, privacy rules.

> **macOS/Linux:** edit `.mcp.json` and change `.venv/Scripts/python.exe` to `.venv/bin/python`.

Things to ask:
- "How am I doing this month? Anything I should worry about?"
- "Can I afford a $35,000 car if I finance $25k at 6%?"
- "I got a job offer: $118k base, 10% bonus, 4% match, $2k signing. I make $105k now with a 3% match. What changes?"
- "Am I on track to retire at 60? What would I need to contribute for an 85% chance?"
- "How much house can I afford, and what would a $400k house do to my cash?"
- "Find my uncategorized transactions and propose rules."
- "Write this month's review."

**Personal context for Claude:** create `CLAUDE.local.md` in the repo folder (gitignored) with things like
"I co-own a rental with my sibling" or "I'm in Colorado". Claude Code reads it with `CLAUDE.md`.

### In the app (Ask page)
The Ask page runs Claude on your computer under your own Claude Code login, limited to the same read-only
tools. You need to have signed in to Claude Code once on the computer (`claude` in a terminal). Pick the
model in `config/app.yaml` (`chat_model`). Each person reaching the app through Tailscale gets their own chat history.

---

## 11. Scenarios

The **Scenarios** page holds saved what-ifs. Each one runs against your real balances, bills and spending,
and is stored only in your local database.

**Job offer** compares your current job and the offer after federal, state and FICA tax, including:
- take-home change per month (after commute costs)
- total compensation change (401(k) match, HSA, benefits, equity after tax)
- first-year cash impact (signing bonus after tax, minus moving costs and unvested pay you'd forfeit)
- retirement success odds, staying vs switching (Monte Carlo; needs `birth_year` in `profile.yaml`)
- your 2-year cash forecast with and without the switch, plus value per hour worked including commute
- warnings, such as more pay but less going into retirement, or a dip below your cash cushion

**Cash what-if** covers any one-time and/or monthly change (daycare, a car payment, side income, a sabbatical)
projected through the same forecast.

**Three ways to create one**
1. **In the app:** Scenarios → **New scenario** → fill in the form → **Run & save**. Current-job fields
   pre-fill from `profile.yaml`.
2. **Ask Claude Code** to model it and save it. It previews with read-only tools, then saves with the CLI and
   can post a write-up to the scenario's **Notes**:
   ```powershell
   .venv\Scripts\python -m finance study new job_offer --title "Acme offer" --inputs offer.json
   .venv\Scripts\python -m finance study note 1 --file analysis.md
   ```
   Example `offer.json` (percent fields are whole numbers, so `6` means 6%):
   ```json
   {"cur_salary": 95000, "cur_k401_pct": 6, "cur_match_pct": 50, "cur_match_cap_pct": 6,
    "new_salary": 110000, "new_bonus": 8000, "new_k401_pct": 6, "new_match_pct": 100, "new_match_cap_pct": 4,
    "new_health_premium_annual": 2400, "new_commute_hours_week": 3, "signing_bonus": 5000,
    "start_date": "2027-03-01"}
   ```
   Keep files like this outside the repo, or in `inbox/` or `data/` (both ignored).
3. **Re-run** any saved scenario after new data syncs, and the numbers update.

List them with `python -m finance study list`, see the fields with `python -m finance study kinds`.

---

## 12. Backups and restore

`python -m finance backup` (also part of the daily sync) writes an encrypted, compressed copy of your database
to `Documents/FinanceBackups` and keeps the last 30. The encryption key lives in your OS keychain.

**Save your key somewhere safe now.** Without it, the backups can't be opened if your computer dies:
```powershell
.venv\Scripts\python -c "from finance.backup import export_key; print(export_key())"
```
Put the printed key in your password manager. Restore:
```powershell
.venv\Scripts\python -c "from finance.backup import restore; print(restore(r'PATH\TO\finance_YYYYMMDD_HHMMSS.db.gz.enc', r'data\finance.db', key='YOUR_KEY'))"
```
Your `config/` folder isn't in the backup. Copy it somewhere private too (it's small).

---

## 13. Everyday commands

Run from the repo folder with `.venv\Scripts\python -m finance <command>`:

| Command | What it does |
|---|---|
| `sync --days 10` | Pull new transactions from SimpleFIN |
| `import` | Import files in `inbox/` |
| `assets` | Reload `manual_assets.yaml` (homes, mortgages) |
| `status` | Recent syncs and categorization counts |
| `accounts` | Every account with transaction counts and dates |
| `uncategorized` | Transactions with no category |
| `add-rule "<regex>" "<Category>"` | New auto-categorization rule, applied right away |
| `snapshot` · `budget` · `cashflow` · `recurring` · `anomalies` | Quick reports in the terminal |
| `forecast --basis 12m` · `bills` · `plan` | Cash forecast, upcoming bills, planned expenses |
| `study list` · `study show <id>` | Saved scenarios |
| `report` | Writes `reports/review_YYYY-MM.md` |
| `backup` | Encrypted backup now |
| `app` | Start the web app |

`python -m finance -h` lists everything.

---

## 14. Troubleshooting

| Problem | Fix |
|---|---|
| Page says "web app not built" | `cd web && npm install && npm run build` |
| Phone shows "Invalid host header" | Add the exact Tailscale name to `allowed_hosts` in `config/app.yaml`, then restart the app |
| Port 8600 already in use | The app is already running (scheduled task). Open http://127.0.0.1:8600 |
| Sync error `403` | SimpleFIN access was revoked or expired. Create a new setup token and run `simplefin-claim` again |
| Sync error mentioning a redirect or timeout | Usually temporary on SimpleFIN's side; the next daily run picks up the missed days (it looks back 10 days) |
| An account stopped updating | Check the SimpleFIN site. Banks sometimes need you to reconnect. The Issues page lists stale accounts |
| Ask says it can't run | Sign in to Claude Code once on this computer (`claude` in a terminal) |
| Duplicate transactions after importing files and syncing | Run `accounts` and merge the twins with `link-account` |
| Retirement odds missing | Set `birth_year` in `config/profile.yaml` |
| State tax shows $0 | Add your state under `state:` in `config/tax_2026.yaml` and set `state:` in `profile.yaml` |

---

## 15. How the code is organized

```
finance/                 the engine (pure Python, money stored as integer cents)
  db.py                  schema, de-duplication, account merging
  ingest/                simplefin.py (bank sync) · files.py (OFX/CSV inbox) · monarch_seed.py · manual.py
  analytics/core.py      net worth, cash flow, budget vs actual, recurring bills, anomalies
  planning.py            bill schedule, spending profile, 2-year cash forecast, safe-to-spend
  forecast/core.py       Monte Carlo retirement, goal timelines
  scenarios/core.py      big purchase, job change, house, retirement calculators
  studies.py             saved Scenarios (kinds registry, storage)
  advisor.py             "can I afford it" and budget-status answers used by the Ask chat
  tax.py                 federal + FICA + flat state tax estimate (reads config/tax_<year>.yaml)
  receipts.py            receipt reading, Amazon matching, charge splitting
api/server.py            local JSON API + serves the built web app (127.0.0.1:8600)
api/ask.py               Ask chat: Claude Agent SDK session limited to read-only tools
web/                     React + Tailwind front end (npm run build → web/dist)
mcp_server.py            read-only MCP server for Claude (SQLite read-only mode + query authorizer)
config/examples/         templates for your private config
scripts/                 Windows scheduled-task installer
tests/                   pytest suite with made-up data
```

**Add your own scenario type** (say, "Buy vs lease a car"):
1. In `finance/studies.py`, write `run_buy_vs_lease(conn, inputs) -> dict` that returns the generic result shape
   described at the top of the file (`headline`, `metrics`, optional `table` and `forecast`, `flags`, `assumptions`).
2. Add a `Kind(...)` with its `fields` to `KINDS`. The web form, the result page, the CLI and the MCP tools
   pick it up automatically. No front-end work is needed.
3. Add a test in `tests/test_studies.py` with made-up numbers.

**Ground rules for contributions:** no real personal data anywhere in code, tests, examples, screenshots or
issues. Calculations live in Python with tests, not in prompts.
