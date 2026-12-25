<template>
  <div class="space-y-4">
    <form class="neu-card flex flex-wrap items-end gap-2 p-3" @submit.prevent="run">
      <label>
        <span class="field-label">Arrival</span>
        <input v-model="form.arrival" type="date" required class="neu-input" />
      </label>
      <label>
        <span class="field-label">Departure</span>
        <input v-model="form.departure" type="date" required class="neu-input" />
      </label>
      <label>
        <span class="field-label">Rooms per night</span>
        <input v-model="form.rooms" type="text" required placeholder="25 or 25,25,20" class="neu-input w-32" />
      </label>
      <label>
        <span class="field-label">Group rate (IDR gross)</span>
        <input v-model.number="form.rate" type="number" min="0" step="10000" required class="neu-input w-36" />
      </label>
      <label>
        <span class="field-label">Extra spend / room-night</span>
        <input v-model.number="form.ancillary" type="number" min="0" step="10000" placeholder="F&B, meeting" class="neu-input w-36" />
      </label>
      <button type="submit" class="btn-primary px-3 py-1.5 text-xs" :disabled="busy">
        {{ busy ? 'Simulating…' : 'Simulate' }}
      </button>
    </form>

    <p v-if="error" class="neu-card p-3 text-sm font-semibold text-rose-700">{{ error }}</p>

    <template v-if="result">
      <div class="neu-card space-y-3 p-4">
        <div class="flex flex-wrap items-center gap-2">
          <span class="rounded-full px-3 py-1 text-xs font-semibold" :class="verdictClass">{{ verdictText }}</span>
          <span class="text-sm text-slate-700">{{ result.summary.reason }}</span>
        </div>
        <div class="grid grid-cols-2 gap-3 text-xs sm:grid-cols-4">
          <div v-for="k in kpis" :key="k.label">
            <p class="text-slate-500">{{ k.label }}</p>
            <p class="text-base font-semibold text-slate-800">{{ k.value }}</p>
          </div>
        </div>
        <table class="w-full text-left text-xs">
          <thead class="text-slate-500">
            <tr class="border-b border-slate-200">
              <th class="py-1.5 font-semibold"></th>
              <th class="py-1.5 font-semibold">Without group</th>
              <th class="py-1.5 font-semibold">With group</th>
              <th class="py-1.5 font-semibold">Change</th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="m in compare" :key="m.label" class="border-b border-slate-100">
              <td class="py-1.5 text-slate-500">{{ m.label }}</td>
              <td class="py-1.5">{{ m.without }}</td>
              <td class="py-1.5 font-semibold text-slate-800">{{ m.with }}</td>
              <td class="py-1.5" :class="m.delta.startsWith('-') ? 'text-rose-700' : 'text-emerald-700'">{{ m.delta }}</td>
            </tr>
          </tbody>
        </table>
        <ul v-if="result.warnings.length" class="space-y-1 text-xs font-semibold text-amber-700">
          <li v-for="w in result.warnings" :key="w">{{ w }}</li>
        </ul>
      </div>

      <div class="neu-card overflow-x-auto p-0">
        <table class="w-full text-left text-xs">
          <thead class="text-slate-500">
            <tr class="border-b border-slate-200">
              <th class="px-3 py-2 font-semibold">Night</th>
              <th class="px-3 py-2 font-semibold">On books</th>
              <th class="px-3 py-2 font-semibold">Exp. pickup</th>
              <th class="px-3 py-2 font-semibold">FIT ADR</th>
              <th class="px-3 py-2 font-semibold">Group</th>
              <th class="px-3 py-2 font-semibold">Displaced</th>
              <th class="px-3 py-2 font-semibold">Occ. without → with</th>
              <th class="px-3 py-2 font-semibold">Revenue without → with</th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="n in result.nights" :key="n.date" class="border-b border-slate-100">
              <td class="whitespace-nowrap px-3 py-2 text-slate-600">{{ dayLabel(n.date) }}</td>
              <td class="px-3 py-2">{{ n.onTheBooksRooms }}</td>
              <td class="px-3 py-2" :title="pickupTitle(n.pickupBasis)">{{ n.expectedPickup }}</td>
              <td class="px-3 py-2">{{ idr(n.fitAdr) }}</td>
              <td class="px-3 py-2">{{ n.groupRooms }}<span v-if="n.groupRooms < n.groupRoomsRequested" class="text-amber-700"> / {{ n.groupRoomsRequested }}</span></td>
              <td class="px-3 py-2" :class="n.displacedRooms ? 'font-semibold text-rose-700' : ''">{{ n.displacedRooms }}</td>
              <td class="whitespace-nowrap px-3 py-2">{{ pct(n.without.occupancy) }} → {{ pct(n.with.occupancy) }}</td>
              <td class="whitespace-nowrap px-3 py-2">{{ idr(n.without.revenue) }} → {{ idr(n.with.revenue) }}</td>
            </tr>
          </tbody>
        </table>
      </div>
      <p class="text-xs text-slate-500">{{ result.method }} Gross room revenue, IDR.</p>
    </template>
  </div>
</template>

<script setup lang="ts">
import { computed, reactive, ref } from 'vue'
import axios from '../plugins/axios'

const form = reactive({ arrival: '', departure: '', rooms: '', rate: null as number | null, ancillary: null as number | null })
const result = ref<any>(null)
const error = ref('')
const busy = ref(false)

const fmt = new Intl.NumberFormat('en-US', { maximumFractionDigits: 0 })
const idr = (v: number | null | undefined) => (v == null ? '—' : fmt.format(v))
const pct = (v: number | null | undefined) => (v == null ? '—' : `${v.toFixed(1)}%`)
const signed = (v: number, f: (x: number) => string) => (v >= 0 ? `+${f(v)}` : `-${f(-v)}`)
function dayLabel(iso: string) {
  const [y, m, d] = iso.split('-').map(Number)
  return new Date(y, m - 1, d).toLocaleDateString(undefined, { weekday: 'short', day: 'numeric', month: 'short' })
}
function pickupTitle(basis: string) {
  return basis === 'last_year' ? "Last year's pickup from the same lead time"
    : basis === 'past' ? 'Past night - no more pickup' : 'No last-year comparison available'
}

const verdictText = computed(() => ({
  take: 'Take it', neutral: 'Neutral', decline_or_renegotiate: 'Decline or renegotiate',
} as Record<string, string>)[result.value?.summary.verdict] || '')
const verdictClass = computed(() => ({
  take: 'bg-emerald-50 text-emerald-700', neutral: 'bg-slate-100 text-slate-700',
  decline_or_renegotiate: 'bg-rose-50 text-rose-700',
} as Record<string, string>)[result.value?.summary.verdict] || '')

const kpis = computed(() => {
  const s = result.value.summary
  return [
    { label: 'Net gain (IDR)', value: signed(s.netGain, idr) },
    { label: 'Group room-nights', value: idr(s.groupRoomNights) },
    { label: 'Displaced FIT (room-nights / IDR)', value: `${s.displacedRoomNights} / ${idr(s.displacementCost)}` },
    { label: 'Break-even group rate', value: s.breakEvenRate ? idr(s.breakEvenRate) : 'No displacement' },
  ]
})
const compare = computed(() => {
  const { without: a, with: b } = result.value.summary
  return [
    { label: 'Occupancy', without: pct(a.occupancy), with: pct(b.occupancy),
      delta: `${signed(b.occupancy - a.occupancy, (x) => x.toFixed(1))} pts` },
    { label: 'ADR', without: idr(a.adr), with: idr(b.adr), delta: signed((b.adr || 0) - (a.adr || 0), idr) },
    { label: 'Room revenue', without: idr(a.revenue), with: idr(b.revenue), delta: signed(b.revenue - a.revenue, idr) },
    { label: 'Room-nights', without: idr(a.roomNights), with: idr(b.roomNights), delta: signed(b.roomNights - a.roomNights, idr) },
  ]
})

async function run() {
  busy.value = true
  error.value = ''
  try {
    const res = await axios.get('/api/rms/group-simulation', {
      params: {
        arrival: form.arrival, departure: form.departure, rooms: form.rooms.replace(/\s+/g, ''),
        rate: form.rate, ancillary: form.ancillary || undefined,
      },
    })
    result.value = res.data
  } catch (err: any) {
    error.value = err?.response?.data?.message || 'Could not run the simulation.'
    result.value = null
  } finally {
    busy.value = false
  }
}
</script>
