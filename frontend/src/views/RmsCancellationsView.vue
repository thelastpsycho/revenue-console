<template>
  <div class="space-y-4">
    <!-- Outlook -->
    <div class="neu-card space-y-3 p-4">
      <div class="flex flex-wrap items-end justify-between gap-2">
        <h2 class="text-sm font-semibold text-slate-800">Outlook: bookings on the books</h2>
        <label class="text-xs">
          <span class="field-label">Next</span>
          <select v-model.number="outlookDays" class="neu-input" @change="loadOutlook">
            <option :value="14">14 days</option>
            <option :value="30">30 days</option>
            <option :value="60">60 days</option>
            <option :value="90">90 days</option>
          </select>
        </label>
      </div>
      <p v-if="outlookError" class="text-sm font-semibold text-rose-700">{{ outlookError }}</p>
      <template v-else-if="outlook">
        <div class="grid grid-cols-2 gap-3 text-xs sm:grid-cols-3">
          <div><p class="text-slate-500">On the books</p><p class="text-base font-semibold">{{ n(outlook.onTheBooksRoomNights) }} room-nights</p></div>
          <div><p class="text-slate-500">Expected to cancel</p><p class="text-base font-semibold text-rose-700">{{ n(outlook.expectedCancelledRoomNights) }} room-nights</p></div>
          <div><p class="text-slate-500">Expected rate</p><p class="text-base font-semibold">{{ pct(outlook.expectedRate) }}</p></div>
        </div>
        <table class="w-full text-left text-xs">
          <thead class="text-slate-500"><tr class="border-b border-slate-200">
            <th class="py-1.5 font-semibold">Channel</th><th class="py-1.5 font-semibold">On the books</th>
            <th class="py-1.5 font-semibold">Expected to cancel</th><th class="py-1.5 font-semibold">Rate</th>
          </tr></thead>
          <tbody>
            <tr v-for="c in outlook.byChannel" :key="c.name" class="border-b border-slate-100">
              <td class="py-1.5">{{ c.name }}</td><td class="py-1.5">{{ n(c.roomNights) }}</td>
              <td class="py-1.5">{{ n(c.expectedCancelledRoomNights) }}</td><td class="py-1.5">{{ pct(c.expectedRate) }}</td>
            </tr>
          </tbody>
        </table>
        <div>
          <p class="mb-1 text-xs text-slate-500">Expected cancelled rooms per night</p>
          <div class="flex h-24 items-end gap-px">
            <div
              v-for="night in outlook.byNight" :key="night.date"
              class="flex-1 rounded-t bg-rose-300"
              :style="{ height: `${barHeight(night.expectedCancelledRooms)}%` }"
              :title="`${day(night.date)}: ${night.expectedCancelledRooms} rooms`"
            />
          </div>
          <div class="mt-1 flex justify-between text-[11px] text-slate-400">
            <span>{{ day(outlook.start) }}</span><span>{{ day(outlook.end) }}</span>
          </div>
        </div>
        <p class="text-xs text-slate-500">{{ outlook.method }} Based on {{ n(outlook.historyBookings) }} bookings arriving {{ day(outlook.historyFrom) }} – {{ day(outlook.historyTo) }}.</p>
      </template>
      <p v-else class="text-xs text-slate-500">Loading…</p>
    </div>

    <!-- History -->
    <form class="neu-card flex flex-wrap items-end gap-2 p-3" @submit.prevent="loadHistory">
      <label><span class="field-label">Arrivals from</span><input v-model="from" type="date" class="neu-input" /></label>
      <label><span class="field-label">to</span><input v-model="to" type="date" class="neu-input" /></label>
      <button type="submit" class="btn-primary px-3 py-1.5 text-xs" :disabled="busy">Show history</button>
      <span v-if="history && !history.complete" class="text-xs text-amber-700">Includes future arrivals - their outcome isn't final yet.</span>
    </form>
    <p v-if="historyError" class="neu-card p-3 text-sm font-semibold text-rose-700">{{ historyError }}</p>
    <template v-if="history">
      <div class="neu-card grid grid-cols-2 gap-3 p-4 text-xs sm:grid-cols-5">
        <div><p class="text-slate-500">Bookings</p><p class="text-base font-semibold">{{ n(history.overall.bookings) }}</p></div>
        <div><p class="text-slate-500">Cancelled</p><p class="text-base font-semibold">{{ n(history.overall.cancelled) }} ({{ pct(history.overall.cancellationRate) }})</p></div>
        <div><p class="text-slate-500">Room-nights cancelled</p><p class="text-base font-semibold">{{ pct(history.overall.roomNightCancellationRate) }}</p></div>
        <div><p class="text-slate-500">Median cancel, days before arrival</p><p class="text-base font-semibold">{{ history.overall.medianDaysBeforeArrival ?? '—' }}</p></div>
        <div><p class="text-slate-500">No-shows</p><p class="text-base font-semibold">{{ n(history.overall.noShows) }}</p></div>
      </div>
      <div class="grid grid-cols-1 gap-4 lg:grid-cols-2">
        <div v-for="t in tables" :key="t.title" class="neu-card overflow-x-auto p-0">
          <p class="px-3 pt-3 text-sm font-semibold text-slate-800">{{ t.title }}</p>
          <table class="w-full text-left text-xs">
            <thead class="text-slate-500"><tr class="border-b border-slate-200">
              <th class="px-3 py-2 font-semibold"></th><th class="px-3 py-2 font-semibold">Bookings</th>
              <th class="px-3 py-2 font-semibold">Cancel rate</th><th class="px-3 py-2 font-semibold">Room-night rate</th>
              <th class="px-3 py-2 font-semibold">Median days out</th><th class="px-3 py-2 font-semibold">Within 7 days</th>
            </tr></thead>
            <tbody>
              <tr v-for="r in t.rows" :key="r.name" class="border-b border-slate-100">
                <td class="px-3 py-2">{{ r.name }}</td><td class="px-3 py-2">{{ n(r.bookings) }}</td>
                <td class="px-3 py-2 font-semibold">{{ pct(r.cancellationRate) }}</td><td class="px-3 py-2">{{ pct(r.roomNightCancellationRate) }}</td>
                <td class="px-3 py-2">{{ r.medianDaysBeforeArrival ?? '—' }}</td><td class="px-3 py-2">{{ pct(r.within7DaysShare) }}</td>
              </tr>
            </tbody>
          </table>
        </div>
        <div class="neu-card p-4">
          <p class="mb-2 text-sm font-semibold text-slate-800">When cancellations happen (days before arrival)</p>
          <div v-for="b in history.cancelTiming" :key="b.name" class="mb-1.5 flex items-center gap-2 text-xs">
            <span class="w-24 shrink-0 text-slate-500">{{ b.name }}</span>
            <div class="h-3 flex-1 rounded bg-slate-100"><div class="h-3 rounded bg-rose-300" :style="{ width: `${b.share || 0}%` }" /></div>
            <span class="w-20 shrink-0 text-right">{{ n(b.cancelled) }} · {{ pct(b.share) }}</span>
          </div>
        </div>
      </div>
    </template>
  </div>
</template>

<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import axios from '../plugins/axios'

const outlook = ref<any>(null)
const history = ref<any>(null)
const outlookDays = ref(30)
const outlookError = ref('')
const historyError = ref('')
const busy = ref(false)
const from = ref('')
const to = ref('')

const n = (v: number | null | undefined) => (v == null ? '—' : new Intl.NumberFormat('en-US', { maximumFractionDigits: 1 }).format(v))
const pct = (v: number | null | undefined) => (v == null ? '—' : `${v}%`)
function day(iso: string) {
  const [y, m, d] = iso.split('-').map(Number)
  return new Date(y, m - 1, d).toLocaleDateString(undefined, { day: 'numeric', month: 'short', year: 'numeric' })
}
const maxNight = computed(() => Math.max(1, ...(outlook.value?.byNight || []).map((x: any) => x.expectedCancelledRooms)))
const barHeight = (v: number) => Math.max(2, (v / maxNight.value) * 100)
const tables = computed(() => history.value ? [
  { title: 'By channel', rows: history.value.byChannel },
  { title: 'By lead time (booked how far ahead)', rows: history.value.byLeadTime },
  { title: 'FIT vs group', rows: history.value.bySegment },
  { title: 'By market', rows: history.value.byMarket },
] : [])

async function loadOutlook() {
  outlookError.value = ''
  try {
    outlook.value = (await axios.get('/api/rms/cancellations/outlook', { params: { days: outlookDays.value } })).data
  } catch (err: any) {
    outlookError.value = err?.response?.data?.message || 'Could not load the outlook.'
  }
}
async function loadHistory() {
  busy.value = true
  historyError.value = ''
  try {
    const res = await axios.get('/api/rms/cancellations', { params: { start: from.value || undefined, end: to.value || undefined } })
    history.value = res.data
    from.value = res.data.start
    to.value = res.data.end
  } catch (err: any) {
    historyError.value = err?.response?.data?.message || 'Could not load cancellation history.'
  } finally {
    busy.value = false
  }
}
onMounted(() => { loadOutlook(); loadHistory() })
</script>
