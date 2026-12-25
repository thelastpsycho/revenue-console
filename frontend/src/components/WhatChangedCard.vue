<template>
  <router-link
    to="/rms/what-changed"
    class="group neu-card mt-8 block p-5 transition-colors hover:border-slate-300"
  >
    <div class="flex items-center justify-between gap-2">
      <p class="text-xs font-medium uppercase tracking-widest text-slate-400">What changed since yesterday</p>
      <span v-if="data" class="text-xs text-slate-500">
        {{ signed(data.total.netRoomNights) }} RN · {{ idr(data.total.netRevenue) }}
      </span>
    </div>
    <p v-if="error" class="mt-2 text-xs text-rose-700">{{ error }}</p>
    <p v-else-if="!data" class="mt-2 text-xs text-slate-500">Loading…</p>
    <ul v-else class="mt-2 space-y-1 text-sm text-slate-700">
      <li v-for="line in data.summary.slice(0, 4)" :key="line">{{ line }}</li>
      <li v-if="data.summary.length > 4" class="text-xs text-slate-500 underline">
        {{ data.summary.length - 4 }} more month{{ data.summary.length - 4 === 1 ? '' : 's' }} — see details
      </li>
    </ul>
  </router-link>
</template>

<script setup lang="ts">
import { onMounted, ref } from 'vue'
import axios from '../plugins/axios'

const data = ref<any>(null)
const error = ref('')
const signed = (v: number) => (v > 0 ? `+${v.toLocaleString('en-US')}` : v.toLocaleString('en-US'))
function idr(v: number) {
  const a = Math.abs(v)
  const s = v < 0 ? '-' : '+'
  if (a >= 1e9) return `${s}IDR ${(a / 1e9).toFixed(2)}bn`
  if (a >= 1e6) return `${s}IDR ${(a / 1e6).toFixed(1)}m`
  return `${s}IDR ${a.toLocaleString('en-US')}`
}

onMounted(async () => {
  try {
    data.value = (await axios.get('/api/rms/what-changed', { params: { days: 1 }, timeout: 30000 })).data
  } catch (err: any) {
    error.value = err?.response?.data?.message || "Couldn't load what changed."
  }
})
</script>
