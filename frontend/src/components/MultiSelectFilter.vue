<template>
  <div ref="menuRef" class="relative">
    <button
      type="button"
      class="neu-input flex items-center gap-1 whitespace-nowrap px-1.5 py-0.5 text-[11px]"
      :aria-expanded="open"
      @click="open = !open"
    >
      {{ buttonLabel }}
    </button>
    <div
      v-if="open"
      class="neu-card absolute right-0 top-full z-30 mt-1 w-64 space-y-2 p-3 text-xs shadow-lg"
    >
      <input
        v-model="search"
        type="search"
        :placeholder="searchPlaceholder"
        class="neu-input w-full"
      />
      <div class="max-h-56 space-y-1 overflow-y-auto">
        <label
          v-for="opt in filtered"
          :key="opt"
          class="flex cursor-pointer items-center gap-2 rounded-lg px-2 py-1 hover:bg-slate-50"
        >
          <input type="checkbox" class="accent-slate-900" :checked="selected.has(opt)" @change="toggle(opt)" />
          {{ opt }}
        </label>
        <p v-if="!filtered.length" class="px-2 py-1.5 text-slate-500">No matches.</p>
      </div>
      <div class="flex items-center justify-between border-t border-slate-200 pt-2">
        <button type="button" class="font-semibold text-slate-500 hover:text-slate-900" :disabled="!modelValue.length" @click="$emit('update:modelValue', [])">
          Clear
        </button>
        <button type="button" class="btn-primary px-3 py-1 text-xs" @click="open = false">Done</button>
      </div>
    </div>
  </div>
</template>

<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'

const props = defineProps<{
  options: string[]
  modelValue: string[]
  allLabel: string
  countLabel: string
  searchPlaceholder: string
}>()
const emit = defineEmits<{ 'update:modelValue': [value: string[]] }>()

const open = ref(false)
const search = ref('')
const menuRef = ref<HTMLElement | null>(null)

const selected = computed(() => new Set(props.modelValue))
const filtered = computed(() => {
  const q = search.value.trim().toLowerCase()
  return q ? props.options.filter((o) => o.toLowerCase().includes(q)) : props.options
})
const buttonLabel = computed(() => {
  const n = props.modelValue.length
  if (!n) return props.allLabel
  if (n === 1) return props.modelValue[0]
  return `${n} ${props.countLabel}`
})

function toggle(opt: string) {
  emit('update:modelValue', selected.value.has(opt) ? props.modelValue.filter((v) => v !== opt) : [...props.modelValue, opt])
}

function onClickOutside(e: MouseEvent) {
  if (open.value && menuRef.value && !menuRef.value.contains(e.target as Node)) open.value = false
}
onMounted(() => document.addEventListener('mousedown', onClickOutside))
onBeforeUnmount(() => document.removeEventListener('mousedown', onClickOutside))
</script>
