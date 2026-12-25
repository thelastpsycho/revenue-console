<template>
  <div class="space-y-4">
    <form class="neu-card flex flex-wrap items-end gap-2 p-3" @submit.prevent="load">
      <div class="seg" role="tablist" aria-label="Compare with">
        <button v-for="o in windows" :key="o.days" type="button" role="tab"
                class="seg-btn" :aria-selected="!since && days === o.days"
                @click="pick(o.days)">{{ o.label }}</button>
      </div>
      <label>
        <span class="field-label">Or since</span>
        <input v-model="since" type="date" class="neu-input" @change="load" />
      </label>
      <label>
        <span class="field-label">Stay months</span>
        <select v-model.number="months" class="neu-input" @change="load">
          <option :value="3">3</option><option :value="6">6</option><option :value="12">12</option>
        </select>
      </label>
      <span v-if="data?.quality === 'estimated'" class="text-xs text-amber-700">
        The start of this window is before booking history was first observed — figures are estimated.
      </span>
    </form>

    <p v-if="error" class="neu-card p-3 text-sm font-semibold text-rose-700">{{ error }}</p>
    <p v-else-if="!data" class="neu-card p-3 text-xs text-slate-500">Loading…</p>
    <template v-else>
      <div class="neu-card space-y-1 p-4 text-sm text-slate-700">
        <p v-for="line in data.summary" :key="line">{{ line }}</p>
        <p class="pt-1 text-xs text-slate-500">{{ data.basis }}</p>
      </div>

      <div class="neu-card overflow-x-auto p-0">
        <table class="w-full text-left text-xs">
          <thead class="text-slate-500">
            <tr class="border-b border-slate-200">
              <th class="px-3 py-2 font-semibold">Stay month</th>
              <th class="px-3 py-2 font-semibold">New</th>
              <th class="px-3 py-2 font-semibold">Cancelled</th>
              <th class="px-3 py-2 font-semibold">Modified</th>
              <th class="px-3 py-2 font-semibold">Net RN</th>
              <th class="px-3 py-2 font-semibold">Net revenue</th>
              <th class="px-3 py-2 font-semibold">ADR on books</th>
              <th class="px-3 py-2 font-semibold">Main driver</th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="m in data.months" :key="m.month"
                :class="['cursor-pointer border-b border-slate-100', selected === m.month ? 'bg-slate-50' : '']"
                @click="selected = selected === m.month ? '' : m.month">
              <td class="px-3 py-2 font-semibold text-slate-700">{{ m.label }}</td>
              <td class="px-3 py-2 text-emerald-700">{{ signed(m.byKind.new.roomNights) }}</td>
              <td class="px-3 py-2 text-rose-700">{{ signed(m.byKind.cancelled.roomNights) }}</td>
              <td class="px-3 py-2">{{ signed(m.byKind.modified.roomNights) }}</td>
              <td class="px-3 py-2 font-semibold">{{ signed(m.netRoomNights) }}</td>
              <td class="px-3 py-2">{{ idr(m.netRevenue) }}</td>
              <td class="px-3 py-2">{{ m.onTheBooks.adrChangePct == null ? '—' : `${m.onTheBooks.adrChangePct > 0 ? '+' : ''}${m.onTheBooks.adrChangePct}%` }}</td>
              <td class="px-3 py-2 text-slate-500">{{ m.byChannel[0] ? `${m.byChannel[0].name} ${signed(m.byChannel[0].roomNights)}` : '—' }}</td>
            </tr>
          </tbody>
        </table>
      </div>

      <div class="grid grid-cols-1 gap-4 lg:grid-cols-2">
        <div v-for="t in driverTables" :key="t.title" class="neu-card overflow-x-auto p-0">
          <p class="px-3 pt-3 text-sm font-semibold text-slate-800">{{ t.title }} <span class="font-normal text-slate-500">· {{ scopeLabel }}</span></p>
          <table class="w-full text-left text-xs">
            <thead class="text-slate-500"><tr class="border-b border-slate-200">
              <th class="px-3 py-2 font-semibold"></th><th class="px-3 py-2 font-semibold">Net RN</th>
              <th class="px-3 py-2 font-semibold">New</th><th class="px-3 py-2 font-semibold">Cancelled</th>
              <th class="px-3 py-2 font-semibold">Modified</th><th class="px-3 py-2 font-semibold">Revenue</th>
            </tr></thead>
            <tbody>
              <tr v-for="r in t.rows" :key="r.name" class="border-b border-slate-100">
                <td class="px-3 py-2">{{ r.name }}</td><td class="px-3 py-2 font-semibold">{{ signed(r.roomNights) }}</td>
                <td class="px-3 py-2">{{ signed(r.new) }}</td><td class="px-3 py-2">{{ signed(r.cancelled) }}</td>
                <td class="px-3 py-2">{{ signed(r.modified) }}</td><td class="px-3 py-2">{{ idr(r.revenue) }}</td>
              </tr>
              <tr v-if="!t.rows.length"><td colspan="6" class="px-3 py-4 text-center text-slate-500">No change</td></tr>
            </tbody>
          </table>
        </div>
      </div>

      <div class="neu-card overflow-x-auto p-0">
        <p class="px-3 pt-3 text-sm font-semibold text-slate-800">Biggest single movements</p>
        <table class="w-full text-left text-xs">
          <thead class="text-slate-500"><tr class="border-b border-slate-200">
            <th class="px-3 py-2 font-semibold">Reservation</th><th class="px-3 py-2 font-semibold">What</th>
            <th class="px-3 py-2 font-semibold">Stay</th><th class="px-3 py-2 font-semibold">RN</th>
            <th class="px-3 py-2 font-semibold">Revenue</th><th class="px-3 py-2 font-semibold">Channel / market</th>
            <th class="px-3 py-2 font-semibold">Company</th>
          </tr></thead>
          <tbody>
            <tr v-for="m in data.topMovements" :key="m.reservationId" class="border-b border-slate-100">
              <td class="px-3 py-2 font-mono">{{ m.reservationId }}</td>
              <td class="px-3 py-2">{{ kindLabel[m.kind] }}<span v-if="m.segment === 'Group'" class="text-slate-500"> · group</span></td>
              <td class="whitespace-nowrap px-3 py-2">{{ m.arrival }} → {{ m.departure }}</td>
              <td class="px-3 py-2 font-semibold">{{ signed(m.roomNights) }}</td>
              <td class="px-3 py-2">{{ idr(m.revenue) }}</td>
              <td class="px-3 py-2">{{ m.channel }} · {{ m.market }}</td>
              <td class="px-3 py-2 text-slate-500">{{ m.company }}</td>
            </tr>
            <tr v-if="!data.topMovements.length"><td colspan="7" class="px-3 py-4 text-center text-slate-500">No movements</td></tr>
          </tbody>
        </table>
      </div>
    </template>
  </div>
</template>

<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import axios from '../plugins/axios'

const windows = [{ days: 1, label: 'Since yesterday' }, { days: 7, label: 'Last 7 days' }, { days: 30, label: 'Last 30 days' }]
const days = ref(1)
const since = ref('')
const months = ref(6)
const data = ref<any>(null)
const error = ref('')
const selected = ref('')
const kindLabel: Record<string, string> = { new: 'New booking', cancelled: 'Cancelled', modified: 'Changed' }

const signed = (v: number) => (v > 0 ? `+${v.toLocaleString('en-US')}` : v ? v.toLocaleString('en-US') : '0')
function idr(v: number) {
  const a = Math.abs(v)
  const s = v < 0 ? '-' : v > 0 ? '+' : ''
  if (a >= 1e9) return `${s}${(a / 1e9).toFixed(2)}bn`
  if (a >= 1e6) return `${s}${(a / 1e6).toFixed(1)}m`
  return `${s}${a.toLocaleString('en-US')}`
}
const scope = computed(() => (selected.value ? data.value.months.find((m: any) => m.month === selected.value) : data.value.total))
const scopeLabel = computed(() => (selected.value ? scope.value.label : 'all months (click a month to filter)'))
const driverTables = computed(() => [
  { title: 'By channel', rows: scope.value.byChannel },
  { title: 'By market', rows: scope.value.byMarket },
  { title: 'By company', rows: scope.value.byCompany },
  { title: 'FIT vs group', rows: scope.value.bySegment },
])

function pick(d: number) {
  days.value = d
  since.value = ''
  load()
}
async function load() {
  error.value = ''
  data.value = null
  try {
    const params: Record<string, any> = { months: months.value }
    if (since.value) params.since = since.value
    else params.days = days.value
    data.value = (await axios.get('/api/rms/what-changed', { params, timeout: 60000 })).data
    if (selected.value && !data.value.months.some((m: any) => m.month === selected.value)) selected.value = ''
  } catch (err: any) {
    error.value = err?.response?.data?.message || "Couldn't load what changed."
  }
}
onMounted(load)
</script>
