<template>
  <!-- Rate what-if (LEARNING ONLY) - never feeds pricing; read-only endpoints. -->
  <div class="neu-card space-y-3 overflow-hidden p-4 text-xs">
    <div class="flex flex-wrap items-center justify-between gap-2">
      <h2 class="text-sm font-semibold text-app-tertiary">Rate what-if (learning)</h2>
      <select v-model="roomType" class="neu-input" @change="load">
        <option value="">Both rooms</option>
        <option value="Deluxe Room">Deluxe</option>
        <option value="Premiere Room">Premiere</option>
      </select>
    </div>

    <div class="rounded-lg border-2 border-amber-400 bg-amber-50 px-3 py-2 text-sm font-bold text-amber-800" role="note">
      Learning — don't use for decisions yet
      <span class="block text-xs font-normal text-amber-700">
        This only watches how pickup reacts after BAR changes. It needs roughly 3–4 months of changes
        (and at first covers one season only) before any number here can be trusted. It never changes prices.
      </span>
    </div>

    <RmsSkeleton v-if="loading" variant="table" :count="2" :columns="5" />
    <template v-else-if="data">
      <div class="flex flex-wrap gap-4 text-slate-600">
        <span><strong class="text-slate-900">{{ data.changesSeen }}</strong> rate changes seen</span>
        <span><strong class="text-slate-900">{{ data.changesUsable }}</strong> measured against control nights</span>
        <span>Learning since <strong class="text-slate-900">{{ data.learningSince || 'not started yet' }}</strong></span>
        <span v-if="data.lastCaptureError" class="text-rose-700">Last capture failed: {{ data.lastCaptureError }}</span>
      </div>
      <p class="text-slate-500">{{ data.method }}</p>

      <table class="min-w-full divide-y divide-slate-200">
        <thead>
          <tr>
            <th v-for="h in headers" :key="h" class="py-1.5 text-left text-[11px] font-bold uppercase tracking-wider text-slate-500">{{ h }}</th>
          </tr>
        </thead>
        <tbody class="divide-y divide-slate-100">
          <tr v-for="c in data.table" :key="c.season + c.leadGroup">
            <td class="py-1.5 font-semibold">{{ c.season }}</td>
            <td class="py-1.5">{{ c.leadGroup }}</td>
            <td class="py-1.5">{{ c.changes }} / {{ c.needed }}</td>
            <td class="py-1.5">{{ c.enoughData ? fmt(c.roomsPerCheaperStep) : '—' }}</td>
            <td class="py-1.5">{{ c.enoughData && c.pctPerCheaperStep != null ? `${fmt(c.pctPerCheaperStep)}%` : '—' }}</td>
            <td class="py-1.5">
              <span v-if="c.enoughData" class="font-semibold text-emerald-700">Enough data (still learning)</span>
              <span v-else class="text-slate-400">Not enough data yet</span>
            </td>
          </tr>
        </tbody>
      </table>

      <div class="flex flex-wrap items-end gap-2 border-t border-slate-200 pt-3">
        <select v-model="form.roomType" class="neu-input">
          <option value="Deluxe Room">Deluxe</option>
          <option value="Premiere Room">Premiere</option>
        </select>
        <input v-model="form.start" type="date" class="neu-input" aria-label="From" />
        <input v-model="form.end" type="date" class="neu-input" aria-label="To" />
        <select v-model="form.targetBar" class="neu-input" aria-label="Target BAR">
          <option v-for="n in [2, 3, 4, 5, 6, 7, 8, 9, 10]" :key="n" :value="`BAR${n}`">BAR{{ n }}</option>
        </select>
        <button type="button" class="btn-primary py-1.5 text-xs" :disabled="whatIfBusy" @click="runWhatIf">
          What if?
        </button>
      </div>
      <p v-if="whatIfError" class="text-rose-700">{{ whatIfError }}</p>
      <div v-if="whatIf" class="space-y-1">
        <p v-if="whatIf.estimatedExtraRoomNights7d != null" class="text-slate-700">
          Learning estimate: about <strong>{{ fmt(whatIf.estimatedExtraRoomNights7d) }}</strong> room-nights
          difference in 7-day pickup across {{ whatIf.nightsAnswered }} of {{ whatIf.nights.length }} nights.
          <span class="font-semibold text-amber-700">Not for decisions.</span>
        </p>
        <p v-else class="text-slate-500">{{ whatIf.message }}</p>
        <ul class="max-h-48 overflow-y-auto text-slate-500">
          <li v-for="n in whatIf.nights" :key="n.date">
            {{ n.date }} · {{ n.season }} · {{ n.leadGroup }} · {{ n.currentBar || '—' }} → {{ n.targetBar }}:
            <template v-if="n.estimate != null">{{ fmt(n.estimate) }} room-nights</template>
            <template v-else>{{ n.reason }}</template>
          </li>
        </ul>
      </div>
    </template>
    <p v-else-if="error" class="text-rose-700">{{ error }}</p>
  </div>
</template>

<script setup lang="ts">
import { ref, reactive, onMounted } from 'vue'
import axios from '../plugins/axios'
import RmsSkeleton from './RmsSkeleton.vue'

interface Cell {
  season: string
  leadGroup: string
  changes: number
  needed: number
  enoughData: boolean
  roomsPerCheaperStep: number | null
  pctPerCheaperStep: number | null
}
interface Status {
  changesSeen: number
  changesUsable: number
  learningSince: string | null
  lastCaptureError: string | null
  method: string
  table: Cell[]
}
interface Night {
  date: string
  season: string
  leadGroup: string
  currentBar: string | null
  targetBar: string
  estimate: number | null
  reason?: string
}
interface WhatIf {
  nights: Night[]
  nightsAnswered: number
  estimatedExtraRoomNights7d: number | null
  message: string | null
}

const headers = ['Season', 'Lead time', 'Changes', 'Rooms / cheaper step', '% / cheaper step', 'Status']

function iso(d: Date) {
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`
}

const roomType = ref('')
const loading = ref(false)
const error = ref('')
const data = ref<Status | null>(null)
const form = reactive({
  roomType: 'Deluxe Room',
  start: iso(new Date(Date.now() + 14 * 86400000)),
  end: iso(new Date(Date.now() + 20 * 86400000)),
  targetBar: 'BAR7',
})
const whatIf = ref<WhatIf | null>(null)
const whatIfBusy = ref(false)
const whatIfError = ref('')

function fmt(v: number | null | undefined) {
  return v == null ? '—' : (Math.round(v * 10) / 10).toLocaleString()
}

async function load() {
  loading.value = true
  error.value = ''
  try {
    const { data: res } = await axios.get('/api/forecast-beta/rate-elasticity', {
      params: roomType.value ? { roomType: roomType.value } : {},
    })
    data.value = res
  } catch (e: any) {
    error.value = e?.response?.data?.message || 'Could not load the rate what-if learning data.'
  } finally {
    loading.value = false
  }
}

async function runWhatIf() {
  whatIfBusy.value = true
  whatIfError.value = ''
  whatIf.value = null
  try {
    const { data: res } = await axios.get('/api/forecast-beta/rate-elasticity/what-if', { params: { ...form } })
    whatIf.value = res
  } catch (e: any) {
    whatIfError.value = e?.response?.data?.message || 'What-if failed.'
  } finally {
    whatIfBusy.value = false
  }
}

onMounted(load)
</script>
