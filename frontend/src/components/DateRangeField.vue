<template>
  <div ref="rootRef" class="relative">
    <label v-if="label" class="mb-1 block font-semibold text-slate-600">{{ label }}</label>
    <button
      type="button"
      class="neu-input flex w-full items-center justify-between gap-1.5 text-left"
      :aria-expanded="open"
      @click="open = !open"
    >
      <span :class="start ? 'text-slate-800' : 'text-slate-400'">{{ buttonText }}</span>
      <CalendarDaysIcon class="h-3.5 w-3.5 shrink-0 text-slate-400" />
    </button>
    <div v-if="open" class="neu-card absolute left-0 top-full z-30 mt-1 w-72 space-y-2 p-3 shadow-lg">
      <DateRangeCalendar :start="start" :end="end" :min="min" @update:start="emit('update:start', $event)" @update:end="emit('update:end', $event)" />
      <div class="flex items-center justify-between gap-2 border-t border-slate-200 pt-2">
        <span :class="start ? 'font-semibold text-slate-700' : 'text-slate-500'">{{ selectionText }}</span>
        <div class="flex shrink-0 items-center gap-1">
          <button
            v-if="start"
            type="button"
            class="rounded-lg px-2 py-0.5 font-semibold text-slate-500 hover:bg-slate-100"
            @click="emit('update:start', ''); emit('update:end', '')"
          >
            Clear
          </button>
          <button type="button" class="btn-primary px-3 py-1" @click="open = false">Done</button>
        </div>
      </div>
    </div>
  </div>
</template>

<script setup lang="ts">
import { ref, computed, onMounted, onBeforeUnmount } from 'vue'
import { CalendarDaysIcon } from '@heroicons/vue/24/outline'
import DateRangeCalendar from './DateRangeCalendar.vue'

const props = defineProps<{
  label?: string
  start: string
  end: string
  min?: string
  placeholder?: string
}>()
const emit = defineEmits<{ (e: 'update:start', v: string): void; (e: 'update:end', v: string): void }>()

const open = ref(false)
const rootRef = ref<HTMLElement | null>(null)

function formatDay(iso: string) {
  const [y, m, d] = iso.split('-').map(Number)
  return new Date(y, m - 1, d).toLocaleDateString(undefined, { day: 'numeric', month: 'short', year: 'numeric' })
}
function formatRange(start: string, end: string) {
  return start === end ? formatDay(start) : `${formatDay(start)} – ${formatDay(end)}`
}

const buttonText = computed(() => {
  if (!props.start) return props.placeholder || 'Any dates'
  return formatRange(props.start, props.end || props.start)
})
const selectionText = computed(() => {
  if (!props.start) return 'Pick the first day on the calendar'
  if (!props.end) return `${formatDay(props.start)} - pick the last day, or Done for a single day`
  return formatRange(props.start, props.end)
})

function onClickOutside(e: MouseEvent) {
  if (open.value && rootRef.value && !rootRef.value.contains(e.target as Node)) open.value = false
}
onMounted(() => document.addEventListener('mousedown', onClickOutside))
onBeforeUnmount(() => document.removeEventListener('mousedown', onClickOutside))
</script>
