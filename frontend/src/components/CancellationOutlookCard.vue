<template>
  <section class="mt-10">
    <h2 class="text-xs font-medium uppercase tracking-widest text-slate-400">Cancellations</h2>
    <router-link
      to="/rms/cancellations"
      class="group neu-card mt-5 flex flex-col gap-3 p-5 transition-colors hover:border-slate-300 sm:flex-row sm:items-center sm:justify-between"
    >
      <div>
        <p class="text-sm font-semibold text-slate-900 underline">Expected cancellations, next 30 days</p>
        <p v-if="error" class="mt-0.5 text-xs text-rose-700">{{ error }}</p>
        <p v-else-if="!data" class="mt-0.5 text-xs text-slate-500">Loading…</p>
        <p v-else class="mt-0.5 text-xs leading-relaxed text-slate-500">
          About <span class="font-semibold text-slate-800">{{ fmt(data.expectedCancelledRoomNights) }}</span>
          of {{ fmt(data.onTheBooksRoomNights) }} room-nights on the books
          <template v-if="data.expectedRate != null">({{ data.expectedRate }}%)</template>
          are likely to cancel<template v-if="top">, most from {{ top.name }} ({{ fmt(top.expectedCancelledRoomNights) }})</template>.
        </p>
      </div>
      <div v-if="data && peak" class="text-xs text-slate-500 sm:text-right">
        <p>Most at risk</p>
        <p class="font-semibold text-slate-800">{{ dayLabel(peak.date) }} · {{ peak.expectedCancelledRooms }} rooms</p>
      </div>
    </router-link>
  </section>
</template>

<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import axios from '../plugins/axios'

const data = ref<any>(null)
const error = ref('')
const fmt = (v: number) => new Intl.NumberFormat('en-US', { maximumFractionDigits: 0 }).format(v)
function dayLabel(iso: string) {
  const [y, m, d] = iso.split('-').map(Number)
  return new Date(y, m - 1, d).toLocaleDateString(undefined, { weekday: 'short', day: 'numeric', month: 'short' })
}
const top = computed(() => data.value?.byChannel?.find((c: any) => c.expectedCancelledRoomNights > 0))
const peak = computed(() => {
  const nights = data.value?.byNight || []
  return nights.reduce((best: any, n: any) => (!best || n.expectedCancelledRooms > best.expectedCancelledRooms ? n : best), null)
})

onMounted(async () => {
  try {
    const res = await axios.get('/api/rms/cancellations/outlook', { params: { days: 30 }, timeout: 20000 })
    data.value = res.data
  } catch (err: any) {
    error.value = err?.response?.data?.message || 'Could not load the cancellation outlook.'
  }
})
</script>
