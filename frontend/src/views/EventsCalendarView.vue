<template>
  <div class="mx-auto w-full max-w-7xl space-y-4 p-4 sm:p-6 lg:p-8">
    <PageHeader
      title="Events Calendar"
      subtitle="Tag dates with what's happening - Nyepi, Imlek, Ramadan, Lebaran, school holidays, conferences - so pace and the forecast can explain a spike or a drop. Informational only: events never change BAR or season tiers (that's the Season calendar). Give recurring events a series (e.g. ramadan) to compare against last year's dates even when they move."
    />

    <div class="grid grid-cols-1 gap-4 xl:grid-cols-12">
      <!-- Add / edit -->
      <div v-if="canManage" class="xl:col-span-4">
        <form class="neu-card space-y-3 p-4 text-xs" @submit.prevent="save">
          <div class="flex items-center justify-between gap-2">
            <h2 class="text-sm font-semibold text-app-tertiary">{{ editingId ? 'Edit event' : 'Add event' }}</h2>
            <button v-if="editingId" type="button" class="font-semibold text-slate-500 hover:text-slate-900" @click="resetForm">Cancel</button>
          </div>
          <div>
            <label for="ev-name" class="mb-1 block font-semibold text-slate-600">Name</label>
            <input id="ev-name" v-model="form.name" required maxlength="120" class="neu-input" placeholder="e.g. Ramadan 2027" />
          </div>
          <div class="grid grid-cols-2 gap-2">
            <div>
              <label for="ev-cat" class="mb-1 block font-semibold text-slate-600">Category</label>
              <select id="ev-cat" v-model="form.category" class="neu-input">
                <option v-for="c in categories" :key="c.value" :value="c.value">{{ c.label }}</option>
              </select>
            </div>
            <div>
              <label for="ev-series" class="mb-1 block font-semibold text-slate-600">Series</label>
              <input id="ev-series" v-model="form.series" list="ev-series-list" maxlength="40" class="neu-input" placeholder="e.g. ramadan" />
              <datalist id="ev-series-list">
                <option v-for="s in knownSeries" :key="s" :value="s" />
              </datalist>
            </div>
          </div>
          <div>
            <label for="ev-markets" class="mb-1 block font-semibold text-slate-600">Markets affected (optional)</label>
            <input id="ev-markets" v-model="form.markets" class="neu-input" placeholder="e.g. AU, CN, Domestic" />
          </div>
          <DateRangeCalendar v-model:start="form.startDate" v-model:end="form.endDate" :marked="coveredDays" />
          <p :class="form.startDate ? 'font-semibold text-slate-700' : 'text-slate-500'">{{ selectionText }}</p>
          <div>
            <label for="ev-note" class="mb-1 block font-semibold text-slate-600">Note (optional)</label>
            <input id="ev-note" v-model="form.note" maxlength="500" class="neu-input" placeholder="e.g. government business stops" />
          </div>
          <div class="flex flex-wrap items-center gap-2">
            <button type="submit" class="btn-primary py-1.5 text-xs" :disabled="busy || !form.startDate">
              {{ editingId ? 'Save changes' : 'Add event' }}
            </button>
            <span v-if="formError" class="font-semibold text-rose-700">{{ formError }}</span>
          </div>
        </form>
      </div>

      <!-- List -->
      <div :class="['neu-card overflow-hidden', canManage ? 'xl:col-span-8' : 'xl:col-span-12']">
        <div class="flex flex-wrap items-center justify-between gap-2 border-b border-slate-200 p-4">
          <h2 class="text-sm font-semibold text-app-tertiary">
            Events <span class="ml-1 font-normal text-slate-500">{{ visible.length }}</span>
          </h2>
          <label class="flex items-center gap-1.5 text-xs text-slate-600">
            <input v-model="showPast" type="checkbox" class="h-3 w-3 accent-app-accent" /> Show past events
          </label>
        </div>
        <p v-if="loadError" class="p-4 text-xs font-semibold text-rose-700">{{ loadError }}</p>
        <p v-else-if="loaded && !visible.length" class="p-4 text-xs text-slate-500">
          No events yet.<template v-if="canManage"> Add one on the left.</template>
        </p>
        <div v-else class="overflow-x-auto">
          <table class="min-w-full divide-y divide-slate-200 text-xs">
            <thead class="bg-app-primary">
              <tr>
                <th class="px-4 py-2.5 text-left text-[11px] font-bold uppercase tracking-wider text-slate-500">Event</th>
                <th class="px-4 py-2.5 text-left text-[11px] font-bold uppercase tracking-wider text-slate-500">Dates</th>
                <th class="px-4 py-2.5 text-left text-[11px] font-bold uppercase tracking-wider text-slate-500">Category</th>
                <th class="px-4 py-2.5 text-left text-[11px] font-bold uppercase tracking-wider text-slate-500">Markets</th>
                <th class="px-4 py-2.5 text-left text-[11px] font-bold uppercase tracking-wider text-slate-500">Series / last year</th>
                <th v-if="canManage" class="px-4 py-2.5"><span class="sr-only">Actions</span></th>
              </tr>
            </thead>
            <tbody class="divide-y divide-slate-100">
              <tr v-for="e in visible" :key="e.id">
                <td class="px-4 py-2">
                  <span class="font-semibold">{{ e.name }}</span>
                  <span v-if="e.note" class="block text-slate-500">{{ e.note }}</span>
                </td>
                <td class="whitespace-nowrap px-4 py-2">{{ formatRange(e.startDate, e.endDate) }}</td>
                <td class="px-4 py-2">{{ categoryLabel(e.category) }}</td>
                <td class="px-4 py-2">{{ e.markets.join(', ') || '—' }}</td>
                <td class="px-4 py-2">
                  <template v-if="e.series">
                    <span class="font-semibold text-slate-700">{{ e.series }}</span>
                    <span class="block text-slate-500">{{ lastYearText(e) }}</span>
                  </template>
                  <span v-else class="text-slate-400">—</span>
                </td>
                <td v-if="canManage" class="whitespace-nowrap px-4 py-2 text-right">
                  <button type="button" class="rounded px-2 py-1 font-semibold text-slate-600 hover:bg-slate-100" @click="edit(e)">Edit</button>
                  <button type="button" class="rounded px-2 py-1 font-semibold text-rose-700 hover:bg-rose-50" :disabled="busy" @click="remove(e)">Delete</button>
                </td>
              </tr>
            </tbody>
          </table>
        </div>
      </div>
    </div>
  </div>
</template>

<script setup lang="ts">
import { ref, reactive, computed, onMounted } from 'vue'
import axios from '../plugins/axios'
import { confirmDialog } from '../composables/useDialog'
import { useAuthStore } from '../stores/auth'
import PageHeader from '../components/PageHeader.vue'
import DateRangeCalendar from '../components/DateRangeCalendar.vue'

interface CalendarEvent {
  id: number
  name: string
  startDate: string
  endDate: string
  category: string
  markets: string[]
  series: string | null
  note: string
}

const auth = useAuthStore()
const canManage = computed(() => auth.hasPermission('manage_events'))

const events = ref<CalendarEvent[]>([])
const categories = ref<{ value: string; label: string }[]>([])
const loaded = ref(false)
const loadError = ref('')
const busy = ref(false)
const formError = ref('')
const showPast = ref(false)
const editingId = ref<number | null>(null)
const emptyForm = () => ({ name: '', category: 'holiday', series: '', markets: '', note: '', startDate: '', endDate: '' })
const form = reactive(emptyForm())

function localIsoDate(d = new Date()) {
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`
}
function formatDay(iso: string) {
  const [y, m, d] = iso.split('-').map(Number)
  return new Date(y, m - 1, d).toLocaleDateString(undefined, { day: 'numeric', month: 'short', year: 'numeric' })
}
function formatRange(start: string, end: string) {
  return start === end ? formatDay(start) : `${formatDay(start)} – ${formatDay(end)}`
}
const categoryLabel = (c: string) => categories.value.find((x) => x.value === c)?.label || c

const visible = computed(() => {
  const today = localIsoDate()
  return [...events.value]
    .filter((e) => showPast.value || e.endDate >= today)
    .sort((a, b) => a.startDate.localeCompare(b.startDate))
})
const knownSeries = computed(() => [...new Set(events.value.map((e) => e.series).filter(Boolean) as string[])].sort())

function lastYearText(e: CalendarEvent) {
  const year = Number(e.startDate.slice(0, 4)) - 1
  const prev = events.value.find((x) => x.series === e.series && x.id !== e.id && Number(x.startDate.slice(0, 4)) === year)
  return prev ? `Last year: ${formatRange(prev.startDate, prev.endDate)}` : `Last year: not entered`
}

const coveredDays = computed(() => {
  const days = new Set<string>()
  for (const e of events.value) {
    if (editingId.value === e.id) continue
    const [y, m, d] = e.startDate.split('-').map(Number)
    for (let day = new Date(y, m - 1, d); localIsoDate(day) <= e.endDate; day.setDate(day.getDate() + 1)) {
      days.add(localIsoDate(day))
    }
  }
  return days
})
const selectionText = computed(() => {
  if (!form.startDate) return 'Pick the first day on the calendar'
  if (!form.endDate) return `${formatDay(form.startDate)} - pick the last day, or add as a single day`
  return formatRange(form.startDate, form.endDate)
})

const message = (err: any, fallback: string) => err?.response?.data?.message || fallback

async function load() {
  try {
    const res = await axios.get('/api/events')
    events.value = res.data.events
    categories.value = res.data.categories
    loadError.value = ''
  } catch (err: any) {
    loadError.value = message(err, 'Could not load the events calendar.')
  } finally {
    loaded.value = true
  }
}

function resetForm() {
  editingId.value = null
  Object.assign(form, emptyForm())
  formError.value = ''
}

function edit(e: CalendarEvent) {
  editingId.value = e.id
  Object.assign(form, {
    name: e.name, category: e.category, series: e.series || '', markets: e.markets.join(', '),
    note: e.note, startDate: e.startDate, endDate: e.endDate,
  })
  formError.value = ''
}

async function save() {
  busy.value = true
  formError.value = ''
  const payload = {
    name: form.name, category: form.category, series: form.series || null, markets: form.markets,
    note: form.note, startDate: form.startDate, endDate: form.endDate || form.startDate,
  }
  try {
    if (editingId.value) await axios.put(`/api/events/${editingId.value}`, payload)
    else await axios.post('/api/events', payload)
    resetForm()
    await load()
  } catch (err: any) {
    formError.value = message(err, 'Could not save the event.')
  } finally {
    busy.value = false
  }
}

async function remove(e: CalendarEvent) {
  const ok = await confirmDialog({
    tone: 'warning',
    title: 'Delete event?',
    message: 'The tag disappears from pace and the forecast. BAR and season tiers are not affected.',
    details: [
      { label: 'Event', value: e.name },
      { label: 'Dates', value: formatRange(e.startDate, e.endDate) },
    ],
    confirmText: 'Delete',
  })
  if (!ok) return
  busy.value = true
  try {
    await axios.delete(`/api/events/${e.id}`)
    if (editingId.value === e.id) resetForm()
  } catch (err: any) {
    loadError.value = message(err, 'Could not delete the event.')
  } finally {
    busy.value = false
    await load()
  }
}

onMounted(load)
</script>
