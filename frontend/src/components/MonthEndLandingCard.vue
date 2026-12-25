<template>
  <div class="neu-card overflow-hidden">
    <div class="flex flex-wrap items-center justify-between gap-2 border-b border-slate-200 p-4">
      <h2 class="text-sm font-semibold text-app-tertiary">Month-end landing vs budget</h2>
      <div class="flex items-center gap-2 text-xs">
        <select v-model.number="months" class="neu-input" @change="load">
          <option :value="3">3 months</option>
          <option :value="6">6 months</option>
          <option :value="12">12 months</option>
        </select>
        <button type="button" class="btn-flat px-2 py-1 text-xs" :disabled="loading" @click="load">Refresh</button>
      </div>
    </div>
    <p v-if="error" class="p-4 text-xs font-semibold text-rose-700">{{ error }}</p>
    <RmsSkeleton v-else-if="loading && !data" variant="table" :count="4" :columns="8" />
    <div v-else-if="data" class="overflow-x-auto">
      <table class="w-full text-left text-xs">
        <thead class="text-slate-500">
          <tr class="border-b border-slate-200">
            <th class="px-4 py-2 font-semibold">Month</th>
            <th class="px-4 py-2 font-semibold">On the books</th>
            <th class="px-4 py-2 font-semibold">Forecast occ.</th>
            <th class="px-4 py-2 font-semibold">Budget occ.</th>
            <th class="px-4 py-2 font-semibold">Forecast room-nights</th>
            <th class="px-4 py-2 font-semibold">Forecast ADR</th>
            <th class="px-4 py-2 font-semibold">Forecast revenue</th>
            <th class="px-4 py-2 font-semibold">Budget revenue</th>
            <th class="px-4 py-2 font-semibold">Gap</th>
            <th class="px-4 py-2 font-semibold">Model</th>
          </tr>
        </thead>
        <tbody>
          <tr v-for="m in data.months" :key="m.month" class="border-b border-slate-100">
            <td class="whitespace-nowrap px-4 py-2 font-semibold">
              <span :class="['mr-1.5 inline-block h-2 w-2 rounded-full', dot(m.status)]" :title="statusText(m.status)" />
              {{ monthLabel(m.month) }}
            </td>
            <td class="px-4 py-2">{{ pct(m.onTheBooks.occupancy) }} · {{ n(m.onTheBooks.roomNights) }}</td>
            <td class="px-4 py-2 font-semibold">{{ pct(m.forecast.occupancy) }}</td>
            <td class="px-4 py-2">{{ m.budget ? pct(m.budget.occupancy) : '—' }}</td>
            <td class="px-4 py-2">{{ n(m.forecast.roomNights) }}</td>
            <td class="px-4 py-2">{{ n(m.forecast.adr) }}</td>
            <td class="px-4 py-2">{{ n(m.forecast.revenue) }}</td>
            <td class="px-4 py-2">{{ m.budget ? n(m.budget.revenue) : 'No budget' }}</td>
            <td class="whitespace-nowrap px-4 py-2" :class="gapClass(m)">
              <template v-if="m.gap">{{ signed(m.gap.revenue) }} ({{ m.gap.revenuePct }}%)</template>
              <template v-else>—</template>
            </td>
            <td class="px-4 py-2 text-slate-500" title="Share of Deluxe/Premiere nights forecast by a trained model">
              {{ m.modelCoverage == null ? '—' : `${m.modelCoverage}%` }}
            </td>
          </tr>
        </tbody>
      </table>
      <p class="px-4 py-3 text-xs text-slate-500">
        Red: forecast revenue under {{ data.behindThresholdPct }}% of budget. Amber: under 100%. {{ data.method }}
      </p>
    </div>
  </div>
</template>

<script setup lang="ts">
import { onMounted, ref } from 'vue'
import axios from '../plugins/axios'
import RmsSkeleton from './RmsSkeleton.vue'

const months = ref(6)
const data = ref<any>(null)
const loading = ref(false)
const error = ref('')

const fmt = new Intl.NumberFormat('en-US', { maximumFractionDigits: 0 })
const n = (v: number | null | undefined) => (v == null ? '—' : fmt.format(v))
const pct = (v: number | null | undefined) => (v == null ? '—' : `${v.toFixed(1)}%`)
const signed = (v: number) => (v >= 0 ? `+${fmt.format(v)}` : `-${fmt.format(-v)}`)
function monthLabel(ym: string) {
  const [y, m] = ym.split('-').map(Number)
  return new Date(y, m - 1, 1).toLocaleDateString(undefined, { month: 'short', year: 'numeric' })
}
const dot = (s: string) => ({ behind: 'bg-rose-500', watch: 'bg-amber-400', on_track: 'bg-emerald-500' } as Record<string, string>)[s] || 'bg-slate-300'
const statusText = (s: string) => ({ behind: 'Behind budget', watch: 'Slightly behind', on_track: 'On track', no_budget: 'No budget loaded' } as Record<string, string>)[s] || s
const gapClass = (m: any) => (m.status === 'behind' ? 'font-semibold text-rose-700' : m.status === 'watch' ? 'text-amber-700' : m.status === 'on_track' ? 'text-emerald-700' : '')

async function load() {
  loading.value = true
  error.value = ''
  try {
    data.value = (await axios.get('/api/forecast-beta/month-end', { params: { months: months.value }, timeout: 120000 })).data
  } catch (err: any) {
    error.value = err?.response?.data?.message || 'Could not load the month-end forecast.'
  } finally {
    loading.value = false
  }
}
onMounted(load)
</script>
