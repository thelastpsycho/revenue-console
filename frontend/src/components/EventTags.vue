<template>
  <span v-if="events && events.length" class="ml-1 inline-flex flex-wrap gap-1 align-middle">
    <span
      v-for="e in events"
      :key="e.id"
      class="rounded bg-sky-50 px-1 text-[11px] font-semibold text-sky-700"
      :title="tooltip(e)"
      >{{ e.name }}</span
    >
  </span>
</template>

<script setup lang="ts">
import type { DateEvent } from "../composables/useEventsByDate";

defineProps<{ events?: DateEvent[] }>();

function day(iso: string) {
  const [y, m, d] = iso.split("-").map(Number);
  return new Date(y, m - 1, d).toLocaleDateString("en-GB", { day: "numeric", month: "short", year: "numeric" });
}
function range(a: string, b: string) {
  return a === b ? day(a) : `${day(a)} – ${day(b)}`;
}
function tooltip(e: DateEvent) {
  const lines = [`${e.name}: ${range(e.startDate, e.endDate)}`];
  if (e.markets.length) lines.push(`Markets: ${e.markets.join(", ")}`);
  if (e.lastYear) lines.push(`Last year: ${range(e.lastYear.startDate, e.lastYear.endDate)}`);
  else if (e.series) lines.push("Last year: not entered");
  if (e.note) lines.push(e.note);
  return lines.join("\n");
}
</script>
