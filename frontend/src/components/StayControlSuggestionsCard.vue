<template>
  <div class="neu-card p-4">
    <div class="flex items-center justify-between gap-2">
      <h2 class="flex items-center gap-1.5 text-sm font-semibold text-app-tertiary">
        <AdjustmentsHorizontalIcon class="h-4 w-4" />
        Stay control suggestions
      </h2>
      <span
        v-if="items.length"
        class="inline-flex shrink-0 items-center whitespace-nowrap rounded-full bg-app-primary px-2.5 py-1 text-[11px] font-semibold text-app-accent shadow-neu-inset-sm"
      >
        {{ items.length }} night{{ items.length === 1 ? '' : 's' }}
      </span>
    </div>
    <div class="mt-3 space-y-3 text-xs text-slate-600">
      <p class="text-slate-500">
        Suggested min stay, closed to arrival and closed to departure for the next 90 days, from PMS occupancy.
        These are suggestions only - apply them by hand in the channel manager.
      </p>
      <p v-if="error" class="font-semibold text-rose-700">{{ error }}</p>
      <ul v-else-if="items.length" class="max-h-96 space-y-1.5 overflow-y-auto">
        <li
          v-for="s in items"
          :key="`${s.date}-${s.type}`"
          class="flex items-start gap-2 rounded-lg bg-app-primary px-3 py-2 shadow-neu-inset-sm"
        >
          <span class="mt-0.5 w-12 shrink-0 rounded-full bg-amber-50 px-1.5 py-0.5 text-center text-[11px] font-semibold text-amber-700">
            {{ s.label }}
          </span>
          <div class="min-w-0">
            <p class="font-semibold text-slate-700">{{ dayLabel(s.date) }}</p>
            <p class="text-slate-500">{{ s.reason }}</p>
          </div>
        </li>
      </ul>
      <p v-else-if="loaded" class="text-slate-500">No restrictions suggested for the next 90 days.</p>
      <p v-else class="text-slate-500">Loading…</p>
      <p v-if="data && data.nightsWithoutOccupancy" class="text-slate-400">
        {{ data.nightsWithoutOccupancy }} night(s) have no PMS occupancy yet, so nothing is suggested for them.
      </p>
    </div>
  </div>
</template>

<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import axios from '../plugins/axios'
import { AdjustmentsHorizontalIcon } from '@heroicons/vue/24/outline'

const data = ref<any>(null)
const loaded = ref(false)
const error = ref('')
const items = computed(() => data.value?.suggestions || [])

function dayLabel(iso: string) {
  const [y, m, d] = iso.split('-').map(Number)
  return new Date(y, m - 1, d).toLocaleDateString(undefined, { weekday: 'short', day: 'numeric', month: 'short', year: 'numeric' })
}

onMounted(async () => {
  try {
    data.value = (await axios.get('/api/rms/stay-controls', { timeout: 30000 })).data
  } catch (err: any) {
    error.value = err?.response?.data?.message || 'Could not load stay control suggestions.'
  } finally {
    loaded.value = true
  }
})
</script>
