<template>
  <div class="space-y-4">
    <!-- Front office: today's arrivals -->
    <section class="neu-card space-y-3 p-4 desk-print">
      <div class="flex flex-wrap items-end justify-between gap-2">
        <div>
          <h2 class="text-sm font-semibold text-slate-800">Today's arrivals: upgrade offers for the front desk</h2>
          <p class="text-xs text-slate-500">Pitch from the top. Don't go below the floor without checking with revenue.</p>
        </div>
        <div class="flex flex-wrap items-end gap-2 print:hidden">
          <label><span class="field-label">Arrival date</span><input v-model="deskDate" type="date" class="neu-input" @change="loadDesk" /></label>
          <label><span class="field-label">Asking, % of gap</span><input v-model.number="asking" type="number" min="1" max="100" class="neu-input w-20" @change="loadDesk" /></label>
          <label><span class="field-label">Floor, % of gap</span><input v-model.number="floorShare" type="number" min="1" max="100" class="neu-input w-20" @change="loadDesk" /></label>
          <button type="button" class="btn-flat px-3 py-1.5 text-xs" @click="print">Print</button>
        </div>
      </div>
      <p v-if="deskError" class="text-sm font-semibold text-rose-700">{{ deskError }}</p>
      <template v-else-if="desk">
        <div class="grid grid-cols-2 gap-3 text-xs sm:grid-cols-5">
          <div><p class="text-slate-500">Offers</p><p class="text-base font-semibold">{{ desk.summary.offers }}</p></div>
          <div><p class="text-slate-500">Potential at asking</p><p class="text-base font-semibold">{{ n(desk.summary.potentialAtAsking) }}</p></div>
          <div><p class="text-slate-500">Sold</p><p class="text-base font-semibold text-emerald-700">{{ desk.summary.sold }} · {{ n(desk.summary.soldRevenue) }}</p></div>
          <div><p class="text-slate-500">Declined</p><p class="text-base font-semibold">{{ desk.summary.declined }}</p></div>
          <div><p class="text-slate-500">Sold below floor</p><p class="text-base font-semibold" :class="desk.summary.soldBelowFloor ? 'text-rose-700' : ''">{{ desk.summary.soldBelowFloor }}</p></div>
        </div>
        <div class="overflow-x-auto">
          <table class="w-full text-left text-xs">
            <thead class="text-slate-500"><tr class="border-b border-slate-200">
              <th class="px-2 py-2 font-semibold">Score</th><th class="px-2 py-2 font-semibold">Reservation</th>
              <th class="px-2 py-2 font-semibold">Booked</th><th class="px-2 py-2 font-semibold">Nights</th>
              <th class="px-2 py-2 font-semibold">Channel</th><th class="px-2 py-2 font-semibold">Offer</th>
              <th class="px-2 py-2 font-semibold">Asking / night</th><th class="px-2 py-2 font-semibold">Floor / night</th>
              <th class="px-2 py-2 font-semibold">Asking total</th><th class="px-2 py-2 font-semibold">Floor total</th>
              <th class="px-2 py-2 font-semibold">Outcome</th>
            </tr></thead>
            <tbody>
              <tr v-for="o in desk.offers" :key="o.reservationId" class="border-b border-slate-100 align-top" :class="o.lowPotential ? 'text-slate-400' : ''">
                <td class="px-2 py-2"><span class="font-semibold">{{ o.score }}</span><span class="block text-[11px] text-slate-500">{{ o.why.join(' · ') }}</span></td>
                <td class="px-2 py-2">{{ o.reservationId }}</td>
                <td class="px-2 py-2">{{ o.roomType }}</td><td class="px-2 py-2">{{ o.nights }}</td>
                <td class="px-2 py-2">{{ o.channel }}</td><td class="px-2 py-2 font-semibold">{{ o.offerRoom }}</td>
                <td class="px-2 py-2">{{ n(o.askingPerNight) }}</td><td class="px-2 py-2">{{ n(o.floorPerNight) }}</td>
                <td class="px-2 py-2 font-semibold">{{ n(o.askingTotal) }}</td><td class="px-2 py-2">{{ n(o.floorTotal) }}</td>
                <td class="px-2 py-2">
                  <template v-if="o.outcome">
                    <span :class="o.outcome.status === 'sold' ? 'font-semibold text-emerald-700' : 'text-slate-500'">
                      {{ o.outcome.status === 'sold' ? `Sold ${n(o.outcome.soldPrice)}` : 'Declined' }}
                    </span>
                    <span v-if="o.outcome.belowFloor" class="block font-semibold text-rose-700">Below floor</span>
                    <button type="button" class="block text-[11px] underline print:hidden" @click="record(o, 'clear')">Undo</button>
                  </template>
                  <div v-else class="flex flex-wrap items-center gap-1 print:hidden">
                    <input v-model.number="soldPrice[o.reservationId]" type="number" min="0" step="10000" class="neu-input w-24 py-0.5" :placeholder="String(o.askingTotal)" />
                    <button type="button" class="btn-flat px-2 py-0.5 text-[11px]" :disabled="saving" @click="record(o, 'sold')">Sold</button>
                    <button type="button" class="btn-flat px-2 py-0.5 text-[11px]" :disabled="saving" @click="record(o, 'declined')">Declined</button>
                  </div>
                </td>
              </tr>
              <tr v-if="!desk.offers.length"><td colspan="11" class="px-2 py-6 text-center text-slate-500">No arrivals worth an upgrade pitch on this date.</td></tr>
            </tbody>
          </table>
        </div>
        <p class="text-xs text-slate-500">
          {{ desk.note }}
          <template v-if="desk.groupBookingsSkipped">{{ desk.groupBookingsSkipped }} group-block booking(s) left out. </template>
          {{ desk.scoreLimits }}
        </p>
      </template>
      <p v-else class="text-xs text-slate-500">Loading…</p>
    </section>

    <form class="neu-card flex flex-wrap items-end gap-2 p-3 print:hidden" @submit.prevent="load">
      <label>
        <span class="field-label">Next</span>
        <select v-model.number="days" class="neu-input" @change="load">
          <option :value="7">7 days</option>
          <option :value="14">14 days</option>
          <option :value="30">30 days</option>
        </select>
      </label>
      <label>
        <span class="field-label">Upgrade price, % of BAR gap</span>
        <input v-model.number="share" type="number" min="1" max="100" class="neu-input w-24" />
      </label>
      <label>
        <span class="field-label">Lower type counts as full at %</span>
        <input v-model.number="fullAt" type="number" min="1" max="100" class="neu-input w-24" />
      </label>
      <label>
        <span class="field-label">Fill higher type up to %</span>
        <input v-model.number="targetMaxFill" type="number" min="1" max="100" class="neu-input w-24" />
      </label>
      <button type="submit" class="btn-primary px-3 py-1.5 text-xs" :disabled="busy">{{ busy ? 'Checking…' : 'Update' }}</button>
    </form>

    <p v-if="error" class="neu-card p-3 text-sm font-semibold text-rose-700">{{ error }}</p>

    <template v-if="data">
      <div class="neu-card grid grid-cols-2 gap-3 p-4 text-xs sm:grid-cols-4">
        <div><p class="text-slate-500">Nights with opportunities</p><p class="text-base font-semibold">{{ data.summary.nightsWithOpportunities }} of {{ data.days }}</p></div>
        <div><p class="text-slate-500">Upgradeable room-nights</p><p class="text-base font-semibold">{{ n(data.summary.upsellRoomNights) }}</p></div>
        <div><p class="text-slate-500">Potential extra revenue (IDR)</p><p class="text-base font-semibold text-emerald-700">{{ n(data.summary.potentialRevenue) }}</p></div>
        <div><p class="text-slate-500">Arriving bookings to target</p><p class="text-base font-semibold">{{ n(data.summary.targetBookings) }}</p></div>
      </div>

      <div class="neu-card overflow-x-auto p-0">
        <p class="px-3 pt-3 text-sm font-semibold text-slate-800">Upgrade paths by night</p>
        <table class="w-full text-left text-xs">
          <thead class="text-slate-500"><tr class="border-b border-slate-200">
            <th class="px-3 py-2 font-semibold">Night</th>
            <th class="px-3 py-2 font-semibold">Hotel occ. (PMS)</th>
            <th class="px-3 py-2 font-semibold">From (full)</th>
            <th class="px-3 py-2 font-semibold">To (spare)</th>
            <th class="px-3 py-2 font-semibold">Rooms</th>
            <th class="px-3 py-2 font-semibold">BAR gap</th>
            <th class="px-3 py-2 font-semibold">Suggested price</th>
            <th class="px-3 py-2 font-semibold">Potential</th>
          </tr></thead>
          <tbody>
            <template v-for="night in data.nights" :key="night.date">
              <tr v-if="!night.inventoryAvailable" class="border-b border-slate-100">
                <td class="whitespace-nowrap px-3 py-2">{{ day(night.date) }}</td>
                <td class="px-3 py-2">{{ pct(night.pmsOccupancy) }}</td>
                <td colspan="6" class="px-3 py-2 text-slate-400">No inventory for this night - run the pipeline</td>
              </tr>
              <tr v-else-if="!night.paths.length" class="border-b border-slate-100">
                <td class="whitespace-nowrap px-3 py-2">{{ day(night.date) }}</td>
                <td class="px-3 py-2">{{ pct(night.pmsOccupancy) }}</td>
                <td colspan="6" class="px-3 py-2 text-slate-400">
                  {{ night.constrained.length ? `${night.constrained.join(', ')} full, but no higher type has rooms to spare` : 'No room type is full' }}
                </td>
              </tr>
              <tr v-for="(p, i) in night.paths" v-else :key="`${night.date}-${p.from}-${p.to}`" class="border-b border-slate-100">
                <td class="whitespace-nowrap px-3 py-2">{{ i === 0 ? day(night.date) : '' }}</td>
                <td class="px-3 py-2">{{ i === 0 ? pct(night.pmsOccupancy) : '' }}</td>
                <td class="px-3 py-2">{{ p.from }} <span class="text-rose-700">{{ p.fromFill }}%</span></td>
                <td class="px-3 py-2">{{ p.to }} <span class="text-emerald-700">{{ p.toFill }}%</span></td>
                <td class="px-3 py-2 font-semibold">{{ p.upsellRooms }}</td>
                <td class="px-3 py-2" :title="`${p.fromLevel} ${n(p.fromRate)} → ${p.toLevel} ${n(p.toRate)}`">{{ n(p.rateGap) }}</td>
                <td class="px-3 py-2 font-semibold">{{ n(p.suggestedPrice) }}</td>
                <td class="px-3 py-2">{{ n(p.potentialRevenue) }}</td>
              </tr>
            </template>
          </tbody>
        </table>
      </div>

      <div class="neu-card overflow-x-auto p-0">
        <p class="px-3 pt-3 text-sm font-semibold text-slate-800">Upgrade targets: arriving in a full room type</p>
        <table class="w-full text-left text-xs">
          <thead class="text-slate-500"><tr class="border-b border-slate-200">
            <th class="px-3 py-2 font-semibold">Score</th>
            <th class="px-3 py-2 font-semibold">Reservation</th><th class="px-3 py-2 font-semibold">Arrival</th>
            <th class="px-3 py-2 font-semibold">Nights</th><th class="px-3 py-2 font-semibold">Room type</th>
            <th class="px-3 py-2 font-semibold">Channel</th><th class="px-3 py-2 font-semibold">Can move to</th>
          </tr></thead>
          <tbody>
            <tr v-for="t in data.targets" :key="t.reservationId" class="border-b border-slate-100" :class="t.lowPotential ? 'text-slate-400' : ''">
              <td class="px-3 py-2"><span class="font-semibold">{{ t.score }}</span><span class="block text-[11px] text-slate-500">{{ t.why.join(' · ') }}</span></td>
              <td class="px-3 py-2">{{ t.reservationId }}</td><td class="whitespace-nowrap px-3 py-2">{{ day(t.arrival) }}</td>
              <td class="px-3 py-2">{{ t.nights }}</td><td class="px-3 py-2">{{ t.roomType }}</td>
              <td class="px-3 py-2">{{ t.channel }}</td><td class="px-3 py-2">{{ t.upgradeTo.join(', ') }}</td>
            </tr>
            <tr v-if="!data.targets.length"><td colspan="7" class="px-3 py-6 text-center text-slate-500">No arriving bookings to target.</td></tr>
          </tbody>
        </table>
        <p v-if="data.targetsTruncated" class="px-3 pb-3 text-xs text-slate-500">Showing the first 300.</p>
        <p class="px-3 pb-3 text-xs text-slate-500">
          Highest score first; grey = low potential.
          <template v-if="data.groupBookingsSkipped">{{ data.groupBookingsSkipped }} group-block booking(s) left out. </template>
          {{ data.scoreLimits }}
        </p>
      </div>
      <p class="text-xs text-slate-500">
        {{ data.method }} Inventory from the last pipeline run<template v-if="data.inventoryUpdatedAt"> ({{ new Date(data.inventoryUpdatedAt).toLocaleString() }})</template>.
      </p>
    </template>
  </div>
</template>

<script setup lang="ts">
import { onMounted, reactive, ref } from 'vue'
import axios from '../plugins/axios'

const days = ref(7)
const share = ref(50)
const fullAt = ref(85)
const targetMaxFill = ref(85)
const data = ref<any>(null)
const error = ref('')
const busy = ref(false)

const n = (v: number | null | undefined) => (v == null ? '—' : new Intl.NumberFormat('en-US', { maximumFractionDigits: 0 }).format(v))
const pct = (v: number | null | undefined) => (v == null ? '—' : `${v.toFixed(1)}%`)
function day(iso: string) {
  const [y, m, d] = iso.split('-').map(Number)
  return new Date(y, m - 1, d).toLocaleDateString(undefined, { weekday: 'short', day: 'numeric', month: 'short' })
}

function localIso(d = new Date()) {
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`
}
const deskDate = ref(localIso())
const asking = ref(50)
const floorShare = ref(30)
const desk = ref<any>(null)
const deskError = ref('')
const saving = ref(false)
const soldPrice = reactive<Record<number, number | undefined>>({})

async function loadDesk() {
  deskError.value = ''
  try {
    const res = await axios.get('/api/rms/upsell/arrivals', {
      params: { date: deskDate.value, asking: asking.value, floor: floorShare.value },
    })
    desk.value = res.data
  } catch (err: any) {
    deskError.value = err?.response?.data?.message || "Could not load today's arrivals."
  }
}
async function record(o: any, status: 'sold' | 'declined' | 'clear') {
  saving.value = true
  try {
    await axios.post('/api/rms/upsell/outcomes', {
      reservationId: o.reservationId, date: o.arrival, status, offerRoom: o.offerRoom,
      soldPrice: status === 'sold' ? (soldPrice[o.reservationId] ?? o.askingTotal) : undefined,
      floorTotal: o.floorTotal,
    })
    await loadDesk()
  } catch (err: any) {
    deskError.value = err?.response?.data?.message || 'Could not save the outcome.'
  } finally {
    saving.value = false
  }
}
const print = () => window.print()

async function load() {
  busy.value = true
  error.value = ''
  try {
    const res = await axios.get('/api/rms/upsell', {
      params: { days: days.value, share: share.value, fullAt: fullAt.value, targetMaxFill: targetMaxFill.value },
    })
    data.value = res.data
  } catch (err: any) {
    error.value = err?.response?.data?.message || 'Could not load upsell opportunities.'
  } finally {
    busy.value = false
  }
}
onMounted(() => { loadDesk(); load() })
</script>
