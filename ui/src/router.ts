import {
  createRouter,
  createWebHistory,
  type RouteLocationNormalized,
  type RouteLocationRaw,
  type RouterHistory,
} from "vue-router";
import { isStaleChunk, reloadForUpdate } from "./staleBundle";
import { useSession } from "./stores/session";

/** Where a page that needs a sign-in or a role sends the person; true: it may be shown. */
async function signedInRoute(
  to: RouteLocationNormalized,
  session: ReturnType<typeof useSession>,
): Promise<true | RouteLocationRaw> {
  if (to.meta.auth && !session.token) return { name: "login" };
  if (to.meta.auth && session.role === null) {
    await session.loadRole();
    if (!session.token) return { name: "login" };
  }
  // pages that change something are of no use to a viewer: back to the list they belong to
  if (to.meta.operator && session.readOnly) return { name: String(to.meta.list) };
  if (to.name === "login" && session.token) return { name: "overview" };
  return true;
}

export function createAppRouter(history: RouterHistory = createWebHistory()) {
  const router = createRouter({
    history,
    routes: [
      { path: "/anmelden", name: "login", component: () => import("./views/LoginView.vue") },
      { path: "/einrichtung", name: "setup", component: () => import("./views/SetupView.vue") },
      {
        path: "/",
        component: () => import("./components/ShellRoute.vue"),
        meta: { auth: true },
        children: [
          { path: "", redirect: "/uebersicht" },
          { path: "uebersicht", name: "overview", component: () => import("./views/OverviewView.vue") },
          { path: "auswertung", name: "energy", component: () => import("./views/EnergyView.vue") },
          {
            path: "geraete",
            name: "devices",
            component: () => import("./views/DevicesView.vue"),
          },
          {
            path: "geraete/neu",
            name: "add-device",
            meta: { operator: true, list: "devices", wide: true },
            component: () => import("./views/AddDeviceView.vue"),
          },
          {
            path: "geraete/fehlt",
            name: "missing-device",
            meta: { operator: true, list: "devices" },
            component: () => import("./views/MissingDeviceView.vue"),
          },
          {
            path: "geraete/berechnet/neu",
            name: "computed-new",
            meta: { operator: true, list: "devices" },
            component: () => import("./views/ComputedEditorView.vue"),
          },
          {
            path: "geraete/berechnet/:instance",
            name: "computed-edit",
            meta: { operator: true, list: "devices" },
            component: () => import("./views/ComputedEditorView.vue"),
          },
          {
            path: "geraete/mqtt/neu",
            name: "mqtt-new",
            meta: { operator: true, list: "devices" },
            component: () => import("./views/MqttDeviceView.vue"),
          },
          {
            path: "geraete/mqtt/:instance",
            name: "mqtt-edit",
            meta: { operator: true, list: "devices" },
            component: () => import("./views/MqttDeviceView.vue"),
          },
          {
            path: "geraete/batteriegruppe/neu",
            name: "battery-group-new",
            meta: { operator: true, list: "devices" },
            component: () => import("./views/BatteryGroupEditorView.vue"),
          },
          {
            path: "geraete/batteriegruppe/:instance",
            name: "battery-group",
            component: () => import("./views/BatteryGroupView.vue"),
          },
          {
            path: "geraete/batteriegruppe/:instance/aendern",
            name: "battery-group-edit",
            meta: { operator: true, list: "devices" },
            component: () => import("./views/BatteryGroupEditorView.vue"),
          },
          {
            path: "benachrichtigungen",
            name: "notifications",
            component: () => import("./views/NotificationsView.vue"),
          },
          {
            path: "exporte",
            name: "exports",
            component: () => import("./views/ExportsView.vue"),
          },
          {
            path: "exporte/neu",
            name: "export-new",
            meta: { operator: true, list: "exports" },
            component: () => import("./views/AddExportView.vue"),
          },
          {
            path: "exporte/ziel/:id",
            name: "export-target",
            component: () => import("./views/ExportTargetView.vue"),
          },
          {
            path: "automationen",
            name: "automations",
            component: () => import("./views/AutomationsView.vue"),
          },
          {
            path: "automationen/neu",
            name: "automation-new",
            component: () => import("./views/AutomationEditorView.vue"),
          },
          {
            path: "automationen/:id",
            name: "automation-edit",
            component: () => import("./views/AutomationEditorView.vue"),
          },
          {
            path: "stammdaten",
            name: "master",
            component: () => import("./views/MasterView.vue"),
          },
          {
            path: "konto",
            name: "account",
            component: () => import("./views/AccountView.vue"),
          },
          {
            path: "sicherung",
            name: "backup",
            component: () => import("./views/BackupView.vue"),
          },
          {
            path: "protokoll",
            name: "logs",
            component: () => import("./views/LogView.vue"),
          },
        ],
      },
      { path: "/:rest(.*)*", redirect: "/uebersicht" },
    ],
  });

  router.beforeEach(async (to) => {
    const session = useSession();
    try {
      await session.ensureStart();
    } catch {
      // the platform cannot be reached: the login page shows that
      return to.name === "login" ? true : { name: "login" };
    }
    const pending = session.start?.setup_pending === true;
    if (to.name === "setup") {
      return pending || session.settingUp ? true : { name: "login" };
    }
    if (pending) return { name: "setup" };
    return signedInRoute(to, session);
  });

  // a page open since before an update asks for files of the old interface: load it anew
  router.onError((error, to) => {
    if (isStaleChunk(error)) reloadForUpdate(to.fullPath);
  });
  return router;
}
