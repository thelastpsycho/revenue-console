<template>
  <div class="space-y-4">
    <form class="neu-card flex flex-wrap items-end gap-2 p-3" @submit.prevent="reload">
      <label>
        <span class="field-label">Type</span>
        <select v-model="category" class="neu-input" @change="reload">
          <option value="">All changes</option>
          <option value="bar">BAR pushed to D-EDGE</option>
          <option value="allotment">Allotment pushed to PMS</option>
          <option value="bar_hold">BAR holds</option>
          <option value="allotment_hold">Allotment holds</option>
        </select>
      </label>
      <label>
        <span class="field-label">Covers stay date</span>
        <input v-model="stayDate" type="date" class="neu-input" @change="reload" />
      </label>
      <button v-if="category || stayDate" type="button" class="btn-flat px-2 py-1 text-xs" @click="clearFilters">
        Clear filters
      </button>
      <span class="ml-auto text-xs text-slate-500">{{ total }} change{{ total === 1 ? '' : 's' }}</span>
    </form>

    <div class="neu-card overflow-x-auto p-0">
      <p v-if="error" class="p-4 text-sm font-semibold text-rose-700">{{ error }}</p>
      <table v-else class="w-full text-left text-xs">
        <thead class="text-slate-500">
          <tr class="border-b border-slate-200">
            <th class="px-3 py-2 font-semibold">When</th>
            <th class="px-3 py-2 font-semibold">Change</th>
            <th class="px-3 py-2 font-semibold">Stay dates</th>
            <th class="px-3 py-2 font-semibold">Source</th>
          </tr>
        </thead>
        <tbody>
          <tr v-for="e in entries" :key="e.id" class="border-b border-slate-100 align-top">
            <td class="whitespace-nowrap px-3 py-2 text-slate-500">{{ when(e.at) }}</td>
            <td class="px-3 py-2">
              <span :class="e.success ? 'text-slate-700' : 'font-semibold text-rose-700'">{{ e.summary }}</span>
              <span v-if="e.details?.note" class="block text-slate-500">{{ e.details.note }}</span>
            </td>
            <td class="whitespace-nowrap px-3 py-2 text-slate-600">{{ range(e.start_date, e.end_date) }}</td>
            <td class="px-3 py-2 text-slate-500">
              {{ sourceText(e.source) }}<template v-if="e.actor"> · {{ e.actor }}</template>
            </td>
          </tr>
          <tr v-if="loaded && !entries.length">
            <td colspan="4" class="px-3 py-6 text-center text-slate-500">No changes recorded yet.</td>
          </tr>
        </tbody>
      </table>
      <div v-if="entries.length < total" class="border-t border-slate-100 p-3 text-center">
        <button type="button" class="btn-flat px-3 py-1 text-xs" :disabled="busy" @click="loadMore">Load more</button>
      </div>
    </div>
  </div>
</template>

<script setup lang="ts">
import { ref, onMounted } from 'vue'
import axios from '../plugins/axios'

interface Entry {
  id: number
  at: string
  category: string
  action: string
  summary: string
  room: string | null
  start_date: string | null
  end_date: string | null
  value: string | null
  source: string | null
  actor: string | null
  success: boolean
  details: Record<string, any> | null
}

const PAGE = 100
const entries = ref<Entry[]>([])
const total = ref(0)
const category = ref('')
const stayDate = ref('')
const loaded = ref(false)
const busy = ref(false)
const error = ref('')

function when(iso: string) {
  return new Date(iso).toLocaleString(undefined, {
    day: 'numeric', month: 'short', year: 'numeric', hour: '2-digit', minute: '2-digit',
  })
}
function day(iso: string) {
  const [y, m, d] = iso.split('-').map(Number)
  return new Date(y, m - 1, d).toLocaleDateString(undefined, { day: 'numeric', month: 'short', year: 'numeric' })
}
function range(start: string | null, end: string | null) {
  if (!start) return '—'
  return !end || end === start ? day(start) : `${day(start)} – ${day(end)}`
}
function sourceText(source: string | null) {
  if (!source) return '—'
  if (source.startsWith('fast_pipeline:')) {
    const mode = source.split(':')[1]
    return mode === 'manual' ? 'Pipeline (manual run)' : `Pipeline (${mode})`
  }
  if (source.startsWith('manual:')) return 'Manual push'
  return ({ bar_update: 'BAR update', bar_holds: 'BAR holds', allotment_holds: 'Allotment holds' } as Record<string, string>)[source] || source
}

async function fetchPage(offset: number) {
  busy.value = true
  try {
    const res = await axios.get('/api/change-log', {
      params: { category: category.value || undefined, date: stayDate.value || undefined, limit: PAGE, offset },
    })
    total.value = res.data.total
    entries.value = offset ? [...entries.value, ...res.data.entries] : res.data.entries
    error.value = ''
  } catch (err: any) {
    error.value = err?.response?.data?.message || 'Could not load the change log.'
  } finally {
    busy.value = false
    loaded.value = true
  }
}
const reload = () => fetchPage(0)
const loadMore = () => fetchPage(entries.value.length)
function clearFilters() {
  category.value = ''
  stayDate.value = ''
  reload()
}

onMounted(reload)
</script>
