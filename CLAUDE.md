# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with this repository.

## What this is

**Revenue Console** — a hotel inventory and revenue-automation tool. Selenium (and, for the PMS side, a reverse-engineered JSON API) collects inventory from the hospitality PMS and D-EDGE, the backend normalizes and combines those datasets, a yield engine calculates online allocation/BAR decisions, and automation flows can push allotment and pricing changes back to the PMS and D-EDGE.

- `backend/` — Flask API, data processing, Selenium integrations, and automation pipeline
- `frontend/` — Vue 3 + TypeScript + Vite SPA

## Commands

Backend (from `backend/`):

```bash
pip install -r requirements-dev.txt
python run.py
```

Frontend (from `frontend/`):

```bash
npm install
npm run dev
npm run build
npm run preview
```

Backend tests live in `backend/tests/` (`PYTHONPATH=backend pytest -q backend/tests` from the repository root). `.github/workflows/verify.yml` runs Python tests and `npm run build` on PRs.

## Backend architecture

`backend/app/__init__.py` is the Flask app factory and registers four blueprints:

- `routes/main.py` — individual scrape/process/yield/allotment/BAR actions and SSE progress streams
- `routes/database_routes.py` — read-only SQLite data endpoints
- `routes/pipeline_routes.py` — end-to-end pipeline control and SSE progress stream
- `routes/auth_routes.py` — operator session authentication and CSRF token issuance

Source code is organized by responsibility:

- `integrations/pms/` — hospitality PMS scraping and allotment automation
- `integrations/dedge/` — D-EDGE inventory scraping and BAR updates
- `inventory/` — PMS/CM processing, inventory combination, allocation persistence
- `revenue/` — yield engine and BAR-rate processing
- `pipeline/` — full workflow orchestration
- `infrastructure/` — shared runtime-path helpers

### Runtime data

For backward compatibility, runtime data remains in:

`backend/app/scraper/data/`

The source-code refactor does **not** move existing SQLite databases, uploads, screenshots, or HTML debug artifacts. This directory was briefly tracked in git (2026-09-26 to 2026-10-01) so pipeline output would have history, but that produced working-tree churn on every run instead - as of 2026-10-01 it's gitignored again, with one deliberate exception: `scheduled_fast_pipeline_config.json` (the Fast API Pipeline CLI's default config, not generated output) stays tracked. The persistent D-EDGE Chrome profile remains gitignored at:

`backend/app/scraper/.dedge_profile/`

Use `infrastructure/paths.py` instead of constructing these paths manually.

### Data pipeline

1. `integrations/pms/inventory_scraper.py` — scrapes PMS availability and writes `pms_inventory_raw.db`, then runs PMS processing.
2. `inventory/pms_processor.py` — writes `pms_inventory_processed.db`.
3. `integrations/dedge/inventory_scraper.py` — exports D-EDGE room planning data and runs CM processing.
4. `inventory/channel_manager_processor.py` — writes `cm_inventory_processed.db`.
5. `inventory/inventory_combiner.py` — writes `combined_inventory.db`.
6. `revenue/yield_engine.py` — writes `inventory_allocation.db` (table `daily_inventory_allocation`); season tier comes from the editable season calendar, and per-room release/suite routing from the editable allotment rules (see below).
7. `integrations/pms/allotment_updater.py` and `other_room_allotment_updater.py` — push calculated allotments into the PMS.
8. `integrations/dedge/bar_updater.py` — pushes BAR levels into D-EDGE.

`pipeline/runner.py` orchestrates the automated seven-step workflow:

PMS scrape → D-EDGE scrape → combine → yield → verify → PMS allotment → D-EDGE BAR.

### Season calendar

`revenue/season_calendar.py` + `routes/season_calendar_routes.py` + `SeasonCalendarView.vue` (`/season-calendar`). Step 6 of the pipeline (`revenue/yield_engine.py`) assigns each date a season tier (`Peak`/`High`/`Shoulder`/`Normal`, which sets the BAR floor - Shoulder shares Peak/High's BAR2 scarcity ceiling) by looking up operator-edited named date ranges in `season_calendar.db`, instead of a hardcoded Jul–Aug/Christmas-New-Year rule. Entries are specific dated ranges, not recurring annual rules - the operator adds next year's Nyepi, Lunar New Year, Lebaran, Easter, Australian school holidays, events, etc. by hand, the same way the table's migrated-in Jul-Aug/Christmas rows (seeded 2020-2026 only, `season_calendar.SEED_YEARS`) need yearly extension past that. When ranges overlap, the higher tier wins.

### Allotment rules

`revenue/allotment_rules.py` + `routes/allotment_rules_routes.py` + `AllotmentRulesView.vue` (`/allotment-rules`). Replaces what used to be hardcoded per-room-type dispatch in `yield_engine.py` with a settings document in `allotment_rules.db`: a release rule per room type (`tiered` bucket schedule, `keepBack` a fixed amount, or `sellAsRemaining`), the Deluxe-Suite-borrows-from-Premiere-Suite trigger (threshold/amount), and suite upgrade routing/buffers/holds (the same shape `upgrade_reserves.load_policy` already validated, previously only loadable from a JSON file via the `ALLOCATION_POLICY_PATH` env var with no UI). The env var still takes precedence when set - `load_policy`'s fallback, when neither an explicit policy nor that env var apply, now reads the saved suite-routing settings instead of hardcoded defaults.

### Stop sale emails

`stop_sale/` + `routes/stop_sale_routes.py` + `StopSaleView.vue` (`/stop-sale`). Reads `combined_inventory.db`: a date stops sale for every room type when occupancy >= the occupancy threshold, or for a single room type when its remaining rooms <= that room type's threshold. The operator ticks dates and presses Send - nothing is automatic. One email per recipient (no CC) over SMTP configured by `SMTP_*` env vars in `backend/.env`; recipients, rule/email settings and send history live in `stop_sale.db`. Sends recompute closures server-side; the browser only supplies the ticked dates.

### RMS (forecast & pace)

`revenue/rms_forecast.py` + `revenue/booking_events.py` + `routes/rms_routes.py` + `RmsView.vue` (`/rms`). Forecast uses independently refreshed, persistent PMS report sections. Pace reads append-only observed versions in `booking_events.db` (PII-free master folios; cancelled = `L`); earlier reconstructed history is labeled estimated. `booking_events._active()` excludes Waiting list/Queue (`Q`) and No-show (`N`) from the room count, but not Tentative (`T`) - on this property's PMS, a Tentative hold impacts occupancy the same as a Definite reservation, so it counts as on-the-books too (including a Tentative reservation that's later cancelled, which then shows up as a cancellation). `_matches()` likewise does not exclude zero-rate reservations - a zero rate is as likely to be a Tentative hold whose rate hasn't been loaded yet as a genuine complimentary/house-use room, so whether a reservation counts is purely a function of status, not rate. Pace's "rooms" counts confirmed reservations from `ReportReservationStatus`, which carries no room-assignment field at all, while the PMS's own `ReportForecastOccupancy` (`roomsSold`/`RoomUsed`, the Forecast tab's `hotel` section) almost certainly reflects actual room-inventory blocks, assigned closer to arrival for many bookings. The two numbers measure different things and will never fully reconcile, so **occupancy %** anywhere in the app (the pace table's `Occ.` column, `revenue_briefing.summarise()`, the `get_revenue_briefing` MCP tool) is sourced from the PMS's `roomsSold`/`roomCount`, not from pace's room count - pace's own room count stays available as the OTB/pickup/production figure, a distinct and equally legitimate "confirmed demand" metric, just not "occupancy". A per-date mismatch between the two still surfaces as the pace table's "Check booking/PMS room difference" flag. PMS occupancy is read through `rms_forecast.hotel_occupancy()`, which answers any date range from one shared, always-warm `ReportForecastOccupancy` window (today + 366 days) instead of `cached_forecast()`'s exact start/days key - an unseen range used to come back empty while its fetch ran, silently dropping occupancy. Pace rows carry `occupancy` + `occupancySource` (`pms`, or `inventory` = last pipeline run while a PMS fetch is still pending, in which case the report isn't cached via `report_cache.no_store()`). `/api/rms/occupancy?wait=` blocks until the PMS window loads; the MCP's `get_occupancy` and `get_pace` use it so Claude always gets the PMS figure. After initial backfill, daily and weekly syncs revisit future and in-house arrivals. Local settings provide revenue rules, attention thresholds and monthly targets; notes and exports support meetings. Current behavior and limitations: `docs/rms-improvements.md`; original endpoint findings: `docs/rms-plan.md`.

Each reservation also carries `nationality`/`nationality_id` (`NationalityDescription`/`NationalityId`) and `group`/`group_id`/`group_description` (`GroupId`/`GroupDescription` - the GIT/FIT signal, `group_description` non-empty means a group-block booking). Nationality is unlike company/market: it's unknown until check-in, so it arrives naturally through ordinary version diffing rather than the one-time-per-process company/group backfill in `booking_events._connect()` (forcing today's value into an old snapshot would misrepresent that past point in time). Both are available as pace/report filters (`nationalityIds`, `group`) and as `build_reports()` production dimensions, surfaced on `/rms`, `/rms/online`, `/rms/company-analytics` and the company-analytics-mirroring `/rms/nationality-analytics` (`RmsNationalityAnalyticsView.vue`).

### MCP server

`mcp-server/` is a read-only MCP server (separate `mcp` compose service, opt-in via `COMPOSE_PROFILES=mcp`) so Claude can query the console's data. It is a thin HTTP client of the backend's GET endpoints, authenticated with a personal API key (`app/accounts/mcp_keys.py`, minted from the `/mcp-access` page - `routes/mcp_keys_routes.py`) sent as a bearer token - it never opens the SQLite files directly. The server holds no identity of its own for `--http`: each caller's `Authorization` header is forwarded to the backend as-is per request (`ctx.headers` via the MCP SDK's `Context`), so creating/rotating/revoking a key takes effect on that caller's next call with no `.env` edit or restart; `REVENUE_CONSOLE_API_KEY` is a stdio-only fallback, since that transport has no per-request header to forward. When adding or renaming a GET endpoint that answers a data question, consider adding a tool in `mcp-server/server.py`; its tests verify every called path exists. Setup: `mcp-server/README.md`.

### Progress streaming

Long-running operations run in background threads and use SSE for live logs.

- PMS scraping uses `scraping_progress` in `routes/main.py`.
- Allotment and BAR operations share `log_queue` from `app/shared.py`.
- The full pipeline republishes progress through its own `pipeline_queue`.

## Frontend architecture

Vue Router lives in `src/router.ts`. Routed components use the `*View.vue` naming convention:

- `DashboardView.vue`
- `InventoryCollectionView.vue`
- `InventoryDataView.vue`
- `YieldManagementView.vue`
- `AllotmentManagementView.vue`
- `BarPricingView.vue`
- `AutomationPipelineView.vue`

The existing public route URLs remain unchanged.

The shared axios instance uses a relative base URL and Vite proxies `/api` to the Flask backend during development.

## Security

`APP_SESSION_SECRET` must be configured on the backend, and at least one operator account must exist (`backend/scripts/bootstrap_admin.py` creates the first one), before authenticated API endpoints become available. Operators log in with a per-account username/password (`app/accounts/users.py`), gated by fine-grained permissions (`app/accounts/permissions.py`); any logged-in account can also mint a personal API key from `/mcp-access` (`app/accounts/mcp_keys.py`) to call the API as a bearer token instead of a session cookie - it carries exactly that account's own permissions. The UI is gated by `AuthGate.vue` and the axios client attaches CSRF tokens on writes (bearer-token requests skip CSRF, since browsers never attach them automatically). Never introduce provider credentials via `VITE_*` frontend variables. BAR partial-run recovery is implemented in `integrations/dedge/bar_checkpoint.py`.

The DeepSeek-backed chat/assistant page (`InventoryAssistantView.vue`) and its `routes/assistant_routes.py` server-side proxy were removed - the feature called DeepSeek with a hardcoded API key. Both the DeepSeek key and the D-EDGE password were previously embedded in public frontend history: rotate/revoke them immediately; see `SECURITY.md`. Removing the source file does not do that.

## Production server access

The production deployment runs on a Windows laptop reachable via SSH over a Cloudflare tunnel (not the public hotel Wi-Fi, which is firewalled off). From a machine with `cloudflared` installed, add to `~/.ssh/config`:

```
Host console2-ssh
  HostName ssh-console2.krisnatha.com
  User "The Anvaya Bali"
  ProxyCommand cloudflared access ssh --hostname %h
```

Then `ssh console2-ssh`. Key-based auth is set up; password login may still be enabled server-side.

- Log in as the **`The Anvaya Bali`** Windows account, not `User` - the repo checkout, git install, and Docker Desktop all belong to that account. Logging in as `User` hits a git "dubious ownership" error and can't find `git` on PATH.
- Remote shell is `cmd.exe` (Windows OpenSSH default) - use Windows path syntax (`C:\...`, `&&`/`&` separators, double-quoted paths with spaces), not bash.
- Project path: `C:\Users\The Anvaya Bali\Documents\revenue-console`
- `git.exe` isn't on PATH over SSH; use the full path: `C:\Users\The Anvaya Bali\AppData\Local\Programs\Git\cmd\git.exe`
- The server checkout tracks `origin/main` (not `docker-production`) and deploys via `docker compose`. `docker ps` shows four containers: `revenue-console-frontend`, `revenue-console-backend`, `revenue-console-scheduler`, and `revenue-console-cloudflared` (the tunnel exposing the app itself, separate from the SSH tunnel above).
- This is a live system serving real traffic - treat rebuilds/restarts as having real downtime, and confirm with the user before running them.

### Docker builds over SSH

`docker compose build` fails over this SSH session with `error getting credentials` / `A specified logon session does not exist`. Cause: SSH key-based (pubkey) logins get a Windows logon type that never sees the account password, so Docker Desktop's credential helper can't unlock DPAPI-protected secrets - this happens even for pulling fully public images (node, python, nginx base images), and isn't fixable by editing `~/.docker/config.json` (tried: removing `credsStore`, disabling BuildKit, switching Docker context - none bypass it, since Desktop forwards credentials at the engine level, not the CLI config level).

Working fix: a Windows Scheduled Task with **"Run whether user is logged on or not"**, which does have DPAPI access. The task runs `scripts/deploy.cmd` (`docker compose build && docker compose up -d`, both steps logged with start/finish timestamps and exit code to `deploy.log` in the repo root, gitignored by `*.log`).

**Status (2026-10-12): working.** `revenue-console-deploy` is registered (runs as `The Anvaya Bali`, logon mode Interactive/Background) and a triggered run completed with `Last Result: 0` and `Deploy finished ... exit code 0` in `deploy.log`.

Earlier runs failed silently (`schtasks /run` said `SUCCESS: Attempted to run...` but `Last Result` stayed `267011` and no `deploy.log` appeared). Task history (event 104, `LogonUserExEx` error `0x80070569`) plus Security event 4625 (logon type 4, status `0xC000015B`, "The user has not been granted the requested logon type") showed the cause: a stored-password task logs on as a **batch job**, and only Administrators, Backup Operators and Performance Log Users hold `SeBatchLogonRight` by default - the standard `The Anvaya Bali` account didn't. `register-deploy-task.ps1` now grants that right (via `secedit`). The task ACL was never the problem.

`The Anvaya Bali` can't read the Task Scheduler event log or use the CIM cmdlets (`Get-ScheduledTaskInfo`) - use `schtasks /query /tn revenue-console-deploy /v /fo list` for status, and an elevated session for event history (task history is now enabled).

Setup (already done; repeat only if the task is lost, or after changing the Windows password - the task keeps the old one and will fail to start). Run locally at the machine, not over SSH:

```powershell
Start-Process powershell -Verb RunAs -ArgumentList '-NoExit -ExecutionPolicy Bypass -File "C:\Users\The Anvaya Bali\Documents\revenue-console\scripts\register-deploy-task.ps1"'
```

- `The Anvaya Bali` is a standard (non-admin) account; the admins are `User` and `Administrator`. Registering a stored-password task needs admin (unelevated it fails with `Access is denied`), so this elevates - approve the UAC prompt with the `User` account. The script still registers the task to run as `The Anvaya Bali` (`-UserName` parameter).
- It prompts for `The Anvaya Bali`'s Windows password in a dialog - never via a `schtasks /rp` argument, which would leak it into shell history/process logs.
- Because an admin creates the task, `The Anvaya Bali` can't read or run it by default (`schtasks /query` → `Access is denied`). The script appends a read/run ACE for that account to the task's security descriptor and grants it "Log on as a batch job". To re-apply only those grants, add `-GrantOnly` (no password prompt).
- From a Claude Code session, launch it with `Start-Process ... -Verb RunAs` as above. Running it via the `!` prompt prefix goes through Git Bash, which strips backslashes from paths.

Deploying over SSH (cmd.exe):

```
"C:\Users\The Anvaya Bali\AppData\Local\Programs\Git\cmd\git.exe" -C "C:\Users\The Anvaya Bali\Documents\revenue-console" pull
schtasks /run /tn revenue-console-deploy
type "C:\Users\The Anvaya Bali\Documents\revenue-console\deploy.log"
```

`schtasks /run` returns immediately; re-check `deploy.log` until the "Deploy finished" line appears. Commands that don't pull images (`docker compose ps`, `logs`, `restart`) can run directly over SSH.
