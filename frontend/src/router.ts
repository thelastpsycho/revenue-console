import { createRouter, createWebHistory } from "vue-router";
import { useAuthStore } from "./stores/auth";
const RmsWhatChangedView = () => import("./views/RmsWhatChangedView.vue");
const DashboardView = () => import("./views/DashboardView.vue");
const InventoryCollectionView = () =>
  import("./views/InventoryCollectionView.vue");
const YieldManagementView = () => import("./views/YieldManagementView.vue");
const InventoryDataView = () => import("./views/InventoryDataView.vue");
const AllotmentManagementView = () =>
  import("./views/AllotmentManagementView.vue");
const BarPricingView = () => import("./views/BarPricingView.vue");
const AutomationPipelineView = () =>
  import("./views/AutomationPipelineView.vue");
const PmsApiTestView = () => import("./views/PmsApiTestView.vue");
const FastApiPipelineView = () => import("./views/FastApiPipelineView.vue");
const FastPipelineHistoryView = () =>
  import("./views/FastPipelineHistoryView.vue");
const StopSaleView = () => import("./views/StopSaleView.vue");
const ChangeLogView = () => import("./views/ChangeLogView.vue");
const RmsView = () => import("./views/RmsView.vue");
const RmsOnlineView = () => import("./views/RmsOnlineView.vue");
const RmsPickupView = () => import("./views/RmsPickupView.vue");
const RmsCompanyAnalyticsView = () => import("./views/RmsCompanyAnalyticsView.vue");
const RmsNationalityAnalyticsView = () => import("./views/RmsNationalityAnalyticsView.vue");
const RmsSegmentAnalysisView = () => import("./views/RmsSegmentAnalysisView.vue");
const UpsellSpotterView = () => import("./views/UpsellSpotterView.vue");
const RmsCancellationsView = () => import("./views/RmsCancellationsView.vue");
const RmsGroupSimulatorView = () => import("./views/RmsGroupSimulatorView.vue");

const SeasonCalendarView = () => import("./views/SeasonCalendarView.vue");
const EventsCalendarView = () => import("./views/EventsCalendarView.vue");
const AllotmentRulesView = () => import("./views/AllotmentRulesView.vue");
const PromotionsView = () => import("./views/PromotionsView.vue");
const BetaForecastView = () => import("./views/BetaForecastView.vue");

const AdministrationView = () => import("./views/AdministrationView.vue");
const DocumentationView = () => import("./views/DocumentationView.vue");
const UsersManagementView = () => import("./views/UsersManagementView.vue");
const McpAccessView = () => import("./views/McpAccessView.vue");
const NoAccessView = () => import("./views/NoAccessView.vue");

declare module "vue-router" {
  interface RouteMeta {
    title: string;
    description: string;
    // Permission key required to enter the route; omitted = any logged-in user.
    permission?: string;
  }
}

const router = createRouter({
  history: createWebHistory(),
  routes: [
    {
      path: "/no-access",
      name: "no-access",
      component: NoAccessView,
      meta: {
        title: "No access",
        description: "You don't have access to any pages yet.",
      },
    },
    {
      path: "/documentation",
      name: "documentation",
      component: DocumentationView,
      meta: {
        title: "Documentation",
        description:
          "What Revenue Console does, how data flows through the pipeline, and where every setting lives.",
        permission: "view_documentation",
      },
    },
    {
      path: "/administration",
      name: "administration",
      component: AdministrationView,
      meta: {
        title: "Administration",
        description: "Data health, mappings, settings and access.",
        permission: "view_administration",
      },
    },
    {
      path: "/",
      name: "home",
      component: DashboardView,
      meta: {
        title: "Dashboard",
        description:
          "Live status for the automated pipeline, booking data and stop sale.",
        permission: "view_dashboard",
      },
    },
    {
      path: "/scraping",
      name: "scraping",
      component: InventoryCollectionView,
      meta: {
        title: "Scraping",
        description:
          "Log into the PMS and capture room availability, then process and combine inventory.",
        permission: "run_pms_scrape",
      },
    },
    {
      path: "/yielder",
      name: "yielder",
      component: YieldManagementView,
      meta: {
        title: "Yield Management",
        description: "Run the demand matrix and tune allocation strategies.",
        permission: "run_yield",
      },
    },
    {
      path: "/data",
      name: "data",
      component: InventoryDataView,
      meta: {
        title: "Data Overview",
        description: "Browse and export the combined PMS/channel-manager inventory tables.",
        permission: "view_data",
      },
    },
    {
      path: "/allotment",
      name: "allotment",
      component: AllotmentManagementView,
      meta: {
        title: "Allotment",
        description: "Push the calculated allotment changes back into the PMS.",
        permission: "push_pms_allotment",
      },
    },
    {
      path: "/bar-calculator",
      name: "bar-calculator",
      component: BarPricingView,
      meta: {
        title: "BAR Calculator",
        description:
          "Pick a BAR level and a discount %, and see the resulting rate for every room type.",
        permission: "push_dedge_bar",
      },
    },
    {
      path: "/pipeline",
      name: "pipeline",
      component: AutomationPipelineView,
      meta: {
        title: "Pipeline",
        description: "Run the entire scrape-to-BAR-pricing pipeline end-to-end with one click.",
        permission: "run_pipeline",
      },
    },
    {
      path: "/pms-api-test",
      name: "pms-api-test",
      component: PmsApiTestView,
      meta: {
        title: "PMS API Test",
        description:
          "Try the Selenium-free PMS client side by side with the existing scraper.",
        permission: "run_pms_scrape",
      },
    },
    {
      path: "/fast-api-pipeline",
      name: "fast-api-pipeline",
      component: FastApiPipelineView,
      meta: {
        title: "Fast API Pipeline",
        description:
          "Same scrape-to-BAR-pricing pipeline, but PMS steps call its JSON API directly.",
        permission: "run_pipeline",
      },
    },
    {
      path: "/fast-pipeline-history",
      name: "fast-pipeline-history",
      component: FastPipelineHistoryView,
      meta: {
        title: "Fast Pipeline History",
        description: "Every Fast API Pipeline run, persisted so past logs survive.",
        permission: "run_pipeline",
      },
    },
    {
      path: "/change-log",
      name: "change-log",
      component: ChangeLogView,
      meta: {
        title: "Change Log",
        description: "Every BAR and allotment change the console pushed, and every hold added or removed.",
        permission: "view_change_log",
      },
    },
    {
      path: "/stop-sale",
      name: "stop-sale",
      component: StopSaleView,
      meta: {
        title: "Stop Sale",
        description:
          "Email a stop sale on all static rates to partners when inventory shows the hotel or a room type is full.",
        permission: "manage_stop_sale",
      },
    },
    {
      path: "/season-calendar",
      name: "season-calendar",
      component: SeasonCalendarView,
      meta: {
        title: "Season Calendar",
        description:
          "Named date ranges (Nyepi, Lebaran, Lunar New Year, Easter, Australian school holidays, events) that set the yield engine's season tier.",
        permission: "manage_season_calendar",
      },
    },
    {
      path: "/events-calendar",
      name: "events-calendar",
      component: EventsCalendarView,
      meta: {
        title: "Events Calendar",
        description:
          "Informational date tags (Nyepi, Imlek, Ramadan, school holidays, conferences) shown on pace and the forecast. Never changes BAR or season tiers.",
        permission: "view_rms",
      },
    },
    {
      path: "/allotment-rules",
      name: "allotment-rules",
      component: AllotmentRulesView,
      meta: {
        title: "Allotment Rules",
        description:
          "Release rules per room type, the Deluxe Suite borrow trigger, and suite upgrade routing/buffers/holds.",
        permission: "manage_allotment_rules",
      },
    },
    {
      path: "/promotions",
      name: "promotions",
      component: PromotionsView,
      meta: {
        title: "Promotions",
        description:
          "OTA promotions based on BAR rate - discount, final rate, commission and net to hotel.",
        permission: "view_promotions",
      },
    },
    {
      path: "/users",
      name: "users",
      component: UsersManagementView,
      meta: {
        title: "Users",
        description: "Create and manage operator accounts and their permissions.",
        permission: "manage_users",
      },
    },
    {
      path: "/mcp-access",
      name: "mcp-access",
      component: McpAccessView,
      meta: {
        title: "MCP Access",
        description: "Create and revoke personal API keys to connect Claude and other MCP clients to this console's data.",
        permission: "view_mcp_access",
      },
    },
    {
      path: "/rms",
      name: "rms",
      component: RmsView,
      meta: {
        title: "Revenue Management",
        description: "Daily revenue decisions: forecast, pace and budget tracking.",
        permission: "view_rms",
      },
    },
    {
      path: "/rms/online",
      name: "rms-online",
      component: RmsOnlineView,
      meta: {
        title: "Online Segment",
        description:
          "Source mix, pace, booking behaviour and direct vs OTA demand for the Online market segment.",
        permission: "view_rms",
      },
    },
    {
      path: "/rms/what-changed",
      name: "rms-what-changed",
      component: RmsWhatChangedView,
      meta: {
        title: "What Changed",
        description: "Why the numbers on the books moved: new, cancelled and changed bookings by stay month and driver.",
        permission: "view_rms",
      },
    },
    {
      path: "/rms/pick-up",
      name: "rms-pickup",
      component: RmsPickupView,
      meta: {
        title: "Pickup by Stay Month",
        description:
          "Whole-hotel net pickup over a selected window, rolled up by stay month, with current occupancy.",
        permission: "view_rms",
      },
    },
    {
      path: "/rms/company-analytics",
      name: "rms-company-analytics",
      component: RmsCompanyAnalyticsView,
      meta: {
        title: "Company Analytics",
        description:
          "Length of stay, nationality, booking behaviour, pace & pickups and production by company.",
        permission: "view_rms",
      },
    },
    {
      path: "/rms/nationality-analytics",
      name: "rms-nationality-analytics",
      component: RmsNationalityAnalyticsView,
      meta: {
        title: "Nationality Analytics",
        description:
          "Length of stay, company, booking behaviour, pace & pickups and production by guest nationality.",
        permission: "view_rms",
      },
    },
    {
      path: "/rms/segment-analysis",
      name: "rms-segment-analysis",
      component: RmsSegmentAnalysisView,
      meta: {
        title: "Segment analysis",
        description: "Each market segment month by month vs last year and budget - which segment is dragging a month down.",
        permission: "view_rms",
      },
    },
    {
      path: "/rms/upsell",
      name: "rms-upsell",
      component: UpsellSpotterView,
      meta: {
        title: "Upsell Spotter",
        description: "Paid-upgrade opportunities: full room types with spare higher categories, priced from the BAR gap.",
        permission: "view_rms",
      },
    },
    {
      path: "/rms/cancellations",
      name: "rms-cancellations",
      component: RmsCancellationsView,
      meta: {
        title: "Cancellations",
        description: "How often bookings cancel by channel and lead time, and what's likely to cancel next.",
        permission: "view_rms",
      },
    },
    {
      path: "/rms/group-simulator",
      name: "rms-group-simulator",
      component: RmsGroupSimulatorView,
      meta: {
        title: "Group What-If",
        description: "Should we take this group? Occupancy, ADR and revenue with and without it, net of displaced FIT.",
        permission: "view_rms",
      },
    },
    {
      path: "/beta/forecast",
      name: "beta-forecast",
      component: BetaForecastView,
      meta: {
        title: "Forecast & Price Recommendation (Beta)",
        description:
          "Shadow-mode demand forecast and BAR recommendation - advisory only, never pushed to the PMS or D-EDGE.",
        permission: "view_forecast_beta",
      },
    },
  ],
});

// Dashboard ("home") is no longer a safe universal fallback now that it also
// carries a permission - redirecting there for a user who lacks it would
// just fail the guard again and loop. Send denied navigations to the first
// route the user actually has permission for, or /no-access if there's none.
function firstAccessibleRoute(auth: ReturnType<typeof useAuthStore>) {
  for (const candidate of router.getRoutes()) {
    if (candidate.name === "no-access") continue;
    if (!candidate.meta.permission || auth.hasPermission(candidate.meta.permission)) {
      return { name: candidate.name as string };
    }
  }
  return { name: "no-access" };
}

router.beforeEach((to) => {
  if (!to.meta.permission) return true;
  const auth = useAuthStore();
  // AuthGate blocks unauthenticated access app-wide; this only narrows which
  // pages a logged-in user without the page's permission can reach.
  if (!auth.authenticated || auth.hasPermission(to.meta.permission)) return true;
  return firstAccessibleRoute(auth);
});

const DEFAULT_DESCRIPTION =
  "Revenue Console — hotel inventory and revenue automation: PMS/D-EDGE inventory sync, yield management, BAR pricing, and RMS forecast & pace.";

router.afterEach((to) => {
  document.title = to.meta.title ? `${to.meta.title} · Revenue Console` : "Revenue Console";
  let tag = document.querySelector('meta[name="description"]');
  if (!tag) {
    tag = document.createElement("meta");
    tag.setAttribute("name", "description");
    document.head.appendChild(tag);
  }
  tag.setAttribute("content", to.meta.description || DEFAULT_DESCRIPTION);
});

export default router;
