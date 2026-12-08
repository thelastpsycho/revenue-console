<template>
  <div class="mx-auto w-full max-w-7xl space-y-4 p-4 sm:p-6 lg:p-8">
    <div class="flex flex-wrap items-center justify-between gap-4">
      <PageHeader
        title="Promotions"
        subtitle="OTA promotions based on BAR rate - record the channel, discount % and room type for each promotion; Commission % comes from the channel, and Final Rate / Net to Hotel are computed from the room type's current BAR rate. Record-keeping only, no effect on the yield engine or BAR pushes."
      />
      <div class="flex max-w-full gap-1.5 overflow-x-auto rounded-xl bg-app-primary p-1.5 shadow-neu-inset-sm">
        <button
          v-for="tab in tabs"
          :key="tab.id"
          type="button"
          @click="activeTab = tab.id"
          :class="[
            activeTab === tab.id
              ? 'bg-app-primary text-app-accent shadow-neu-sm'
              : 'text-slate-500 hover:text-app-tertiary',
            'flex items-center whitespace-nowrap rounded-lg px-3 py-1.5 text-xs font-semibold transition-all duration-200 cursor-pointer'
          ]"
        >
          {{ tab.name }}
        </button>
      </div>
    </div>

    <!-- Promotions tab -->
    <div v-if="activeTab === 'promotions'" class="space-y-3">
      <div class="flex flex-wrap items-center gap-2">
        <label for="bar-level" class="text-xs font-semibold text-slate-600">BAR level</label>
        <select id="bar-level" v-model="selectedBarLevel" class="neu-input w-auto px-2 py-1 text-xs">
          <option value="">Current</option>
          <option v-for="level in barLevels" :key="level" :value="level">{{ level }}</option>
        </select>
      </div>
      <div v-if="selectedBarLevel" class="rounded-lg bg-amber-50 px-3 py-2 text-xs font-semibold text-amber-800">
        Simulating {{ selectedBarLevel }} for every room type - these rates are a what-if preview, not what's actually live.
      </div>

    <div class="grid grid-cols-1 gap-4 xl:grid-cols-12">
      <!-- Add / edit promotion -->
      <div v-if="canManage && formExpanded" class="xl:col-span-4">
        <form class="neu-card space-y-3 p-4 text-xs" @submit.prevent="save">
          <div class="flex items-center justify-between gap-2">
            <h2 class="text-sm font-semibold text-app-tertiary">{{ editingId ? 'Edit promotion' : 'Add promotion' }}</h2>
            <div class="flex items-center gap-2">
              <button v-if="editingId" type="button" class="font-semibold text-slate-500 hover:text-slate-900" @click="resetForm">Cancel</button>
              <button type="button" class="rounded px-1 text-slate-500 hover:bg-slate-100" title="Collapse" @click="formExpanded = false">◂</button>
            </div>
          </div>
          <div>
            <label v-if="editingId" for="promo-channel" class="mb-1 block font-semibold text-slate-600">Channel</label>
            <select v-if="editingId" id="promo-channel" v-model="editChannelSingle" required class="neu-input">
              <option value="" disabled>Select a channel</option>
              <option v-for="c in channels" :key="c.channel" :value="c.channel">{{ c.channel }} ({{ c.commissionPct }}%)</option>
            </select>
            <template v-else>
              <div class="mb-1 flex items-center justify-between">
                <label class="block font-semibold text-slate-600">Channels</label>
                <div class="flex gap-2">
                  <button type="button" class="font-semibold text-indigo-600 hover:text-indigo-800" @click="form.channels = channels.map((c) => c.channel)">All</button>
                  <button type="button" class="font-semibold text-slate-500 hover:text-slate-900" @click="form.channels = []">Clear</button>
                </div>
              </div>
              <div class="max-h-32 space-y-1 overflow-y-auto rounded-lg border border-slate-200 p-2">
                <label v-for="c in channels" :key="c.channel" class="flex items-center gap-2 rounded px-1 py-0.5 hover:bg-slate-50">
                  <input type="checkbox" :value="c.channel" v-model="form.channels" class="rounded" />
                  <span>{{ c.channel }} ({{ c.commissionPct }}%)</span>
                </label>
              </div>
            </template>
          </div>
          <div>
            <label for="promo-name" class="mb-1 block font-semibold text-slate-600">Promotion name</label>
            <input id="promo-name" v-model="form.promotionName" required maxlength="200" class="neu-input" placeholder="e.g. Mobile Rate" />
          </div>
          <div>
            <label v-if="editingId" for="promo-room-type" class="mb-1 block font-semibold text-slate-600">Room type</label>
            <select v-if="editingId" id="promo-room-type" v-model="editRoomTypeSingle" required class="neu-input">
              <option value="" disabled>Select a room type</option>
              <option v-for="rt in roomTypes" :key="rt" :value="rt">{{ rt }}</option>
            </select>
            <template v-else>
              <div class="mb-1 flex items-center justify-between">
                <label class="block font-semibold text-slate-600">Room types</label>
                <div class="flex gap-2">
                  <button type="button" class="font-semibold text-indigo-600 hover:text-indigo-800" @click="form.roomTypes = [...roomTypes]">All</button>
                  <button type="button" class="font-semibold text-slate-500 hover:text-slate-900" @click="form.roomTypes = []">Clear</button>
                </div>
              </div>
              <div class="max-h-40 space-y-1 overflow-y-auto rounded-lg border border-slate-200 p-2">
                <label v-for="rt in roomTypes" :key="rt" class="flex items-center gap-2 rounded px-1 py-0.5 hover:bg-slate-50">
                  <input type="checkbox" :value="rt" v-model="form.roomTypes" class="rounded" />
                  <span>{{ rt }}</span>
                </label>
              </div>
            </template>
          </div>
          <div>
            <label for="promo-discount" class="mb-1 block font-semibold text-slate-600">Discount %</label>
            <input id="promo-discount" v-model.number="form.discountPct" type="number" min="0" max="100" step="0.1" required class="neu-input" />
          </div>
          <div class="grid grid-cols-2 gap-2">
            <DateRangeField
              label="Stay period"
              v-model:start="form.stayStartDate"
              v-model:end="form.stayEndDate"
              placeholder="Any stay dates"
            />
            <DateRangeField
              label="Book period"
              v-model:start="form.bookStartDate"
              v-model:end="form.bookEndDate"
              placeholder="Any booking dates"
            />
          </div>
          <div>
            <label for="promo-note" class="mb-1 block font-semibold text-slate-600">Note (optional)</label>
            <input id="promo-note" v-model="form.note" maxlength="200" class="neu-input" placeholder="e.g. Needs manager approval" />
          </div>
          <button
            v-if="!form.additionalDiscountEnabled"
            type="button"
            class="font-semibold text-indigo-600 hover:text-indigo-800"
            @click="form.additionalDiscountEnabled = true"
          >
            + Add more discount
          </button>
          <div v-else class="space-y-2 rounded-lg border border-slate-200 p-2">
            <div class="flex items-center justify-between">
              <label for="promo-additional-discount" class="font-semibold text-slate-600">Additional discount %</label>
              <button
                type="button"
                class="font-semibold text-slate-500 hover:text-slate-900"
                @click="form.additionalDiscountEnabled = false; form.additionalDiscountPct = null"
              >
                Remove
              </button>
            </div>
            <input
              id="promo-additional-discount"
              v-model.number="form.additionalDiscountPct"
              type="number" min="0" max="100" step="0.1"
              class="neu-input"
            />
            <div class="flex gap-1 rounded-lg bg-app-secondary p-1">
              <button
                type="button"
                @click="form.combineMode = 'accumulative'"
                :class="[
                  form.combineMode === 'accumulative' ? 'bg-app-primary text-app-accent shadow-neu-sm' : 'text-slate-500 hover:text-app-tertiary',
                  'flex-1 rounded-md px-1.5 py-1 text-[11px] font-semibold transition-all duration-200 cursor-pointer'
                ]"
              >
                Accum.
              </button>
              <button
                type="button"
                @click="form.combineMode = 'stack'"
                :class="[
                  form.combineMode === 'stack' ? 'bg-app-primary text-app-accent shadow-neu-sm' : 'text-slate-500 hover:text-app-tertiary',
                  'flex-1 rounded-md px-1.5 py-1 text-[11px] font-semibold transition-all duration-200 cursor-pointer'
                ]"
              >
                Stack
              </button>
            </div>
            <p class="text-slate-500">
              Total discount: <span class="font-semibold text-slate-800">{{ combinedDiscountPreview }}%</span>
              <span class="text-slate-400">
                ({{ form.combineMode === 'accumulative'
                  ? `${form.discountPct || 0}% then ${form.additionalDiscountPct || 0}% compounded`
                  : `${form.discountPct || 0}% + ${form.additionalDiscountPct || 0}% added directly` }})
              </span>
            </p>
          </div>
          <div class="flex flex-wrap items-center gap-2">
            <button type="submit" class="btn-primary py-1.5 text-xs" :disabled="busy || !form.channels.length || !form.roomTypes.length">
              {{ editingId ? 'Save changes' : addButtonLabel }}
            </button>
            <span v-if="formError" class="font-semibold text-rose-700">{{ formError }}</span>
          </div>
        </form>
      </div>
      <div v-else-if="canManage" class="xl:col-span-1">
        <button
          type="button"
          class="neu-card flex w-full items-center justify-center gap-1 p-2 text-xs font-semibold text-slate-600 hover:text-app-tertiary"
          title="Add promotion"
          @click="formExpanded = true"
        >
          ▸ Add
        </button>
      </div>

      <!-- List -->
      <div class="neu-card overflow-hidden" :class="listColSpanClass">
        <div class="flex flex-wrap items-center justify-between gap-2 border-b border-slate-200 p-4">
          <h2 class="text-sm font-semibold text-app-tertiary">
            Promotions
            <span class="ml-1 font-normal text-slate-500">{{ filteredPromotions.length }}</span>
          </h2>
          <div class="flex flex-wrap items-center gap-1.5">
            <template v-if="canManage && selectedIds.size">
              <span class="text-[11px] font-semibold text-slate-600">{{ selectedIds.size }} selected</span>
              <button type="button" class="rounded px-2 py-1 text-[11px] font-semibold text-rose-700 hover:bg-rose-50" :disabled="busy" @click="bulkRemove">
                Delete selected
              </button>
              <span class="h-4 w-px bg-slate-200"></span>
            </template>
            <input
              v-model="searchQuery"
              type="search"
              placeholder="Search promotion..."
              class="neu-input w-36 px-1.5 py-0.5 text-[11px]"
            />
            <MultiSelectFilter
              v-model="filterChannels"
              :options="channels.map((c) => c.channel)"
              all-label="All channels"
              count-label="channels"
              search-placeholder="Search channels..."
            />
            <MultiSelectFilter
              v-model="filterPromotionNames"
              :options="promotionNameOptions"
              all-label="All promotions"
              count-label="promotions"
              search-placeholder="Search promotion names..."
            />
            <MultiSelectFilter
              v-model="filterRoomTypes"
              :options="roomTypes"
              all-label="All room types"
              count-label="room types"
              search-placeholder="Search room types..."
            />
          </div>
        </div>
        <p v-if="loadError" class="p-4 text-xs font-semibold text-rose-700">{{ loadError }}</p>
        <p v-else-if="loaded && !items.length" class="p-4 text-xs text-slate-500">
          No promotions yet. Add one on the left.
        </p>
        <p v-else-if="!filteredPromotions.length" class="p-4 text-xs text-slate-500">
          No promotions match these filters.
        </p>
        <div v-else class="overflow-x-auto">
          <table class="min-w-full divide-y divide-slate-200 text-xs">
            <thead class="bg-app-primary">
              <tr>
                <th v-if="canManage" class="px-2 py-2.5">
                  <input type="checkbox" :checked="allSelected" @change="toggleSelectAll" />
                </th>
                <th class="px-4 py-2.5 text-left text-[11px] font-bold uppercase tracking-wider text-slate-500">Channel</th>
                <th class="px-4 py-2.5 text-left text-[11px] font-bold uppercase tracking-wider text-slate-500">Promotion</th>
                <th class="px-4 py-2.5 text-left text-[11px] font-bold uppercase tracking-wider text-slate-500">Room type</th>
                <th class="px-4 py-2.5 text-left text-[11px] font-bold uppercase tracking-wider text-slate-500">Stay period</th>
                <th class="px-4 py-2.5 text-left text-[11px] font-bold uppercase tracking-wider text-slate-500">Book period</th>
                <th class="px-4 py-2.5 text-right text-[11px] font-bold uppercase tracking-wider text-slate-500">BAR rate</th>
                <th class="px-4 py-2.5 text-right text-[11px] font-bold uppercase tracking-wider text-slate-500">Discount %</th>
                <th class="px-4 py-2.5 text-right text-[11px] font-bold uppercase tracking-wider text-slate-500">Final rate</th>
                <th class="px-4 py-2.5 text-right text-[11px] font-bold uppercase tracking-wider text-slate-500">Commission %</th>
                <th class="px-4 py-2.5 text-right text-[11px] font-bold uppercase tracking-wider text-slate-500">Net to hotel</th>
                <th v-if="canManage" class="px-4 py-2.5"><span class="sr-only">Actions</span></th>
              </tr>
            </thead>
            <tbody class="divide-y divide-slate-100">
              <tr v-for="p in filteredPromotions" :key="p.id">
                <td v-if="canManage" class="px-2 py-2">
                  <input type="checkbox" :checked="selectedIds.has(p.id)" @change="toggleSelected(p.id)" />
                </td>
                <td class="px-4 py-2 font-semibold">{{ p.channel }}</td>
                <td class="px-4 py-2">
                  {{ p.promotionName }}
                  <p v-if="p.note" class="max-w-[16rem] truncate font-normal text-slate-400" :title="p.note">{{ p.note }}</p>
                </td>
                <td class="whitespace-nowrap px-4 py-2">{{ p.roomType }}</td>
                <td class="whitespace-nowrap px-4 py-2 text-slate-600">{{ formatPeriod(p.stayStartDate, p.stayEndDate) }}</td>
                <td class="whitespace-nowrap px-4 py-2 text-slate-600">{{ formatPeriod(p.bookStartDate, p.bookEndDate) }}</td>
                <td class="whitespace-nowrap px-4 py-2 text-right">{{ formatCurrency(p.barRate) }}</td>
                <td class="whitespace-nowrap px-4 py-2 text-right">
                  <div v-if="p.additionalDiscountPct" class="flex items-center justify-end gap-1">
                    <span class="text-slate-400">{{ p.discountPct }}{{ p.combineMode === 'stack' ? ' + ' : ' → ' }}{{ p.additionalDiscountPct }} =</span>
                    <span class="font-semibold">{{ formatPct(p.effectiveDiscountPct) }}</span>
                    <span
                      class="rounded-full px-1.5 py-0.5 text-[9px] font-bold uppercase"
                      :class="p.combineMode === 'stack' ? 'bg-amber-100 text-amber-700' : 'bg-indigo-100 text-indigo-700'"
                    >
                      {{ p.combineMode === 'stack' ? 'Stack' : 'Accum' }}
                    </span>
                  </div>
                  <template v-else>{{ formatPct(p.effectiveDiscountPct) }}</template>
                </td>
                <td class="whitespace-nowrap px-4 py-2 text-right">{{ formatCurrency(p.finalRate) }}</td>
                <td class="whitespace-nowrap px-4 py-2 text-right">{{ p.commissionPct === null ? '—' : formatPct(p.commissionPct) }}</td>
                <td class="whitespace-nowrap px-4 py-2 text-right font-semibold">{{ formatCurrency(p.netToHotel) }}</td>
                <td v-if="canManage" class="whitespace-nowrap px-4 py-2 text-right">
                  <button type="button" class="rounded px-2 py-1 font-semibold text-slate-600 hover:bg-slate-100" @click="edit(p)">Edit</button>
                  <button type="button" class="rounded px-2 py-1 font-semibold text-rose-700 hover:bg-rose-50" :disabled="busy" @click="remove(p)">Delete</button>
                </td>
              </tr>
            </tbody>
          </table>
        </div>
      </div>
    </div>
    </div>

    <!-- Channels tab -->
    <div v-else class="grid grid-cols-1 gap-4 xl:grid-cols-12">
      <div v-if="canManage" class="xl:col-span-4">
        <form class="neu-card space-y-3 p-4 text-xs" @submit.prevent="saveChannel">
          <div class="flex items-center justify-between gap-2">
            <h2 class="text-sm font-semibold text-app-tertiary">{{ editingChannelId ? 'Edit channel' : 'Add channel' }}</h2>
            <button v-if="editingChannelId" type="button" class="font-semibold text-slate-500 hover:text-slate-900" @click="resetChannelForm">Cancel</button>
          </div>
          <div>
            <label for="ch-name" class="mb-1 block font-semibold text-slate-600">Channel</label>
            <input id="ch-name" v-model="channelForm.channel" required maxlength="200" class="neu-input" placeholder="e.g. Agoda" />
          </div>
          <div>
            <label for="ch-pct" class="mb-1 block font-semibold text-slate-600">Commission %</label>
            <input id="ch-pct" v-model.number="channelForm.commissionPct" type="number" min="0" max="100" step="0.1" required class="neu-input" />
          </div>
          <div class="flex flex-wrap items-center gap-2">
            <button type="submit" class="btn-primary py-1.5 text-xs" :disabled="channelBusy">{{ editingChannelId ? 'Save changes' : 'Add channel' }}</button>
            <span v-if="channelFormError" class="font-semibold text-rose-700">{{ channelFormError }}</span>
          </div>
        </form>
      </div>

      <div class="neu-card overflow-hidden" :class="canManage ? 'xl:col-span-8' : 'xl:col-span-12'">
        <div class="flex flex-wrap items-center justify-between gap-2 border-b border-slate-200 p-4">
          <h2 class="text-sm font-semibold text-app-tertiary">
            Channels
            <span class="ml-1 font-normal text-slate-500">{{ channels.length }}</span>
          </h2>
        </div>
        <div class="overflow-x-auto">
          <table class="min-w-full divide-y divide-slate-200 text-xs">
            <thead class="bg-app-primary">
              <tr>
                <th class="px-4 py-2.5 text-left text-[11px] font-bold uppercase tracking-wider text-slate-500">Channel</th>
                <th class="px-4 py-2.5 text-right text-[11px] font-bold uppercase tracking-wider text-slate-500">Commission %</th>
                <th v-if="canManage" class="px-4 py-2.5"><span class="sr-only">Actions</span></th>
              </tr>
            </thead>
            <tbody class="divide-y divide-slate-100">
              <tr v-for="c in channels" :key="c.channel">
                <td class="px-4 py-2 font-semibold">{{ c.channel }}</td>
                <td class="px-4 py-2 text-right">{{ formatPct(c.commissionPct) }}</td>
                <td v-if="canManage" class="whitespace-nowrap px-4 py-2 text-right">
                  <button type="button" class="rounded px-2 py-1 font-semibold text-slate-600 hover:bg-slate-100" @click="editChannel(c)">Edit</button>
                  <button type="button" class="rounded px-2 py-1 font-semibold text-rose-700 hover:bg-rose-50" :disabled="channelBusy" @click="removeChannel(c)">Delete</button>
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
import { ref, reactive, computed, onMounted, watch } from 'vue'
import axios from '../plugins/axios'
import { confirmDialog } from '../composables/useDialog'
import PageHeader from '../components/PageHeader.vue'
import MultiSelectFilter from '../components/MultiSelectFilter.vue'
import DateRangeField from '../components/DateRangeField.vue'
import { useAuthStore } from '../stores/auth'

const authStore = useAuthStore()
const canManage = computed(() => authStore.hasPermission('manage_promotions'))

type CombineMode = 'accumulative' | 'stack'
interface Promotion {
  id: number
  channel: string
  promotionName: string
  roomType: string
  barRate: number | null
  discountPct: number
  additionalDiscountPct: number | null
  combineMode: CombineMode
  effectiveDiscountPct: number
  finalRate: number | null
  commissionPct: number | null
  netToHotel: number | null
  stayStartDate: string | null
  stayEndDate: string | null
  bookStartDate: string | null
  bookEndDate: string | null
  note: string | null
}
interface Channel {
  channel: string
  commissionPct: number
}

const tabs = [
  { id: 'promotions', name: 'Promotions' },
  { id: 'channels', name: 'Channels' },
] as const
const activeTab = ref<'promotions' | 'channels'>('promotions')
const formExpanded = ref(false)

const items = ref<Promotion[]>([])
const channels = ref<Channel[]>([])
const roomTypes = ref<string[]>([])
const barLevels = ref<string[]>([])
const selectedBarLevel = ref('')
const loaded = ref(false)
const loadError = ref('')
const busy = ref(false)
const formError = ref('')
const editingId = ref<number | null>(null)
const form = reactive<{
  channels: string[]
  promotionName: string
  roomTypes: string[]
  discountPct: number | null
  additionalDiscountEnabled: boolean
  additionalDiscountPct: number | null
  combineMode: CombineMode
  stayStartDate: string
  stayEndDate: string
  bookStartDate: string
  bookEndDate: string
  note: string
}>({
  channels: [], promotionName: '', roomTypes: [], discountPct: null,
  additionalDiscountEnabled: false, additionalDiscountPct: null, combineMode: 'accumulative',
  stayStartDate: '', stayEndDate: '', bookStartDate: '', bookEndDate: '', note: '',
})
const combinedDiscountPreview = computed(() => {
  const d1 = (form.discountPct || 0) / 100
  if (!form.additionalDiscountEnabled || !form.additionalDiscountPct) return (d1 * 100).toFixed(1)
  const d2 = form.additionalDiscountPct / 100
  const total = form.combineMode === 'stack' ? d1 + d2 : 1 - (1 - d1) * (1 - d2)
  return (total * 100).toFixed(1)
})
const editChannelSingle = computed({
  get: () => form.channels[0] || '',
  set: (v: string) => { form.channels = v ? [v] : [] },
})
const editRoomTypeSingle = computed({
  get: () => form.roomTypes[0] || '',
  set: (v: string) => { form.roomTypes = v ? [v] : [] },
})
const addButtonLabel = computed(() => {
  const n = form.channels.length * form.roomTypes.length
  return n > 1 ? `Add ${n} promotions` : 'Add promotion'
})
const listColSpanClass = computed(() => {
  if (!canManage.value) return 'xl:col-span-12'
  return formExpanded.value ? 'xl:col-span-8' : 'xl:col-span-11'
})

const channelBusy = ref(false)
const channelFormError = ref('')
const editingChannelId = ref<string | null>(null)
const channelForm = reactive<{ channel: string; commissionPct: number | null }>({ channel: '', commissionPct: null })

function formatCurrency(value: number | null) {
  if (value === null || value === undefined) return '—'
  return value.toLocaleString(undefined, { maximumFractionDigits: 0 })
}
function formatPct(value: number) {
  return `${value}%`
}
function formatDay(iso: string) {
  const [y, m, d] = iso.split('-').map(Number)
  return new Date(y, m - 1, d).toLocaleDateString(undefined, { day: 'numeric', month: 'short', year: 'numeric' })
}
function formatPeriod(start: string | null, end: string | null) {
  if (!start || !end) return 'Any'
  return start === end ? formatDay(start) : `${formatDay(start)} – ${formatDay(end)}`
}

const filterChannels = ref<string[]>([])
const filterRoomTypes = ref<string[]>([])
const filterPromotionNames = ref<string[]>([])
const searchQuery = ref('')
const promotionNameOptions = computed(() => [...new Set(items.value.map((p) => p.promotionName))].sort())
const filteredPromotions = computed(() => {
  const query = searchQuery.value.trim().toLowerCase()
  return items.value.filter(
    (p) =>
      (!filterChannels.value.length || filterChannels.value.includes(p.channel)) &&
      (!filterRoomTypes.value.length || filterRoomTypes.value.includes(p.roomType)) &&
      (!filterPromotionNames.value.length || filterPromotionNames.value.includes(p.promotionName)) &&
      (!query || p.promotionName.toLowerCase().includes(query) || p.channel.toLowerCase().includes(query))
  )
})

const selectedIds = ref<Set<number>>(new Set())
const allSelected = computed(() =>
  filteredPromotions.value.length > 0 && filteredPromotions.value.every((p) => selectedIds.value.has(p.id))
)
function toggleSelected(id: number) {
  const next = new Set(selectedIds.value)
  if (next.has(id)) next.delete(id)
  else next.add(id)
  selectedIds.value = next
}
function toggleSelectAll() {
  if (allSelected.value) {
    selectedIds.value = new Set()
  } else {
    selectedIds.value = new Set(filteredPromotions.value.map((p) => p.id))
  }
}

async function bulkRemove() {
  const ids = [...selectedIds.value]
  const ok = await confirmDialog({
    tone: 'warning',
    title: `Delete ${ids.length} promotion${ids.length === 1 ? '' : 's'}?`,
    message: 'This removes the selected promotion records. It does not affect any live rates.',
    confirmText: 'Delete',
  })
  if (!ok) return
  busy.value = true
  try {
    await axios.post('/api/promotions/bulk-delete', { ids })
    selectedIds.value = new Set()
  } catch (err: any) {
    loadError.value = message(err, 'Could not delete the selected promotions.')
  } finally {
    busy.value = false
    await load()
  }
}

const message = (err: any, fallback: string) => err?.response?.data?.message || fallback

async function load() {
  try {
    const res = await axios.get('/api/promotions', { params: selectedBarLevel.value ? { barLevel: selectedBarLevel.value } : {} })
    items.value = res.data.promotions
    roomTypes.value = res.data.roomTypes
    channels.value = res.data.channels
    barLevels.value = res.data.barLevels
    loadError.value = ''
  } catch (err: any) {
    loadError.value = message(err, 'Could not load promotions.')
  } finally {
    loaded.value = true
  }
}

watch(selectedBarLevel, load)

function resetForm() {
  editingId.value = null
  Object.assign(form, {
    channels: [], promotionName: '', roomTypes: [], discountPct: null,
    additionalDiscountEnabled: false, additionalDiscountPct: null, combineMode: 'accumulative',
    stayStartDate: '', stayEndDate: '', bookStartDate: '', bookEndDate: '', note: '',
  })
  formError.value = ''
}

function edit(promo: Promotion) {
  editingId.value = promo.id
  formExpanded.value = true
  Object.assign(form, {
    channels: [promo.channel], promotionName: promo.promotionName,
    roomTypes: [promo.roomType], discountPct: promo.discountPct,
    additionalDiscountEnabled: promo.additionalDiscountPct !== null,
    additionalDiscountPct: promo.additionalDiscountPct, combineMode: promo.combineMode,
    stayStartDate: promo.stayStartDate || '', stayEndDate: promo.stayEndDate || '',
    bookStartDate: promo.bookStartDate || '', bookEndDate: promo.bookEndDate || '',
    note: promo.note || '',
  })
  formError.value = ''
}

async function save() {
  busy.value = true
  formError.value = ''
  const extraFields = {
    discountPct: form.discountPct,
    additionalDiscountPct: form.additionalDiscountEnabled ? form.additionalDiscountPct : null,
    combineMode: form.combineMode,
    stayStartDate: form.stayStartDate || null,
    stayEndDate: form.stayEndDate || null,
    bookStartDate: form.bookStartDate || null,
    bookEndDate: form.bookEndDate || null,
    note: form.note || null,
  }
  try {
    if (editingId.value) {
      await axios.put(`/api/promotions/${editingId.value}`, {
        channel: form.channels[0],
        promotionName: form.promotionName,
        roomType: form.roomTypes[0],
        ...extraFields,
      })
    } else {
      for (const channel of form.channels) {
        for (const roomType of form.roomTypes) {
          await axios.post('/api/promotions', { channel, promotionName: form.promotionName, roomType, ...extraFields })
        }
      }
    }
    resetForm()
    await load()
  } catch (err: any) {
    formError.value = message(err, 'Could not save the promotion.')
  } finally {
    busy.value = false
  }
}

async function remove(promo: Promotion) {
  const ok = await confirmDialog({
    tone: 'warning',
    title: 'Delete promotion?',
    message: 'This removes the promotion record. It does not affect any live rates.',
    details: [
      { label: 'Channel', value: promo.channel },
      { label: 'Promotion', value: promo.promotionName },
      { label: 'Room type', value: promo.roomType },
    ],
    confirmText: 'Delete',
  })
  if (!ok) return
  busy.value = true
  try {
    await axios.delete(`/api/promotions/${promo.id}`)
    if (editingId.value === promo.id) resetForm()
  } catch (err: any) {
    loadError.value = message(err, 'Could not delete the promotion.')
  } finally {
    busy.value = false
    await load()
  }
}

function resetChannelForm() {
  editingChannelId.value = null
  Object.assign(channelForm, { channel: '', commissionPct: null })
  channelFormError.value = ''
}

function editChannel(c: Channel) {
  editingChannelId.value = c.channel
  Object.assign(channelForm, { channel: c.channel, commissionPct: c.commissionPct })
  channelFormError.value = ''
}

async function saveChannel() {
  channelBusy.value = true
  channelFormError.value = ''
  const payload = { channel: channelForm.channel, commissionPct: channelForm.commissionPct }
  try {
    if (editingChannelId.value) await axios.put(`/api/promotions/channels/${encodeURIComponent(editingChannelId.value)}`, payload)
    else await axios.post('/api/promotions/channels', payload)
    resetChannelForm()
    await load()
  } catch (err: any) {
    channelFormError.value = message(err, 'Could not save the channel.')
  } finally {
    channelBusy.value = false
  }
}

async function removeChannel(c: Channel) {
  const ok = await confirmDialog({
    tone: 'warning',
    title: 'Delete channel?',
    message: 'Promotions already recorded on this channel keep their discount %, but their Commission % and Net to Hotel show as unavailable until you re-add it.',
    details: [{ label: 'Channel', value: c.channel }],
    confirmText: 'Delete',
  })
  if (!ok) return
  channelBusy.value = true
  try {
    await axios.delete(`/api/promotions/channels/${encodeURIComponent(c.channel)}`)
  } catch (err: any) {
    channelFormError.value = message(err, 'Could not delete the channel.')
  } finally {
    channelBusy.value = false
    await load()
  }
}

onMounted(load)
</script>
