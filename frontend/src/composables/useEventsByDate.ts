import { ref, watch, type Ref } from "vue";
import axios from "../plugins/axios";

export interface DateEvent {
  id: number;
  name: string;
  startDate: string;
  endDate: string;
  category: string;
  markets: string[];
  series: string | null;
  note: string;
  lastYear: { name: string; startDate: string; endDate: string } | null;
}

/** Events calendar tags for the dates in `dates` (informational only - never
 * changes BAR or season tiers). Refetches when the date span changes; a
 * failure just shows no tags. */
export function useEventsByDate(dates: Ref<string[]>) {
  const byDate = ref<Record<string, DateEvent[]>>({});
  let span = "";
  watch(
    dates,
    async (list) => {
      const valid = list.filter((d) => /^\d{4}-\d{2}-\d{2}$/.test(d)).sort();
      if (!valid.length) {
        byDate.value = {};
        span = "";
        return;
      }
      const next = `${valid[0]}..${valid[valid.length - 1]}`;
      if (next === span) return;
      span = next;
      try {
        const res = await axios.get("/api/events/by-date", {
          params: { start: valid[0], end: valid[valid.length - 1] },
        });
        if (span === next) byDate.value = res.data.dates || {};
      } catch {
        if (span === next) byDate.value = {};
      }
    },
    { immediate: true },
  );
  return byDate;
}
