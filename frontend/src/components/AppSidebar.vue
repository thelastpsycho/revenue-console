<template>
  <!-- Mobile backdrop -->
  <transition
    enter-active-class="transition-opacity duration-200"
    enter-from-class="opacity-0"
    leave-active-class="transition-opacity duration-200"
    leave-to-class="opacity-0"
  >
    <div
      v-if="open"
      class="fixed inset-0 z-30 bg-slate-900/20 lg:hidden"
      @click="$emit('close')"
    />
  </transition>

  <aside
    :class="[
      'group/sidebar fixed inset-y-0 left-0 z-40 flex w-64 flex-col overflow-hidden border-r border-slate-200 bg-white transition-[width] duration-200 ease-out lg:w-16 lg:translate-x-0 lg:hover:w-64 lg:focus-within:w-64',
      open ? 'translate-x-0' : '-translate-x-full',
    ]"
  >
    <!-- Brand -->
    <div
      class="flex h-16 items-center gap-2.5 border-b border-slate-200 px-6 lg:px-[18px] lg:group-hover/sidebar:px-6 lg:group-focus-within/sidebar:px-6"
    >
      <span
        class="flex h-8 w-8 flex-shrink-0 items-center justify-center rounded-lg bg-slate-900 text-white"
      >
        <ChartBarSquareIcon class="h-5 w-5" />
      </span>
      <div
        class="min-w-0 whitespace-nowrap leading-tight lg:hidden lg:group-hover/sidebar:block lg:group-focus-within/sidebar:block"
      >
        <p class="text-sm font-semibold tracking-tight text-slate-900">
          Revenue Console
        </p>
        <p class="text-xs text-slate-400">Yield &amp; Inventory</p>
      </div>
    </div>

    <!-- Navigation -->
    <nav class="flex-1 space-y-0.5 overflow-y-auto overflow-x-hidden px-3 py-5">
      <section
        v-for="area in visibleAreas"
        :key="area.name"
        class="mb-4"
        :aria-label="area.name"
      >
        <p
          class="whitespace-nowrap px-3 pb-2 text-[11px] font-medium uppercase tracking-widest text-slate-400 lg:hidden lg:group-hover/sidebar:block lg:group-focus-within/sidebar:block"
        >
          {{ area.name }}
        </p>
        <div v-for="item in area.items" :key="item.name">
          <div class="flex items-stretch gap-0.5">
            <router-link
              :to="item.href"
              :aria-label="
                item.href === SCHEDULE_PAGE && scheduleBadge
                  ? `${item.name} — ${scheduleBadge.title}`
                  : item.badge === 'beta'
                    ? `${item.name} (Beta)`
                    : item.name
              "
              :title="
                item.href === SCHEDULE_PAGE && scheduleBadge
                  ? `${item.name} — ${scheduleBadge.title}`
                  : item.badge === 'beta'
                    ? `${item.name} (Beta)`
                    : item.shortcut
                      ? `${item.name} (${item.shortcut})`
                      : item.name
              "
              @click="$emit('close')"
              :class="[
                isActive(item.href)
                  ? 'bg-slate-100 text-slate-900'
                  : 'text-slate-500 hover:bg-slate-50 hover:text-slate-900',
                'group flex flex-1 items-center gap-3 rounded-lg px-3 py-2 text-sm font-medium transition-colors cursor-pointer focus-visible:outline focus-visible:outline-2 focus-visible:outline-slate-700',
              ]"
            >
              <span class="relative inline-flex flex-shrink-0">
                <component
                  :is="item.icon"
                  :class="[
                    item.href === SCHEDULE_PAGE && scheduleBadge
                      ? SCHEDULE_ICON_CLASSES[scheduleBadge.tone]
                      : isActive(item.href)
                        ? 'text-slate-900'
                        : 'text-slate-400 group-hover:text-slate-600',
                    'h-5 w-5 transition-colors',
                  ]"
                  :aria-label="
                    item.href === SCHEDULE_PAGE && scheduleBadge
                      ? scheduleBadge.title
                      : undefined
                  "
                />
                <span
                  v-if="item.badge === 'beta'"
                  class="absolute -right-1 -top-1 h-2 w-2 rounded-full bg-violet-500 ring-1 ring-white"
                  aria-hidden="true"
                />
              </span>
              <span
                class="whitespace-nowrap lg:hidden lg:group-hover/sidebar:inline lg:group-focus-within/sidebar:inline"
                >{{ item.name }}
                <span v-if="item.badge === 'beta'" class="ml-1 rounded-full bg-violet-100 px-1.5 py-0.5 text-[10px] font-semibold uppercase tracking-wide text-violet-700">Beta</span>
              </span>
            </router-link>
            <button
              v-if="item.children"
              type="button"
              class="flex w-7 lg:hidden flex-shrink-0 items-center justify-center rounded-lg text-slate-400 hover:bg-slate-50 hover:text-slate-600 lg:group-hover/sidebar:flex lg:group-focus-within/sidebar:flex"
              :aria-expanded="isExpanded(item)"
              :aria-label="`${isExpanded(item) ? 'Collapse' : 'Expand'} ${item.name}`"
              @click="toggleExpanded(item)"
            >
              <ChevronRightIcon
                :class="[
                  'h-4 w-4 transition-transform',
                  isExpanded(item) && 'rotate-90',
                ]"
              />
            </button>
          </div>
          <div
            v-if="item.children && isExpanded(item)"
            class="ml-6 mt-0.5 space-y-0.5 border-l border-slate-200 pl-3 lg:hidden lg:group-hover/sidebar:block lg:group-focus-within/sidebar:block"
          >
            <router-link
              v-for="child in item.children"
              :key="child.name"
              :to="child.href"
              @click="$emit('close')"
              :class="[
                isActive(child.href)
                  ? 'bg-slate-100 text-slate-900'
                  : 'text-slate-500 hover:bg-slate-50 hover:text-slate-900',
                'flex items-center whitespace-nowrap rounded-lg px-3 py-1.5 text-sm font-medium transition-colors cursor-pointer focus-visible:outline focus-visible:outline-2 focus-visible:outline-slate-700',
              ]"
            >
              {{ child.name }}
            </router-link>
          </div>
        </div>
      </section>
    </nav>

    <!-- Footer -->
    <div class="border-t border-slate-200 px-4 py-4">
      <div class="flex items-center gap-3 px-2">
        <span
          class="flex h-8 w-8 flex-shrink-0 items-center justify-center rounded-full bg-slate-100 text-xs font-semibold text-slate-600"
        >
          {{ initials }}
        </span>
        <div
          class="min-w-0 flex-1 whitespace-nowrap leading-tight lg:hidden lg:group-hover/sidebar:block lg:group-focus-within/sidebar:block"
        >
          <p class="truncate text-xs font-medium text-slate-900">
            {{ auth.user?.displayName || "Signed in" }}
          </p>
          <p class="truncate text-[11px] text-slate-400">
            {{ auth.user?.username }}
          </p>
        </div>
        <button
          type="button"
          title="Sign out"
          aria-label="Sign out"
          class="flex h-8 w-8 flex-shrink-0 items-center justify-center rounded-lg text-slate-400 transition-colors hover:bg-slate-50 hover:text-slate-900 lg:hidden lg:group-hover/sidebar:flex lg:group-focus-within/sidebar:flex"
          @click="signOut"
        >
          <ArrowRightOnRectangleIcon class="h-4 w-4" />
        </button>
      </div>
    </div>
  </aside>
</template>

<script setup lang="ts">
import { ref, computed, onMounted, onBeforeUnmount } from "vue";
import { useRoute } from "vue-router";
import axios from "../plugins/axios";
import { useAuthStore } from "../stores/auth";
import {
  HomeIcon,
  CircleStackIcon,
  ChartBarIcon,
  ChartBarSquareIcon,
  ChevronRightIcon,
  ReceiptPercentIcon,
  BeakerIcon,
  BoltIcon,
  ClockIcon,
  EnvelopeIcon,
  PresentationChartLineIcon,
  ArrowTrendingUpIcon,
  ArrowsRightLeftIcon,
  BuildingOffice2Icon,
  TableCellsIcon,
  BookOpenIcon,
  CalendarDaysIcon,
  AdjustmentsHorizontalIcon,
  TagIcon,
  GlobeAltIcon,
  UsersIcon,
  KeyIcon,
  ArrowRightOnRectangleIcon,
  SparklesIcon,
  Squares2X2Icon,
  ArrowUpCircleIcon,
  XCircleIcon,
  UserGroupIcon,
  ClipboardDocumentListIcon,
} from "@heroicons/vue/24/outline";

defineProps<{ open: boolean }>();
defineEmits<{ (e: "close"): void }>();

const route = useRoute();
const auth = useAuthStore();

const initials = computed(() => {
  const name = auth.user?.displayName || auth.user?.username || "";
  const letters = name.trim().split(/\s+/).map((w) => w[0]).filter(Boolean);
  return (letters.slice(0, 2).join("") || "?").toUpperCase();
});

async function signOut() {
  try {
    await auth.logout();
  } catch {
    // auth.logout() already clears local session state in its own finally
    // block even if the request itself fails - nothing more to do here.
  }
}

interface NavItem {
  name: string;
  href: string;
  icon: typeof HomeIcon;
  // Shown as a title-tooltip hint, e.g. "g i" for the global "go to" chord.
  shortcut?: string;
  // Permission key required to see this item; omitted = any logged-in user.
  permission?: string;
  children?: { name: string; href: string; permission?: string }[];
  // Small persistent dot on the icon (visible even in the collapsed icon
  // rail, unlike the area name) - currently just "beta".
  badge?: "beta";
}
interface NavArea {
  name: string;
  items: NavItem[];
}
const navigationAreas: NavArea[] = [
  {
    name: "Revenue Insights",
    items: [
      { name: "Overview", href: "/", icon: HomeIcon, permission: "view_dashboard" },
      { name: "RMS", href: "/rms", icon: PresentationChartLineIcon, permission: "view_rms" },
      { name: "Online segment", href: "/rms/online", icon: ChartBarIcon, permission: "view_rms" },
      { name: "Pickup by month", href: "/rms/pick-up", icon: ArrowTrendingUpIcon, permission: "view_rms" },
      { name: "What changed", href: "/rms/what-changed", icon: ArrowsRightLeftIcon, permission: "view_rms" },
      { name: "Cancellations", href: "/rms/cancellations", icon: XCircleIcon, permission: "view_rms" },
      { name: "Company analytics", href: "/rms/company-analytics", icon: BuildingOffice2Icon, permission: "view_rms" },
      { name: "Nationality analytics", href: "/rms/nationality-analytics", icon: GlobeAltIcon, permission: "view_rms" },
      { name: "Segment analysis", href: "/rms/segment-analysis", icon: Squares2X2Icon, permission: "view_rms" },
      { name: "Upsell spotter", href: "/rms/upsell", icon: ArrowUpCircleIcon, permission: "view_rms" },
      { name: "Group what-if", href: "/rms/group-simulator", icon: UserGroupIcon, permission: "view_rms" },
      { name: "Forecast & pricing", href: "/beta/forecast", icon: SparklesIcon, permission: "view_forecast_beta", badge: "beta" },
    ],
  },
  {
    name: "Distribution Operations",
    items: [
      { name: "Inventory tables", href: "/data?tab=combined", icon: TableCellsIcon, shortcut: "g i", permission: "view_data" },
      { name: "Automation", href: "/fast-api-pipeline", icon: BoltIcon, permission: "run_pipeline" },
      { name: "Run history", href: "/fast-pipeline-history", icon: ClockIcon, permission: "run_pipeline" },
      { name: "Change log", href: "/change-log", icon: ClipboardDocumentListIcon, permission: "view_change_log" },
      { name: "Stop sale", href: "/stop-sale", icon: EnvelopeIcon, permission: "manage_stop_sale" },
      { name: "BAR", href: "/bar-calculator", icon: ReceiptPercentIcon, permission: "push_dedge_bar" },
      { name: "Promotions", href: "/promotions", icon: TagIcon, permission: "view_promotions" },
    ],
  },
  {
    name: "Administration",
    items: [
      {
        name: "Data health",
        href: "/administration?section=health",
        icon: CircleStackIcon,
        permission: "view_administration",
      },
      {
        name: "Mappings",
        href: "/administration?section=mappings",
        icon: ChartBarSquareIcon,
        permission: "view_administration",
      },
      {
        name: "Settings",
        href: "/administration?section=settings",
        icon: ReceiptPercentIcon,
        permission: "view_administration",
      },
      {
        name: "Access",
        href: "/administration?section=access",
        icon: HomeIcon,
        permission: "view_administration",
      },
      {
        name: "Backups",
        href: "/administration?section=backups",
        icon: CircleStackIcon,
        permission: "view_administration",
      },
      {
        name: "Season calendar",
        href: "/season-calendar",
        icon: CalendarDaysIcon,
        permission: "manage_season_calendar",
      },
      {
        name: "Events calendar",
        href: "/events-calendar",
        icon: TagIcon,
        permission: "view_rms",
      },
      {
        name: "Allotment rules",
        href: "/allotment-rules",
        icon: AdjustmentsHorizontalIcon,
        permission: "manage_allotment_rules",
      },
      {
        name: "Users",
        href: "/users",
        icon: UsersIcon,
        permission: "manage_users",
      },
      {
        name: "MCP Access",
        href: "/mcp-access",
        icon: KeyIcon,
        permission: "view_mcp_access",
      },
      {
        name: "Advanced",
        href: "/administration?section=advanced",
        icon: BeakerIcon,
        children: [
          { name: "Inventory tables", href: "/data", permission: "view_data" },
          { name: "Manual yielder", href: "/yielder", permission: "run_yield" },
          { name: "PMS API test", href: "/pms-api-test", permission: "run_pms_scrape" },
          { name: "Manual inventory collection", href: "/scraping", permission: "run_pms_scrape" },
          { name: "Manual allotment", href: "/allotment", permission: "push_pms_allotment" },
          { name: "Legacy pipeline", href: "/pipeline", permission: "run_pipeline" },
        ],
      },
    ],
  },
  {
    name: "Help",
    items: [
      { name: "Documentation", href: "/documentation", icon: BookOpenIcon, permission: "view_documentation" },
    ],
  },
];
const visibleAreas = computed(() =>
  navigationAreas
    .map((area) => {
      const items = area.items
        .map((item) => ({
          ...item,
          children: item.children?.filter(
            (child) => !child.permission || auth.hasPermission(child.permission),
          ),
        }))
        .filter((item) =>
          item.children
            ? item.children.length > 0
            : !item.permission || auth.hasPermission(item.permission),
        );
      return { ...area, items };
    })
    .filter((area) => area.items.length > 0),
);

function isActive(href: string) {
  const [path, search] = href.split("?");
  if (route.path !== path) return false;
  return (
    !search ||
    [...new URLSearchParams(search)].every(
      ([key, value]) => route.query[key] === value,
    )
  );
}
const expanded = ref<Record<string, boolean>>({});
function isExpanded(item: { name: string; children?: {href: string}[] }) {
  return (
    expanded.value[item.name] ??
    (item.name === "Advanced" &&
      ((route.path === "/administration" && route.query.section === "advanced") || item.children?.some(child => isActive(child.href))))
  );
}
function toggleExpanded(item: { name: string }) {
  expanded.value[item.name] = !isExpanded(item);
}

// Schedule indicator on the Fast API Pipeline item: the icon itself turns
// color and pulses while the UI-managed schedule is on and the scheduler
// container is checking in (red = live, green = preview); steady amber
// when it's on but the scheduler is offline, i.e. switched on but nothing
// will actually run. Driving the icon (rather than a separate dot) means
// it still reads correctly when the sidebar is collapsed to an icon rail.
const SCHEDULE_PAGE = "/fast-api-pipeline";
const SCHEDULE_POLL_MS = 15000;
const SCHEDULE_ICON_CLASSES: Record<string, string> = {
  live: "text-rose-500 animate-pulse",
  preview: "text-emerald-500 animate-pulse",
  offline: "text-amber-500",
};

const schedule = ref<{
  enabled: boolean;
  live: boolean;
  intervalMinutes: number;
  nextRunAt: string | null;
  schedulerOnline: boolean;
} | null>(null);
const runInProgress = ref(false);

async function loadSchedule() {
  try {
    const res = await axios.get("/api/fast-pipeline/schedule");
    schedule.value = res.data.schedule;
    runInProgress.value = res.data.pipelineActive;
  } catch {
    // Badge just keeps its last state; the page itself reports errors.
  }
}

let scheduleTimer: ReturnType<typeof setInterval> | undefined;
onMounted(() => {
  loadSchedule();
  scheduleTimer = setInterval(loadSchedule, SCHEDULE_POLL_MS);
});
onBeforeUnmount(() => clearInterval(scheduleTimer));

const scheduleBadge = computed(() => {
  const s = schedule.value;
  if (!s?.enabled) return null;
  if (!s.schedulerOnline) {
    return {
      tone: "offline",
      title:
        "Schedule is on, but the scheduler is offline - no runs will happen",
    };
  }
  const mode = s.live ? "LIVE" : "Preview";
  const every =
    s.intervalMinutes % 60 === 0
      ? `${s.intervalMinutes / 60} h`
      : `${s.intervalMinutes} min`;
  const next = s.nextRunAt
    ? new Date(s.nextRunAt).toLocaleTimeString(undefined, {
        hour: "2-digit",
        minute: "2-digit",
      })
    : "soon";
  const status = runInProgress.value ? "run in progress" : `next run ${next}`;
  return {
    tone: s.live ? "live" : "preview",
    title: `Schedule on - ${mode}, every ${every} - ${status}`,
  };
});
</script>
