<template>
  <div class="mx-auto w-full max-w-7xl space-y-4 p-4 sm:p-6 lg:p-8">
    <PageHeader
      title="Forecast & Price Recommendation (Beta)"
      subtitle="Shadow-mode demand forecast and BAR recommendation. Advisory only - nothing here pushes to the PMS or D-EDGE, and the live yield engine never reads from it."
    >
      <template #actions>
        <button type="button" class="btn-flat" @click="howItWorksOpen = true">
          <QuestionMarkCircleIcon class="h-4 w-4" /> How it works
        </button>
      </template>
    </PageHeader>

    <div class="neu-card space-y-3 p-4 text-xs">
      <div class="flex flex-wrap items-end gap-3">
        <div>
          <label class="mb-1 block font-semibold text-slate-600">Room type</label>
          <select v-model="roomType" class="neu-input">
            <option value="">All</option>
            <option value="Deluxe Room">Deluxe</option>
            <option value="Premiere Room">Premiere</option>
          </select>
        </div>
        <div>
          <label class="mb-1 block font-semibold text-slate-600">From</label>
          <input type="date" v-model="startDate" class="neu-input" />
        </div>
        <div>
          <label class="mb-1 block font-semibold text-slate-600">To</label>
          <input type="date" v-model="endDate" class="neu-input" />
        </div>
        <button type="button" class="btn-primary py-1.5 text-xs" :disabled="busy" @click="loadAll">
          Refresh
        </button>
        <div class="ml-auto flex flex-wrap gap-2">
          <button type="button" class="rounded-lg px-3 py-1.5 font-semibold text-slate-600 hover:bg-slate-100"
                  :disabled="busy" @click="runParse">
            Parse BAR history
          </button>
          <button type="button" class="rounded-lg px-3 py-1.5 font-semibold text-slate-600 hover:bg-slate-100"
                  :disabled="busy" @click="runTrain">
            Train models
          </button>
          <button type="button" class="rounded-lg px-3 py-1.5 font-semibold text-slate-600 hover:bg-slate-100"
                  :disabled="busy" @click="runBacktest">
            Run backtest
          </button>
        </div>
      </div>
      <p v-if="actionMessage" class="font-semibold text-emerald-700">{{ actionMessage }}</p>
      <p v-if="loadError" class="font-semibold text-rose-700">{{ loadError }}</p>
    </div>

    <!-- Model health -->
    <div class="neu-card overflow-hidden">
      <div class="border-b border-slate-200 p-4">
        <h2 class="text-sm font-semibold text-app-tertiary">Model health</h2>
      </div>
      <div class="overflow-x-auto">
        <table class="min-w-full divide-y divide-slate-200 text-xs">
          <thead class="bg-app-primary">
            <tr>
              <th class="px-4 py-2.5 text-left text-[11px] font-bold uppercase tracking-wider text-slate-500">Room</th>
              <th class="px-4 py-2.5 text-left text-[11px] font-bold uppercase tracking-wider text-slate-500">Lead</th>
              <th class="px-4 py-2.5 text-left text-[11px] font-bold uppercase tracking-wider text-slate-500">Trained</th>
              <th class="px-4 py-2.5 text-left text-[11px] font-bold uppercase tracking-wider text-slate-500">Rows</th>
              <th class="px-4 py-2.5 text-left text-[11px] font-bold uppercase tracking-wider text-slate-500">MAE model</th>
              <th class="px-4 py-2.5 text-left text-[11px] font-bold uppercase tracking-wider text-slate-500">MAE STLY</th>
              <th class="px-4 py-2.5 text-left text-[11px] font-bold uppercase tracking-wider text-slate-500">MAE naive</th>
              <th class="px-4 py-2.5 text-left text-[11px] font-bold uppercase tracking-wider text-slate-500">Beats baselines</th>
            </tr>
          </thead>
          <tbody class="divide-y divide-slate-100">
            <tr v-for="m in modelRows" :key="`${m.roomType}-${m.leadBucket}`">
              <td class="px-4 py-2 font-semibold">{{ m.roomType }}</td>
              <td class="px-4 py-2">{{ m.leadBucket }}d</td>
              <td class="whitespace-nowrap px-4 py-2 text-slate-500">{{ formatDateTime(m.trainedAt) }}</td>
              <td class="px-4 py-2">{{ m.trainingRows }} <span class="text-slate-400">({{ m.trainingEstimatedRows }} est.)</span></td>
              <td class="px-4 py-2">{{ formatNumber(m.backtest?.mae_model) }}</td>
              <td class="px-4 py-2">{{ formatNumber(m.backtest?.mae_stly) }}</td>
              <td class="px-4 py-2">{{ formatNumber(m.backtest?.mae_naive) }}</td>
              <td class="px-4 py-2">
                <span v-if="!m.backtest" class="text-slate-400">No backtest yet</span>
                <span v-else :class="m.backtest.beats_stly && m.backtest.beats_naive ? 'text-emerald-700' : 'text-rose-700'" class="font-semibold">
                  {{ m.backtest.beats_stly && m.backtest.beats_naive ? 'Yes' : 'Not yet' }}
                </span>
              </td>
            </tr>
            <tr v-if="!modelRows.length">
              <td colspan="8" class="px-4 py-3 text-slate-500">No models trained yet. Press "Train models" above.</td>
            </tr>
          </tbody>
        </table>
      </div>
      <p class="border-t border-slate-200 p-4 text-slate-500">
        BAR history parser: {{ health.parser.runsParsed }} run(s) parsed, {{ health.parser.totalUnparsedLines }} unparsed line(s).
      </p>
    </div>

    <!-- Alerts -->
    <div class="neu-card overflow-hidden" v-if="alerts.length">
      <div class="border-b border-slate-200 p-4">
        <h2 class="text-sm font-semibold text-app-tertiary">
          Alerts <span class="ml-1 font-normal text-slate-500">{{ alerts.length }}</span>
        </h2>
      </div>
      <ul class="divide-y divide-slate-100 text-xs">
        <li v-for="a in alerts" :key="`${a.roomType}-${a.stayDate}`" class="flex items-start gap-3 px-4 py-2.5">
          <span :class="['mt-0.5 rounded-full px-2 py-0.5 font-semibold', a.signal === 'running_hot' ? 'bg-rose-100 text-rose-700' : 'bg-sky-100 text-sky-700']">
            {{ a.signal === 'running_hot' ? 'Running hot' : 'Running cold' }}
          </span>
          <div>
            <p class="font-semibold">{{ a.stayDate }} - {{ a.roomType }}</p>
            <p class="text-slate-500">{{ a.message }}</p>
          </div>
        </li>
      </ul>
    </div>

    <!-- Shadow BAR -->
    <div class="neu-card overflow-hidden">
      <div class="border-b border-slate-200 p-4">
        <h2 class="text-sm font-semibold text-app-tertiary">
          Shadow BAR <span class="ml-1 font-normal text-slate-500">{{ shadowBar.length }}</span>
        </h2>
      </div>
      <div class="overflow-x-auto">
        <table class="min-w-full divide-y divide-slate-200 text-xs">
          <thead class="bg-app-primary">
            <tr>
              <th class="px-4 py-2.5 text-left text-[11px] font-bold uppercase tracking-wider text-slate-500">Date</th>
              <th class="px-4 py-2.5 text-left text-[11px] font-bold uppercase tracking-wider text-slate-500">Room</th>
              <th class="px-4 py-2.5 text-left text-[11px] font-bold uppercase tracking-wider text-slate-500">Season</th>
              <th class="px-4 py-2.5 text-left text-[11px] font-bold uppercase tracking-wider text-slate-500">Live BAR</th>
              <th class="px-4 py-2.5 text-left text-[11px] font-bold uppercase tracking-wider text-slate-500">Shadow BAR</th>
              <th class="px-4 py-2.5 text-left text-[11px] font-bold uppercase tracking-wider text-slate-500">Reason</th>
            </tr>
          </thead>
          <tbody class="divide-y divide-slate-100">
            <tr v-for="row in shadowBar" :key="`${row.roomType}-${row.stayDate}`">
              <td class="whitespace-nowrap px-4 py-2">{{ row.stayDate }}</td>
              <td class="px-4 py-2 font-semibold">{{ row.roomType }}</td>
              <td class="px-4 py-2">{{ row.season }}</td>
              <td class="px-4 py-2">{{ row.liveBar }}</td>
              <td class="px-4 py-2">
                <span :class="['rounded-full px-2 py-0.5 font-semibold', row.diffRanks !== 0 ? 'bg-amber-100 text-amber-700' : 'bg-slate-100 text-slate-600']">
                  {{ row.shadowBar }}
                </span>
              </td>
              <td class="px-4 py-2 text-slate-500">{{ row.reason }}</td>
            </tr>
            <tr v-if="!shadowBar.length">
              <td colspan="6" class="px-4 py-3 text-slate-500">
                No comparisons yet - needs both a trained model and a live pipeline run for these dates.
              </td>
            </tr>
          </tbody>
        </table>
      </div>
    </div>

    <!-- Forecast -->
    <div class="neu-card overflow-hidden">
      <div class="border-b border-slate-200 p-4">
        <h2 class="text-sm font-semibold text-app-tertiary">
          Forecast <span class="ml-1 font-normal text-slate-500">{{ forecast.length }}</span>
        </h2>
      </div>
      <div class="overflow-x-auto">
        <table class="min-w-full divide-y divide-slate-200 text-xs">
          <thead class="bg-app-primary">
            <tr>
              <th class="px-4 py-2.5 text-left text-[11px] font-bold uppercase tracking-wider text-slate-500">Date</th>
              <th class="px-4 py-2.5 text-left text-[11px] font-bold uppercase tracking-wider text-slate-500">Room</th>
              <th class="px-4 py-2.5 text-left text-[11px] font-bold uppercase tracking-wider text-slate-500">Lead</th>
              <th class="px-4 py-2.5 text-left text-[11px] font-bold uppercase tracking-wider text-slate-500">OTB</th>
              <th class="px-4 py-2.5 text-left text-[11px] font-bold uppercase tracking-wider text-slate-500">STLY OTB</th>
              <th class="px-4 py-2.5 text-left text-[11px] font-bold uppercase tracking-wider text-slate-500">Forecast final</th>
              <th class="px-4 py-2.5 text-left text-[11px] font-bold uppercase tracking-wider text-slate-500">Forecast occ.</th>
            </tr>
          </thead>
          <tbody class="divide-y divide-slate-100">
            <tr v-for="row in forecast" :key="`${row.roomType}-${row.stayDate}`">
              <td class="whitespace-nowrap px-4 py-2">{{ row.stayDate }}</td>
              <td class="px-4 py-2 font-semibold">{{ row.roomType }}</td>
              <td class="px-4 py-2">{{ row.leadDays }}d</td>
              <td class="px-4 py-2">{{ row.otb }}</td>
              <td class="px-4 py-2">{{ row.stlyOtb ?? '—' }}</td>
              <td class="px-4 py-2">
                <span v-if="row.modelAvailable">{{ formatNumber(row.predictedFinalRooms) }}</span>
                <span v-else class="text-slate-400">No model</span>
              </td>
              <td class="px-4 py-2">{{ row.predictedOccupancyPct != null ? formatNumber(row.predictedOccupancyPct) + '%' : '—' }}</td>
            </tr>
            <tr v-if="!forecast.length">
              <td colspan="7" class="px-4 py-3 text-slate-500">No forecast rows for this range.</td>
            </tr>
          </tbody>
        </table>
      </div>
    </div>

    <!-- Rate card -->
    <div class="neu-card space-y-3 p-4 text-xs">
      <h2 class="text-sm font-semibold text-app-tertiary">
        Rate card
        <span class="ml-1 font-normal text-slate-500">manual BAR level → price, for the comp-set gap and price-sensitivity sections below</span>
      </h2>
      <form class="flex flex-wrap items-end gap-2" @submit.prevent="saveRateCardEntry">
        <select v-model="rateCardForm.roomType" class="neu-input" required>
          <option value="" disabled>Room type</option>
          <option value="Deluxe Room">Deluxe</option>
          <option value="Premiere Room">Premiere</option>
        </select>
        <select v-model="rateCardForm.barLevel" class="neu-input" required>
          <option value="" disabled>BAR level</option>
          <option v-for="level in BAR_LEVELS" :key="level" :value="level">{{ level }}</option>
        </select>
        <input v-model.number="rateCardForm.rate" type="number" min="0" step="1000" placeholder="Rate (IDR)" class="neu-input" required />
        <button type="submit" class="btn-primary py-1.5 text-xs" :disabled="busy">Save</button>
      </form>
      <table class="min-w-full divide-y divide-slate-200">
        <thead>
          <tr>
            <th class="py-1.5 text-left text-[11px] font-bold uppercase tracking-wider text-slate-500">Room</th>
            <th class="py-1.5 text-left text-[11px] font-bold uppercase tracking-wider text-slate-500">BAR level</th>
            <th class="py-1.5 text-left text-[11px] font-bold uppercase tracking-wider text-slate-500">Rate</th>
          </tr>
        </thead>
        <tbody class="divide-y divide-slate-100">
          <tr v-for="entry in rateCard" :key="`${entry.room_type}-${entry.bar_level}`">
            <td class="py-1.5 font-semibold">{{ entry.room_type }}</td>
            <td class="py-1.5">{{ entry.bar_level }}</td>
            <td class="py-1.5">{{ entry.rate.toLocaleString() }} {{ entry.currency }}</td>
          </tr>
          <tr v-if="!rateCard.length"><td colspan="3" class="py-2 text-slate-500">No rate card entries yet.</td></tr>
        </tbody>
      </table>
    </div>

    <!-- Comp-set rates (Phase 2) -->
    <div class="neu-card overflow-hidden">
      <div class="flex items-center justify-between border-b border-slate-200 p-4">
        <h2 class="text-sm font-semibold text-app-tertiary">
          Comp-set rates <span class="ml-1 font-normal text-slate-500">{{ compRates.length }}</span>
        </h2>
        <button type="button" class="rounded-lg px-3 py-1.5 text-xs font-semibold text-slate-600 hover:bg-slate-100"
                :disabled="busy" @click="runCompRatesIngest">
          Ingest now
        </button>
      </div>
      <p class="px-4 pt-3 text-xs text-slate-500">
        Rates come from a daily Lighthouse rate-shopping report, read over IMAP from a mailbox folder; press
        "Ingest now" to check for a new one now rather than waiting for the next scheduled check. This report shops
        the lowest rate at any meal basis, not one locked to match our BAR, so treat the gap vs. our rate card as
        directional rather than exact.
      </p>
      <div class="overflow-x-auto">
        <table class="min-w-full divide-y divide-slate-200 text-xs">
          <thead class="bg-app-primary">
            <tr>
              <th class="px-4 py-2.5 text-left text-[11px] font-bold uppercase tracking-wider text-slate-500">Stay date</th>
              <th class="px-4 py-2.5 text-left text-[11px] font-bold uppercase tracking-wider text-slate-500">Shop date</th>
              <th class="px-4 py-2.5 text-left text-[11px] font-bold uppercase tracking-wider text-slate-500">Hotel</th>
              <th class="px-4 py-2.5 text-left text-[11px] font-bold uppercase tracking-wider text-slate-500">Rate</th>
              <th class="px-4 py-2.5 text-left text-[11px] font-bold uppercase tracking-wider text-slate-500">Meal / LOS / Channel</th>
            </tr>
          </thead>
          <tbody class="divide-y divide-slate-100">
            <tr v-for="row in compRates" :key="`${row.shop_date}-${row.stay_date}-${row.hotel}-${row.channel}`">
              <td class="whitespace-nowrap px-4 py-2">{{ row.stay_date }}</td>
              <td class="whitespace-nowrap px-4 py-2 text-slate-500">{{ row.shop_date }}</td>
              <td class="px-4 py-2 font-semibold">{{ row.hotel }}</td>
              <td class="px-4 py-2">{{ row.rate.toLocaleString() }} {{ row.currency }}</td>
              <td class="px-4 py-2 text-slate-500">{{ row.meal_basis }} / LOS {{ row.los }} / {{ row.channel }}</td>
            </tr>
            <tr v-if="!compRates.length">
              <td colspan="5" class="px-4 py-3 text-slate-500">No comp-set rates ingested yet for this range.</td>
            </tr>
          </tbody>
        </table>
      </div>
    </div>

    <!-- Price sensitivity (Phase 3) -->
    <div class="neu-card space-y-3 overflow-hidden p-4 text-xs">
      <div class="flex items-center justify-between">
        <h2 class="text-sm font-semibold text-app-tertiary">Price sensitivity</h2>
        <button type="button" class="rounded-lg px-3 py-1.5 font-semibold text-slate-600 hover:bg-slate-100"
                :disabled="busy" @click="runPriceSensitivity">
          Run sensitivity
        </button>
      </div>
      <table class="min-w-full divide-y divide-slate-200">
        <thead>
          <tr>
            <th class="py-1.5 text-left text-[11px] font-bold uppercase tracking-wider text-slate-500">Room</th>
            <th class="py-1.5 text-left text-[11px] font-bold uppercase tracking-wider text-slate-500">Days covered</th>
            <th class="py-1.5 text-left text-[11px] font-bold uppercase tracking-wider text-slate-500">Rooms / BAR rank</th>
            <th class="py-1.5 text-left text-[11px] font-bold uppercase tracking-wider text-slate-500">Rooms / 10% comp gap</th>
            <th class="py-1.5 text-left text-[11px] font-bold uppercase tracking-wider text-slate-500">Status</th>
          </tr>
        </thead>
        <tbody class="divide-y divide-slate-100">
          <tr v-for="s in sensitivitySummary" :key="s.roomType">
            <td class="py-1.5 font-semibold">{{ s.roomType }}</td>
            <td class="py-1.5">{{ s.daysCovered }} / {{ s.minDaysRequired }}</td>
            <td class="py-1.5">{{ formatNumber(s.roomsPerBarRank) }}</td>
            <td class="py-1.5">{{ formatNumber(s.roomsPer10PctGap) }}</td>
            <td class="py-1.5">
              <span v-if="s.sufficientData" class="font-semibold text-emerald-700">Ready</span>
              <span v-else class="text-slate-400">Needs more history</span>
            </td>
          </tr>
        </tbody>
      </table>

      <div class="flex flex-wrap items-end gap-2 border-t border-slate-200 pt-3">
        <select v-model="recommendForm.roomType" class="neu-input">
          <option value="Deluxe Room">Deluxe</option>
          <option value="Premiere Room">Premiere</option>
        </select>
        <input v-model="recommendForm.stayDate" type="date" class="neu-input" />
        <button type="button" class="btn-primary py-1.5 text-xs" :disabled="busy" @click="runRecommendedBar">
          Recommend BAR
        </button>
        <span v-if="recommendation">
          <template v-if="recommendation.available">
            <span class="rounded-full bg-emerald-100 px-2 py-0.5 font-semibold text-emerald-700">{{ recommendation.recommendedBar }}</span>
            expects {{ formatNumber(recommendation.expectedRooms) }} rooms,
            {{ recommendation.expectedRevenue != null ? Math.round(recommendation.expectedRevenue).toLocaleString() : '—' }} IDR revenue
          </template>
          <template v-else>
            <span class="font-semibold text-rose-700">Not available:</span> {{ recommendation.reason }}
          </template>
        </span>
      </div>
    </div>
  </div>

  <!-- How it works -->
  <Teleport to="body">
    <transition enter-active-class="transition duration-150 ease-out" enter-from-class="opacity-0"
               leave-active-class="transition duration-100 ease-in" leave-to-class="opacity-0">
      <div v-if="howItWorksOpen" class="fixed inset-0 z-50 bg-slate-900/30" @mousedown.self="howItWorksOpen = false" />
    </transition>
    <transition enter-active-class="transition duration-200 ease-out" enter-from-class="translate-x-full"
               leave-active-class="transition duration-150 ease-in" leave-to-class="translate-x-full">
      <aside v-if="howItWorksOpen" class="fixed inset-y-0 right-0 z-50 flex w-full max-w-md flex-col border-l border-slate-200 bg-white shadow-xl"
             role="dialog" aria-modal="true" aria-labelledby="how-it-works-title" @keydown.esc="howItWorksOpen = false">
        <div class="flex items-center justify-between border-b border-slate-200 px-5 py-4">
          <h2 id="how-it-works-title" class="text-sm font-semibold text-slate-900">How this page works</h2>
          <button type="button" class="rounded-lg p-1.5 text-slate-400 hover:bg-slate-100 hover:text-slate-700"
                  aria-label="Close" @click="howItWorksOpen = false">
            <XMarkIcon class="h-5 w-5" />
          </button>
        </div>
        <div class="flex-1 space-y-5 overflow-y-auto px-5 py-4 text-xs">
          <p class="text-slate-600">
            A shadow-mode demand forecast and BAR recommendation. Advisory only - nothing here ever pushes to the PMS
            or D-EDGE, and the live yield engine never reads from it. See
            <router-link to="/documentation#forecast-beta" class="font-semibold text-slate-900 underline" @click="howItWorksOpen = false">
              Documentation
            </router-link> for the full write-up.
          </p>

          <section>
            <h3 class="mb-1 font-semibold text-slate-900">Forecast</h3>
            <p class="text-slate-600">
              For each future date, OTB is what's on the books today; Forecast final is a small regression model's
              prediction of the eventual outcome, built from OTB, trailing pickup, same-time-last-year pace, season
              and day of week. "No model" means that lead bucket hasn't been trained yet - press Train models below.
            </p>
          </section>

          <section>
            <h3 class="mb-1 font-semibold text-slate-900">Shadow BAR</h3>
            <p class="text-slate-600">
              Live BAR is whatever the last pipeline run actually decided. Shadow BAR is what the same matrix would
              choose if it priced on the <em>forecast</em> instead of today's OTB - a read-only, parity-tested copy
              of the live yield engine's logic, never the engine itself. A highlighted Shadow BAR means the two
              disagree; the Reason column explains why (which demand band each occupancy falls into).
            </p>
          </section>

          <section>
            <h3 class="mb-1 font-semibold text-slate-900">Alerts</h3>
            <p class="text-slate-600">
              A quick-look heuristic, not a statistically tuned anomaly detector: <strong>Running hot</strong> means
              the last 7 days already picked up more than half of the pickup the model still expects before the stay
              date; <strong>Running cold</strong> means no pickup at all in the last 7 days with the model still
              expecting a meaningful amount and less than 30 days left.
            </p>
          </section>

          <section>
            <h3 class="mb-1 font-semibold text-slate-900">Model health</h3>
            <p class="text-slate-600">
              <strong>MAE</strong> (Mean Absolute Error) is the average miss, in room-nights, from a walk-forward
              backtest: train on earlier months, predict a later one never trained on, repeat. <strong>MAE
              model</strong> is this forecast's error; <strong>MAE STLY</strong>/<strong>MAE naive</strong> are two
              baselines (same-time-last-year pace, and OTB + average historical pickup). "Beats baselines" only
              turns green once the model's MAE is lower than both - that's the bar before a forecast counts as a
              real recommendation rather than a curiosity.
            </p>
          </section>

          <section>
            <h3 class="mb-1 font-semibold text-slate-900">Rate card</h3>
            <p class="text-slate-600">
              Nothing else in this console stores an actual price per BAR level - D-EDGE holds that externally. This
              is a manually-entered BAR level → IDR rate mapping, used only to compute the comp-set gap and the
              price-sensitivity revenue estimate below. Edit it here when a rate changes.
            </p>
          </section>

          <section>
            <h3 class="mb-1 font-semibold text-slate-900">Comp-set rates</h3>
            <p class="text-slate-600">
              A daily rate-shopping report, read over IMAP from a mailbox folder ("Ingest now" checks for a new one
              now rather than waiting for the next scheduled check). One caveat worth knowing: this report shops the
              lowest rate at <em>any</em> meal basis, not one locked to match our BAR, so treat the gap as
              directional rather than exact.
            </p>
          </section>

          <section>
            <h3 class="mb-1 font-semibold text-slate-900">Price sensitivity</h3>
            <p class="text-slate-600">
              Once enough BAR history and comp-set rates exist ("Days covered" reaching the minimum), a second
              regression estimates rooms gained or lost per BAR rank and per 10% comp-set gap, controlling for normal
              demand swings so it isn't just learning "busy dates get priced higher". "Recommend BAR" then picks the
              rate-card level expected to maximize revenue for one date, never going below that date's season BAR2
              floor.
            </p>
          </section>

          <section>
            <h3 class="mb-1 font-semibold text-slate-900">The three buttons</h3>
            <p class="text-slate-600">
              <strong>Parse BAR history</strong> reads the Fast Pipeline's own run logs for BAR decisions (cheap, do
              this first). <strong>Train models</strong> and <strong>Run backtest</strong> can take a while against a
              real booking history, so they run in the background - the button stays busy until the job finishes,
              then the page refreshes itself.
            </p>
          </section>
        </div>
      </aside>
    </transition>
  </Teleport>
</template>

<script setup lang="ts">
import { ref, reactive, computed, onMounted } from 'vue'
import { QuestionMarkCircleIcon, XMarkIcon } from '@heroicons/vue/24/outline'
import axios from '../plugins/axios'
import PageHeader from '../components/PageHeader.vue'

function localIsoDate(d: Date) {
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`
}

const howItWorksOpen = ref(false)

const roomType = ref('')
const startDate = ref(localIsoDate(new Date()))
// Matches the backend's DEFAULT_FORECAST_DAYS - a wider range can be picked
// manually, but costs more against real booking history (see forecast_beta_routes.py).
const endDate = ref(localIsoDate(new Date(Date.now() + 30 * 86400000)))

const busy = ref(false)
const loadError = ref('')
const actionMessage = ref('')

interface ForecastRow {
  stayDate: string; roomType: string; leadDays: number; otb: number; pickup7d: number
  stlyOtb: number | null; predictedFinalRooms: number | null; predictedOccupancyPct: number | null
  modelAvailable: boolean
}
interface ShadowBarRow {
  stayDate: string; roomType: string; season: string; liveBar: string; shadowBar: string
  diffRanks: number; reason: string; scarcityBand: string; liveBarRecorded: string
}
interface AlertRow extends ForecastRow { signal: 'running_hot' | 'running_cold'; message: string }
interface ModelRow {
  roomType: string; leadBucket: number; trainedAt: string; trainingRows: number; trainingEstimatedRows: number
}
interface BacktestRow {
  room_type: string; lead_bucket: number; mae_model: number; mae_stly: number; mae_naive: number
  beats_stly: number; beats_naive: number
}

interface RateCardEntry { room_type: string; bar_level: string; rate: number; currency: string; updated_at: string }
interface CompRateRow {
  shop_date: string; stay_date: string; hotel: string; rate: number; currency: string
  meal_basis: string; los: number; channel: string
}
interface SensitivitySummaryRow {
  roomType: string; daysCovered: number; minDaysRequired: number; sufficientData: boolean
  roomsPerBarRank: number | null; roomsPer10PctGap: number | null
}
interface Recommendation {
  available: boolean; reason?: string; recommendedBar?: string; expectedRooms?: number; expectedRevenue?: number
}

const BAR_LEVELS = ['BAR2', 'BAR3', 'BAR4', 'BAR5', 'BAR6', 'BAR7']
const MIN_SEASON_DAYS = 270 // mirrors price_sensitivity.MIN_SEASON_DAYS, for the summary table only

const forecast = ref<ForecastRow[]>([])
const shadowBar = ref<ShadowBarRow[]>([])
const alerts = ref<AlertRow[]>([])
const health = reactive<{ models: ModelRow[]; backtests: BacktestRow[]; parser: { runsParsed: number; totalUnparsedLines: number; recentErrors: any[] } }>({
  models: [], backtests: [], parser: { runsParsed: 0, totalUnparsedLines: 0, recentErrors: [] },
})

const rateCard = ref<RateCardEntry[]>([])
const rateCardForm = reactive({ roomType: '', barLevel: '', rate: null as number | null })
const compRates = ref<CompRateRow[]>([])
const sensitivitySummary = ref<SensitivitySummaryRow[]>([])
const recommendForm = reactive({ roomType: 'Deluxe Room', stayDate: localIsoDate(new Date()) })
const recommendation = ref<Recommendation | null>(null)

// Models joined with their latest backtest, for one combined health table.
const modelRows = computed(() =>
  health.models.map((m) => ({
    ...m,
    backtest: health.backtests.find((b) => b.room_type === m.roomType && b.lead_bucket === m.leadBucket) || null,
  })),
)

function formatNumber(value: number | null | undefined) {
  return value == null ? '—' : Number(value).toFixed(1)
}
function formatDateTime(value: string) {
  return value ? new Date(value).toLocaleString() : '—'
}

const message = (err: any, fallback: string) => err?.response?.data?.message || fallback

function mergeSensitivity(results: any[], sufficiency: any[]): SensitivitySummaryRow[] {
  const byRoom = new Map(results.map((r: any) => [r.room_type, r]))
  return sufficiency.map((s: any) => {
    const latest = byRoom.get(s.roomType ?? s.room_type)
    return {
      roomType: s.roomType ?? s.room_type, daysCovered: s.daysCovered, minDaysRequired: MIN_SEASON_DAYS,
      sufficientData: !!latest?.sufficient_data,
      roomsPerBarRank: latest?.rooms_per_bar_rank ?? null, roomsPer10PctGap: latest?.rooms_per_10pct_gap ?? null,
    }
  })
}

async function loadAll() {
  busy.value = true
  loadError.value = ''
  const params = { start: startDate.value, end: endDate.value, roomType: roomType.value || undefined }
  try {
    const [f, s, a, h, rc, cr, ps] = await Promise.all([
      axios.get('/api/forecast-beta/forecast', { params }),
      axios.get('/api/forecast-beta/shadow-bar', { params }),
      axios.get('/api/forecast-beta/alerts', { params }),
      axios.get('/api/forecast-beta/model-health', { params: { roomType: roomType.value || undefined } }),
      axios.get('/api/forecast-beta/rate-card'),
      axios.get('/api/forecast-beta/comp-rates', { params: { start: startDate.value, end: endDate.value } }),
      axios.get('/api/forecast-beta/price-sensitivity', { params: { roomType: roomType.value || undefined } }),
    ])
    forecast.value = f.data.forecast
    shadowBar.value = s.data.comparisons
    alerts.value = a.data.alerts
    health.models = h.data.models
    health.backtests = h.data.backtests
    health.parser = h.data.parser
    rateCard.value = rc.data.rateCard
    compRates.value = cr.data.rates
    sensitivitySummary.value = mergeSensitivity(ps.data.results, ps.data.dataSufficiency)
  } catch (err: any) {
    loadError.value = message(err, 'Could not load the forecast beta data.')
  } finally {
    busy.value = false
  }
}

async function saveRateCardEntry() {
  if (!rateCardForm.roomType || !rateCardForm.barLevel || rateCardForm.rate == null) return
  busy.value = true
  loadError.value = ''
  try {
    const res = await axios.put('/api/forecast-beta/rate-card', {
      roomType: rateCardForm.roomType, barLevel: rateCardForm.barLevel, rate: rateCardForm.rate,
    })
    rateCard.value = res.data.rateCard
    rateCardForm.rate = null
  } catch (err: any) {
    loadError.value = message(err, 'Could not save the rate card entry.')
  } finally {
    busy.value = false
  }
}

async function runCompRatesIngest() {
  busy.value = true
  actionMessage.value = ''
  loadError.value = ''
  try {
    const res = await axios.post('/api/forecast-beta/comp-rates/ingest')
    actionMessage.value = `Ingested ${res.data.rows} row(s) from ${res.data.messages} message(s).`
    await loadAll()
  } catch (err: any) {
    loadError.value = message(err, 'Could not ingest comp-set rates (is IMAP configured?).')
  } finally {
    busy.value = false
  }
}

async function runPriceSensitivity() {
  busy.value = true
  actionMessage.value = ''
  loadError.value = ''
  try {
    const res = await axios.post('/api/forecast-beta/price-sensitivity/run', { roomType: roomType.value || undefined })
    const ready = res.data.results.filter((r: any) => r.sufficientData).length
    actionMessage.value = `Sensitivity ready for ${ready} of ${res.data.results.length} room type(s).`
    await loadAll()
  } catch (err: any) {
    loadError.value = message(err, 'Could not run the price-sensitivity regression.')
  } finally {
    busy.value = false
  }
}

async function runRecommendedBar() {
  busy.value = true
  loadError.value = ''
  try {
    const res = await axios.get('/api/forecast-beta/price-sensitivity/recommended-bar', {
      params: { roomType: recommendForm.roomType, stayDate: recommendForm.stayDate },
    })
    recommendation.value = res.data
  } catch (err: any) {
    loadError.value = message(err, 'Could not get a BAR recommendation.')
  } finally {
    busy.value = false
  }
}

async function runParse() {
  busy.value = true
  actionMessage.value = ''
  loadError.value = ''
  try {
    const res = await axios.post('/api/forecast-beta/parse-bar-history')
    actionMessage.value = `Parsed ${res.data.results.length} pipeline run(s) into BAR history.`
  } catch (err: any) {
    loadError.value = message(err, 'Could not parse BAR history.')
  } finally {
    busy.value = false
  }
}

// Training/backtesting can run for minutes against a real booking history,
// so the backend runs them as a background job (POST just starts it) -
// this polls /job-status until it finishes instead of awaiting one request.
async function pollJob(kind: 'train' | 'backtest', summarize: (results: any[]) => string) {
  busy.value = true
  actionMessage.value = `Running ${kind}... this can take a while against real booking history.`
  loadError.value = ''
  try {
    while (true) {
      await new Promise((resolve) => setTimeout(resolve, 2000))
      const res = await axios.get('/api/forecast-beta/job-status')
      const job = res.data.job
      if (job.running) continue
      if (job.error) {
        loadError.value = `${kind === 'train' ? 'Training' : 'Backtest'} failed: ${job.error}`
      } else {
        actionMessage.value = summarize(job.results || [])
      }
      break
    }
    await loadAll()
  } catch (err: any) {
    loadError.value = message(err, `Could not check ${kind} status.`)
  } finally {
    busy.value = false
  }
}

async function runTrain() {
  try {
    await axios.post('/api/forecast-beta/train', { roomType: roomType.value || undefined })
  } catch (err: any) {
    loadError.value = message(err, 'Could not start training.')
    return
  }
  await pollJob('train', (results) => {
    const trained = results.filter((r: any) => !r.skipped).length
    return `Trained ${trained} of ${results.length} (room, lead) model(s).`
  })
}

async function runBacktest() {
  try {
    await axios.post('/api/forecast-beta/backtest', { roomType: roomType.value || undefined })
  } catch (err: any) {
    loadError.value = message(err, 'Could not start the backtest.')
    return
  }
  await pollJob('backtest', (results) => `Backtested ${results.length} (room, lead) combination(s).`)
}

onMounted(loadAll)
</script>
