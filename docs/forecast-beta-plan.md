# Forecast & Price Recommendation (Beta): plan

Status: draft for discussion, 2026-12-04. Nothing here is built yet.

## Goal

Add a predictive layer that forecasts each stay date's **final occupancy**
using linear regression. It then shows what BAR the existing matrix *would*
choose if it priced on that forecast instead of today's on-the-books occupancy.
Later phases add comp-set rates and price sensitivity.

It runs as a **beta in shadow mode**. It only advises. It never pushes to the PMS
or D-EDGE, and the live yield engine never reads from it, until the backtest and
a live shadow period show that it beats the current rules.

## Guardrails: don't touch the current code

- All new code lives in a new package: `backend/app/forecast_beta/`.
- It has its own database, `backend/app/scraper/data/forecast_beta.db`. It only
  **reads** `booking_events.db`, `season_calendar.db`, `fast_pipeline_logs.db`
  and `combined_inventory.db`, and never writes to them.
- `yield_engine.py`, `bar_updater.py`, the pipelines and the allotment
  updaters are left unchanged.
- The only edits to existing files are additive registrations:
  1. register the new blueprint in `backend/app/__init__.py`;
  2. add one permission key, `view_forecast_beta`, in `accounts/permissions.py`;
  3. add one route in `frontend/src/router.ts` and one sidebar link.
- A kill switch, `FORECAST_BETA_ENABLED=false` in `backend/.env`, turns the
  blueprint and the page off completely.
- Tests in `backend/tests/test_forecast_beta_*.py`. A guard test confirms that
  the yield engine's output is identical with the beta on or off.

## Phase 0: start the BAR history log (do first, it's cheap)

The console only remembers the *last* BAR pushed per date
(`bar_last_applied.json`), and `daily_inventory_allocation` is overwritten
every run. The Fast Pipeline run history (`fast_pipeline_logs.db`,
`pipeline_log_entries`) already holds the per-date decisions as text:

- yield step: `2026-12-10 Deluxe Room: Remaining 12 (Low) → BAR4 to BAR3`
- BAR push step: `[Deluxe] BAR3 (4 ranges: …)` → `Applied BAR3 to Deluxe successfully`

Build:
- A `bar_history` table: `run_id, run_started_at, stay_date, room_type,
  remaining, scarcity_band, base_bar, final_bar, pushed (bool)`.
- A parser that backfills from all past runs, then runs incrementally (skipping
  runs it has already parsed), triggered on demand and nightly.
- It handles both the "Moderate/High → BARx" and the "→ BARx to BARy" line
  shapes. Unparseable lines are counted and reported, never guessed.

Limits: Deluxe and Premiere only, and history only goes back to the first Fast
Pipeline run (a few months).

## Phase 1: demand forecast (the core)

### Training data

Build one row per **(stay date, lead time)** snapshot from `booking_events`,
reusing `state_as_of()` / `on_the_books()` so the numbers match the RMS pace page.

- Lead-time buckets: 0, 3, 7, 14, 21, 30, 45, 60, 90, 120, 180 days.
- Stay dates: from 2025-03-01 (PMS history starts in March; Jan–Feb 2025 are
  unavailable) up to yesterday, so the final outcome is known.
- Keep the quality flag: snapshots before the cache existed are "estimated".
  Train on both, but report accuracy separately for each.

### Dependent variable (what we predict)

- **Remaining pickup** = final rooms − rooms on the books at that lead time.
  The forecast is then OTB + predicted pickup. This is more stable than
  predicting final occupancy directly.
- Levels: hotel total (493 rooms) first, then Deluxe and Premiere. Suites
  are grouped, because each suite type has too few rooms to model alone.

### Independent variables (inputs)

| Input | Source |
| --- | --- |
| Days before arrival (bucket) | derived |
| Rooms / occupancy on the books | `booking_events` |
| Pickup over the last 7 days | `booking_events` versions |
| Same time last year (STLY) OTB, where available | `booking_events` |
| Day of week, month | derived |
| Season tier (Normal/Shoulder/High/Peak) | `season_calendar` |
| Holiday/event flag (named period covers the date) | `season_calendar` |
| Group share of OTB (`group_description` non-empty) | `booking_events` |
| Remaining inventory, Deluxe/Premiere | `combined_inventory` (when available) |

Price inputs (BAR level, ADR, comp gap) are **left out of Phase 1** on purpose:
the hotel raises rates on busy dates, so a naive regression would learn that
"higher price → more demand".

### Model

- Ordinary least squares with light ridge regularisation, **one model per lead
  bucket**. These stay small and readable, and each coefficient can be shown
  on the page ("Peak season adds +38 rooms of pickup at 60 days out").
- Dependency: add `scikit-learn` (or use `numpy` least squares to avoid a new
  dependency; decide during build).
- Retrain weekly, and save the coefficients plus training metadata in
  `forecast_beta.db` so every forecast can be traced to a model version.

### Backtest (must pass before anything is shown as a recommendation)

- Walk-forward: train on data up to month M, predict M+1, then roll forward.
- Error metric: mean absolute error in room-nights, by lead bucket and season.
- It must beat three baselines:
  1. the PMS's own forecast (`rms_forecast`);
  2. STLY pace (this year's OTB × last year's final ÷ last year's OTB);
  3. a naive model (OTB + average historical pickup for that lead bucket and weekday).

## Phase 1b: shadow BAR recommendation

- Pass the **forecasted final occupancy** into a copy of the current matrix
  logic (season × demand band → base BAR, then the scarcity bump and BAR
  shift), instead of the live OTB occupancy.
- The yield matrix is defined inside `apply_yield_rules()`, so the beta keeps a
  read-only copy. A test fails if the copy and the live matrix ever drift apart.
- Output per date and room type: live BAR, shadow BAR, the difference, and the
  reason (e.g. "OTB 52% → forecast 88%: Medium → High").
- Advisory only. No push buttons on the beta page.

## Phase 2: comp-set rates (Lighthouse via email)

The Lighthouse API costs an extra ~USD 300/month, so it's not worth it.
Scraping the dashboard risks breaking their terms of service.

- Set up a daily scheduled Excel report in Lighthouse, delivered to the Anvaya
  inbox and filtered into its own folder.
- **Lock the report settings** so the data stays comparable: same 5-hotel comp
  set, same meal basis as our BAR, LOS 1, same channel (e.g. Booking.com),
  lowest available room.
- An ingest job reads that folder over IMAP (credentials in `backend/.env`),
  parses the Excel with `openpyxl`, and upserts into `comp_rates(shop_date,
  stay_date, hotel, rate, currency, meal_basis, los, channel)`.
- Map the columns from one sample report. The layout is checked on every
  import, and the job stops with an error if it changes.
- Derived input: **our rate ÷ comp-set average** (currently around +24% to +40%).
  Compare Deluxe against the comp-set lowest rate. Other categories follow Deluxe
  through the existing differentials.
- Cadence: daily is enough. An optional second afternoon report for the next 14
  days can come later.

## Phase 3: price sensitivity and true price recommendation

Start only once `bar_history` and `comp_rates` cover at least one full season.

- Add price inputs: BAR level, ADR and the comp-set rate gap.
- Control for the "busy dates get higher prices" bias: only compare dates with
  a similar forecast, i.e. use the residual after the Phase 1 demand forecast.
- Outputs:
  - estimated room-nights gained or lost per ±1 BAR level or ±10% rate;
  - the recommended BAR per date and category that maximises expected room revenue;
  - limits: never below the season floor, and never BAR2 outside
    Peak/High/Shoulder (same rule as today).

## Beta page: `/beta/forecast`

Gated by the `view_forecast_beta` permission and the kill switch.

1. **Forecast**: per date, OTB, model forecast, PMS forecast and STLY, with the
   expected range.
2. **Shadow BAR**: live BAR vs shadow BAR, the difference highlighted, and the reason.
3. **Alerts**: dates where pickup is running well above or below the forecast.
4. **Model health**: backtest error by lead bucket, last retrain, data quality
   (share of estimated rows), and parser errors.
5. Later: comp-set gap chart and the price-sensitivity curve.

Same minimalist style as the existing RMS pages. A read-only MCP tool
(`get_forecast_beta`) can be added once the endpoint is stable.

## Go / no-go to replace the live input

Swap the live matrix input from OTB to forecast only if all of these hold:

- the backtest beats all three baselines at the 14–90 day leads;
- a **live shadow period of 6–8 weeks** shows the shadow BAR would have earned
  more (or equal revenue at higher ADR) on the dates where it disagreed;
- Andi signs off. The swap is a separate, reviewed change, not part of this beta.

## Build order

1. Phase 0: BAR history parser + table + tests.
2. Phase 1: dataset builder → models → backtest report (backend only, no UI).
3. Review the backtest together; decide go/no-go for the page.
4. Phase 1b: shadow BAR + beta page.
5. Phase 2: Lighthouse email ingest (needs a sample report).
6. Phase 3: price sensitivity, after a full season of data.

## Open questions

- Meal basis our BAR is loaded with (to match the Lighthouse settings).
- Should the hotel-total model count only Definite/In House (like pace), or
  also include Tentative group blocks as a separate input?
- Who besides Andi gets the `view_forecast_beta` permission?
- Retrain day/time (e.g. Sunday 05:00, after the nightly sync).
