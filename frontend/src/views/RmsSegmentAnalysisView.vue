<template>
  <div class="mx-auto w-full max-w-screen-2xl space-y-4 p-4 sm:p-6">
    <PageHeader
      title="Segment analysis"
      subtitle="Each market segment month by month - on the books vs same time last year, how last year finished, and the segment budget."
      compact
    />

    <form class="filter-bar neu-card relative flex flex-wrap items-end gap-2 p-3" @submit.prevent="apply">
      <div ref="dateMenuRef" class="relative">
        <span class="field-label">Stay dates</span>
        <button
          type="button"
          class="neu-input flex items-center gap-1.5 whitespace-nowrap"
          :aria-expanded="dateMenuOpen"
          @click="dateMenuOpen = !dateMenuOpen"
        >
          <CalendarDaysIcon class="h-3.5 w-3.5 text-slate-400" />
          {{ shortDayYear(filters.start) }} – {{ shortDayYear(filters.end) }}
        </button>
        <div v-if="dateMenuOpen" class="neu-card absolute left-0 top-full z-30 mt-1 w-72 space-y-3 p-3 shadow-lg">
          <div class="grid grid-cols-3 gap-1.5">
            <button v-for="p in presets" :key="p.label" type="button" class="btn-flat px-2 py-1 text-xs" @click="p.run">
              {{ p.label }}
            </button>
          </div>
          <div class="border-t border-slate-200 pt-3">
            <span class="field-label">Custom range</span>
            <DateRangeCalendar v-model:start="filters.start" v-model:end="filters.end" />
            <div class="mt-2 flex justify-end">
              <button
                type="button"
                class="btn-primary px-3 py-1 text-xs"
                :disabled="!filters.start || !filters.end"
                @click="dateMenuOpen = false"
              >
                Done
              </button>
            </div>
          </div>
        </div>
      </div>
      <label>
        <span class="field-label">Compare with</span>
        <select v-model="filters.comparison" class="neu-input">
          <option value="weekday">Same weekday last year</option>
          <option value="calendar">Same date last year</option>
        </select>
      </label>
      <label>
        <span class="field-label">Show</span>
        <select v-model="metric" class="neu-input">
          <option value="revenue">Room revenue</option>
          <option value="rooms">Room-nights</option>
          <option value="adr">ADR</option>
        </select>
      </label>
      <button type="submit" class="btn-primary px-3 py-1.5 text-xs" :disabled="loading">
        {{ loading ? "Loading…" : "Apply" }}
      </button>
    </form>

    <p v-if="error" class="neu-card p-3 text-sm font-semibold text-rose-700">{{ error }}</p>

    <section v-for="m in data?.months || []" :key="m.month" class="neu-card space-y-3 p-4">
      <div class="flex flex-wrap items-baseline justify-between gap-2">
        <h2 class="text-sm font-semibold text-slate-800">
          {{ monthLabel(m.month) }}
          <span v-if="m.partial" class="ml-1 text-xs font-normal text-slate-500">({{ shortDayYear(m.start) }} – {{ shortDayYear(m.end) }})</span>
        </h2>
        <div class="flex flex-wrap gap-1.5 text-[11px]">
          <span class="pill" :class="qualityPill(m.stlyQuality)">STLY {{ m.stlyQuality }}</span>
          <span class="pill" :class="qualityPill(m.lyFinalQuality)">LY final {{ m.lyFinalQuality }}</span>
          <span v-if="!m.hasBudget" class="pill pill-muted">No budget</span>
        </div>
      </div>

      <!-- Drag / gain summary -->
      <div class="grid grid-cols-1 gap-2 text-xs sm:grid-cols-2 lg:grid-cols-4">
        <div v-for="c in callouts(m)" :key="c.label" class="rounded-lg bg-app-primary px-3 py-2 shadow-neu-inset-sm">
          <p class="text-slate-500">{{ c.label }}</p>
          <p v-if="c.value" class="font-semibold" :class="c.tone">
            {{ c.value.name }} · {{ signed(c.value.revenue, idr) }}
            <span class="font-normal text-slate-500">({{ signed(c.value.rooms, num) }} RN)</span>
          </p>
          <p v-else class="text-slate-400">—</p>
        </div>
      </div>

      <div class="overflow-x-auto">
        <table class="w-full text-left text-xs">
          <thead class="text-slate-500">
            <tr class="border-b border-slate-200">
              <th class="py-1.5 pr-3 font-semibold">Segment</th>
              <th class="py-1.5 pr-3 font-semibold">On the books</th>
              <th class="py-1.5 pr-3 font-semibold">STLY</th>
              <th class="py-1.5 pr-3 font-semibold">vs STLY</th>
              <th class="py-1.5 pr-3 font-semibold">LY final</th>
              <th class="py-1.5 pr-3 font-semibold">Budget</th>
              <th class="py-1.5 pr-3 font-semibold">vs budget</th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="s in m.segments" :key="s.id" class="border-b border-slate-100">
              <td class="py-1.5 pr-3 font-medium text-slate-700">{{ s.name }}</td>
              <td class="py-1.5 pr-3 font-semibold text-slate-800">{{ show(s) }}</td>
              <td class="py-1.5 pr-3">{{ show(s.stly) }}</td>
              <td class="py-1.5 pr-3" :class="tone(delta(s, s.stly))">{{ deltaText(s, s.stly) }}</td>
              <td class="py-1.5 pr-3">{{ show(s.lyFinal) }}</td>
              <td class="py-1.5 pr-3">{{ show(s.budget) }}</td>
              <td class="py-1.5 pr-3" :class="tone(delta(s, s.budget))">{{ deltaText(s, s.budget) }}</td>
            </tr>
            <tr class="font-semibold text-slate-800">
              <td class="py-1.5 pr-3">Total</td>
              <td class="py-1.5 pr-3">{{ show(withAdr(m.total)) }}</td>
              <td class="py-1.5 pr-3">{{ show(withAdr(m.totalStly)) }}</td>
              <td class="py-1.5 pr-3" :class="tone(delta(withAdr(m.total), withAdr(m.totalStly)))">
                {{ deltaText(withAdr(m.total), withAdr(m.totalStly)) }}
              </td>
              <td class="py-1.5 pr-3">{{ show(withAdr(m.totalLyFinal)) }}</td>
              <td class="py-1.5 pr-3">{{ show(withAdr(m.totalBudget)) }}</td>
              <td class="py-1.5 pr-3" :class="tone(delta(withAdr(m.total), withAdr(m.totalBudget)))">
                {{ deltaText(withAdr(m.total), withAdr(m.totalBudget)) }}
              </td>
            </tr>
          </tbody>
        </table>
      </div>
    </section>

    <p v-if="data" class="text-xs text-slate-500">
      {{ data.basis }} STLY = last year's books at the same lead time; LY final = how last year finished.
      "Estimated" comparisons come from history reconstructed before the booking cache existed.
    </p>
  </div>
</template>

<script setup lang="ts">
import { onBeforeUnmount, onMounted, reactive, ref } from "vue";
import { CalendarDaysIcon } from "@heroicons/vue/24/outline";
import axios from "../plugins/axios";
import PageHeader from "../components/PageHeader.vue";
import DateRangeCalendar from "../components/DateRangeCalendar.vue";
import { addDays, hotelToday, shortDayYear } from "../utils/rms";

interface Figures { rooms: number; revenue: number; adr?: number | null }

const today = hotelToday();
const monthEnd = (iso: string, plus = 0) => {
  const d = new Date(Date.UTC(Number(iso.slice(0, 4)), Number(iso.slice(5, 7)) + plus, 0));
  return d.toISOString().slice(0, 10);
};
const filters = reactive({ start: `${today.slice(0, 7)}-01`, end: monthEnd(today, 5), comparison: "weekday" });
const metric = ref<"revenue" | "rooms" | "adr">("revenue");
const data = ref<any>(null);
const loading = ref(false);
const error = ref("");
const dateMenuOpen = ref(false);
const dateMenuRef = ref<HTMLElement | null>(null);

function setRange(start: string, end: string) {
  filters.start = start;
  filters.end = end;
  dateMenuOpen.value = false;
  apply();
}
const presets = [
  { label: "This week", run: () => {
    const dow = new Date(`${today}T00:00:00Z`).getUTCDay();
    const start = addDays(today, -((dow + 6) % 7));
    setRange(start, addDays(start, 6));
  } },
  { label: "This month", run: () => setRange(`${today.slice(0, 7)}-01`, monthEnd(today)) },
  { label: "This year", run: () => setRange(`${today.slice(0, 4)}-01-01`, `${today.slice(0, 4)}-12-31`) },
  { label: "Month to date", run: () => setRange(`${today.slice(0, 7)}-01`, today) },
  { label: "Year to date", run: () => setRange(`${today.slice(0, 4)}-01-01`, today) },
  { label: "3 months", run: () => setRange(`${today.slice(0, 7)}-01`, monthEnd(today, 2)) },
  { label: "5 months", run: () => setRange(`${today.slice(0, 7)}-01`, monthEnd(today, 4)) },
];

const fmt = new Intl.NumberFormat("en-US", { maximumFractionDigits: 0 });
const idr = (v: number) => fmt.format(v);
const num = (v: number) => fmt.format(v);
const signed = (v: number, f: (x: number) => string) => (v >= 0 ? `+${f(v)}` : `-${f(-v)}`);
const withAdr = (f: Figures | null) => (f ? { ...f, adr: f.rooms ? f.revenue / f.rooms : null } : null);
function value(f: Figures | null | undefined) {
  if (!f) return null;
  return metric.value === "adr" ? f.adr ?? null : f[metric.value];
}
function show(f: Figures | null | undefined) {
  const v = value(f);
  return v == null ? "—" : fmt.format(v);
}
function delta(a: Figures | null, b: Figures | null) {
  const x = value(a), y = value(b);
  return x == null || y == null ? null : x - y;
}
function deltaText(a: Figures | null, b: Figures | null) {
  const d = delta(a, b), y = value(b);
  if (d == null) return "—";
  const pct = y ? ` (${d >= 0 ? "+" : ""}${((d / y) * 100).toFixed(0)}%)` : "";
  return `${signed(d, idr)}${pct}`;
}
const tone = (d: number | null) => (d == null || d === 0 ? "text-slate-500" : d < 0 ? "text-rose-700" : "text-emerald-700");
const qualityPill = (q: string) => (q === "observed" ? "pill-ok" : q === "estimated" ? "pill-warn" : "pill-muted");
function monthLabel(m: string) {
  return new Date(Number(m.slice(0, 4)), Number(m.slice(5, 7)) - 1, 1).toLocaleDateString(undefined, { month: "long", year: "numeric" });
}
function callouts(m: any) {
  return [
    { label: "Biggest drag vs last year", value: m.biggestDragVsStly, tone: "text-rose-700" },
    { label: "Biggest gain vs last year", value: m.biggestGainVsStly, tone: "text-emerald-700" },
    { label: "Biggest drag vs budget", value: m.biggestDragVsBudget, tone: "text-rose-700" },
    { label: "Biggest gain vs budget", value: m.biggestGainVsBudget, tone: "text-emerald-700" },
  ];
}

async function apply() {
  loading.value = true;
  error.value = "";
  try {
    const res = await axios.get("/api/rms/segments/monthly", {
      params: { start: filters.start, end: filters.end, comparison: filters.comparison },
    });
    data.value = res.data;
  } catch (err: any) {
    error.value = err?.response?.data?.message || "Could not load the segment analysis.";
  } finally {
    loading.value = false;
  }
}
function onClickOutside(e: MouseEvent) {
  if (dateMenuOpen.value && dateMenuRef.value && !dateMenuRef.value.contains(e.target as Node)) dateMenuOpen.value = false;
}
onMounted(() => {
  document.addEventListener("mousedown", onClickOutside);
  apply();
});
onBeforeUnmount(() => document.removeEventListener("mousedown", onClickOutside));
</script>
