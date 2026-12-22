import { flushPromises, mount } from "@vue/test-utils";
import { createPinia, setActivePinia } from "pinia";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { createMemoryHistory } from "vue-router";
import type { NotificationsDoc } from "../api/types";
import { createAppRouter } from "../router";
import { useAutomations } from "../stores/automations";
import { useDevices } from "../stores/devices";
import { useExports } from "../stores/exports";
import { useNotifications } from "../stores/notifications";
import { useSession } from "../stores/session";
import { useSystem } from "../stores/system";
import { language } from "../text";
import OverviewView from "../views/OverviewView.vue";
import { exportTarget, exportWorld } from "./exportHelpers";
import { mockApi, reply, START, type Routes } from "./helpers";

const GB = 1024 ** 3;
const READING = {
  cpu_percent: 12.5,
  memory_total: GB,
  memory_used: GB / 2,
  swap_total: GB,
  swap_used: GB / 8,
  cpu_freq_mhz: 1200,
  database_used: GB / 2,
  database_limit: 2 * GB,
  disk_total: 8 * GB,
  disk_used: 2 * GB,
  sunrise: "2026-12-06T08:03+01:00",
  sunset: "2026-12-06T16:21+01:00",
};
const UPDATE = { current: "0.1.0", latest: "0.2.0", newer: true, checked_at: "2026-12-06T08:00:00+01:00", url: "https://example.org/r", enabled: true };
const STATES = {
  items: [{ entity_uid: "m:a:p", value_type: "float", value: 100, received_at: "2026-11-30T10:00:00Z", quality: "valid" }],
};
const INTEGRATIONS = {
  items: [
    { id: "zaehler_a", plugin: "meter", state: "running", editable: true },
    { id: "zaehler_b", plugin: "meter", state: "failed", editable: true },
  ],
};

const rule = (id: string, name: string, extra: Record<string, unknown> = {}) => ({
  id, name, trigger: [{ sun: { event: "sunset", offset_minutes: 15 } }],
  action: [{ output: { device: "d", output: "o", do: "off" } }], ...extra,
});
const status = (id: string, extra: Record<string, unknown> = {}) => ({
  id, enabled: true, last_fired: "2026-11-29T16:30:00Z", result: "ok", reason: null, fired: 3, incomplete: [], ...extra,
});
const AUTOMATIONS = {
  revision: 7,
  from_yaml: false,
  items: [
    { rule: rule("abends", "Rollladen abends"), status: status("abends") },
    { rule: rule("morgens", "Rollladen morgens", { enabled: false }), status: status("morgens", { enabled: false }) },
    { rule: rule("nachts", "Heizung nachts"), status: status("nachts", { result: "failed", last_fired: null }) },
  ],
};

function notifications(extra: Partial<NotificationsDoc> = {}): NotificationsDoc {
  return {
    revision: 7, from_yaml: false, enabled: true, after_minutes: 15, location_set: true,
    channel: "ntfy",
    ntfy: { server: "https://ntfy.sh", topic: "t", topic_set: true, token_set: false },
    telegram: { token_set: false, chat_id: "", chat_set: false, chat_name: "" },
    devices: [], outages: [],
    delivery: { waiting: 0, dropped: 0, last_delivered: null, problem: null },
    ...extra,
  };
}

let asViewer = false;

async function open(routes: Routes = {}, installKind?: "service" | "container" | "other") {
  const api = mockApi({
    ...exportWorld([
      exportTarget({ id: "keller", title: "MQTT im Keller" }),
      exportTarget({ id: "ha", plugin: "homeassistant_mqtt", connection: { peer: "x", connected: false } }),
    ]),
    "GET /api/v1/system": reply(200, READING),
    "GET /api/v1/system/update": reply(200, UPDATE),
    "GET /api/v1/states": reply(200, STATES),
    "GET /api/v1/integrations": reply(200, INTEGRATIONS),
    "GET /api/v1/automations": reply(200, AUTOMATIONS),
    "GET /api/v1/notifications": reply(200, notifications()),
    ...routes,
  });
  const pinia = createPinia();
  setActivePinia(pinia);
  useSession().token = "tok";
  if (asViewer) useSession().role = "viewer";
  if (installKind !== undefined) {
    useSession().start = {
      language: "de", setup_pending: false, setup_local: false, version: "0.1.0",
      restart_available: true, install_kind: installKind,
    };
  }
  const router = createAppRouter(createMemoryHistory());
  await router.push("/uebersicht");
  await router.isReady();
  const wrapper = mount(OverviewView, { global: { plugins: [pinia, router] } });
  await flushPromises();
  return { wrapper, api, router };
}

type Wrapper = Awaited<ReturnType<typeof open>>["wrapper"];
const tile = (wrapper: Wrapper, name: string) => wrapper.get(`[data-test='tile-${name}']`);

beforeEach(() => {
  asViewer = false;
  sessionStorage.clear();
  localStorage.clear();
  language.value = "de";
});
afterEach(() => {
  useSystem().stop();
  useDevices().stop();
  useExports().stopPolling();
  useAutomations().stop();
  useNotifications().stop();
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

describe("the overview", () => {
  it("the lead names everything the page shows", async () => {
    const { wrapper } = await open();
    expect(wrapper.get(".lead").text()).toBe(
      "Zustand des Geräts, auf dem confluxius läuft, und Status aller Geräte, Exporte und Automationen.",
    );
  });

  it("the tiles show the values", async () => {
    const { wrapper } = await open();
    expect(tile(wrapper, "cpu").text()).toContain("12,5 %");
    expect(tile(wrapper, "memory").text()).toContain("512 MB von 1 GB");
    expect(tile(wrapper, "disk").text()).toContain("2 GB von 8 GB");
    expect(tile(wrapper, "swap").text()).toContain("128 MB von 1 GB");
    expect(tile(wrapper, "clock").text()).toContain("1,2 GHz");
    expect(tile(wrapper, "database").text()).toContain("512 MB von 2 GB");
    expect(tile(wrapper, "sunrise").text()).toContain("08:03 Uhr");
    expect(tile(wrapper, "sunset").text()).toContain("16:21 Uhr");
    for (const [name, now] of [["cpu", 13], ["memory", 50], ["swap", 13], ["disk", 25], ["database", 25]] as const) {
      const bar = tile(wrapper, name).get("[role=progressbar]");
      expect(Number(bar.attributes("aria-valuenow"))).toBe(now);
    }
  });

  it("sun times that there are none of say unavailable", async () => {
    const { wrapper } = await open({ "GET /api/v1/system": reply(200, { ...READING, sunrise: null, sunset: null }) });
    for (const name of ["sunrise", "sunset"]) {
      const text = tile(wrapper, name).text();
      expect(text).toContain("nicht verfügbar");
      expect(text).not.toContain("Uhr");
    }
    expect(wrapper.find("[data-test=tile-temperature]").exists()).toBe(false);
    expect(wrapper.find("[data-test=tile-uptime]").exists()).toBe(false);
    expect(tile(wrapper, "cpu").text()).toContain("12,5 %");
  });

  it("a system without swap says so and has no bar", async () => {
    const { wrapper } = await open({ "GET /api/v1/system": reply(200, { ...READING, swap_total: 0, swap_used: 0 }) });
    expect(tile(wrapper, "swap").text()).toContain("nicht eingerichtet");
    expect(tile(wrapper, "swap").find("[role=progressbar]").exists()).toBe(false);
  });

  it("a database without a size limit shows its size only, one that is not known says unavailable", async () => {
    const { wrapper } = await open({ "GET /api/v1/system": reply(200, { ...READING, database_limit: 0 }) });
    expect(tile(wrapper, "database").text()).toContain("512 MB");
    expect(tile(wrapper, "database").text()).not.toContain("von");
    expect(tile(wrapper, "database").find("[role=progressbar]").exists()).toBe(false);
    wrapper.unmount();
    const off = { ...READING, database_used: null, database_limit: null };
    const { wrapper: unknown } = await open({ "GET /api/v1/system": reply(200, off) });
    expect(tile(unknown, "database").text()).toContain("nicht verfügbar");
    expect(tile(unknown, "disk").text()).toContain("2 GB von 8 GB");
  });

  it("a clock rate below 1 GHz is shown in MHz, one that is not known says unavailable", async () => {
    const { wrapper } = await open({ "GET /api/v1/system": reply(200, { ...READING, cpu_freq_mhz: 600 }) });
    expect(tile(wrapper, "clock").text()).toContain("600 MHz");
    wrapper.unmount();
    const { wrapper: unknown } = await open({ "GET /api/v1/system": reply(200, { ...READING, cpu_freq_mhz: null }) });
    expect(tile(unknown, "clock").text()).toContain("nicht verfügbar");
    expect(tile(unknown, "swap").text()).toContain("128 MB");
  });

  it("a disk that cannot be read has no bar and says unavailable", async () => {
    const { wrapper } = await open({
      "GET /api/v1/system": reply(200, { ...READING, disk_total: null, disk_used: null }),
    });
    expect(tile(wrapper, "disk").text()).toContain("nicht verfügbar");
    expect(tile(wrapper, "disk").find("[role=progressbar]").exists()).toBe(false);
  });

  it("without a connection the tiles do not show old values", async () => {
    vi.useFakeTimers();
    let lost = false;
    const { wrapper } = await open({
      "GET /api/v1/system": () => {
        if (lost) throw new TypeError("network");
        return reply(200, READING);
      },
    });
    expect(tile(wrapper, "cpu").text()).toContain("12,5 %");
    lost = true;
    await vi.advanceTimersByTimeAsync(5000);
    for (const name of ["cpu", "clock", "memory", "swap", "disk", "database", "sunrise", "sunset"]) {
      const text = tile(wrapper, name).text();
      expect(text).toContain("Keine Verbindung");
      expect(text).not.toMatch(/%|°C|GB| T /);
    }
  });

  it("the lists show devices and exports with their status", async () => {
    const { wrapper } = await open();
    const ok = wrapper.get("[data-test='overview-device-m:a']");
    expect(ok.text()).toContain("Stromzähler");
    expect(ok.text()).toContain("Verbunden");
    expect(ok.get(".dot").classes()).toContain("ok");
    const bad = wrapper.get("[data-test='overview-device-m:b']");
    expect(bad.text()).toContain("Wechselrichter");
    expect(bad.text()).toContain("Nicht erreichbar");
    expect(bad.get(".dot").classes()).toContain("bad");
    expect(wrapper.find("[data-test='overview-device-m:c']").exists()).toBe(false); // removed device
    const up = wrapper.get("[data-test='overview-export-keller']");
    expect(up.text()).toContain("MQTT im Keller");
    expect(up.text()).toContain("verbunden");
    expect(up.get(".dot").classes()).toContain("ok");
    const down = wrapper.get("[data-test='overview-export-ha']");
    expect(down.text()).toContain("nicht verbunden");
    expect(down.get(".dot").classes()).toContain("bad");
  });

  it("the rows lead to the details", async () => {
    const { wrapper } = await open();
    expect(wrapper.get("[data-test='overview-device-m:a'] a").attributes("href")).toBe("/geraete");
    expect(wrapper.get("[data-test='overview-export-keller'] a").attributes("href")).toBe("/exporte/ziel/keller");
  });

  it("an empty section says so in one plain sentence and offers nothing", async () => {
    const empty = {
      "GET /api/v1/devices": reply(200, { items: [] }),
      "GET /api/v1/exports": reply(200, { revision: 1, items: [] }),
      "GET /api/v1/automations": reply(200, { ...AUTOMATIONS, items: [] }),
    };
    for (const viewer of [false, true]) {
      asViewer = viewer;
      const { wrapper } = await open(empty);
      expect(wrapper.get("[data-test=overview-devices-empty]").text()).toBe("Derzeit keine Geräte eingerichtet.");
      expect(wrapper.get("[data-test=overview-exports-empty]").text()).toBe("Derzeit keine Exporte eingerichtet.");
      expect(wrapper.get("[data-test=overview-automations-empty]").text()).toBe(
        "Derzeit keine Automationen eingerichtet.",
      );
      expect(wrapper.find(".help a").exists()).toBe(false);
      wrapper.unmount();
    }
  });

  it("the automations are listed with their state, the disabled ones too", async () => {
    const { wrapper } = await open();
    const ok = wrapper.get("[data-test='overview-automation-abends']");
    expect(ok.text()).toContain("Rollladen abends");
    expect(ok.text()).toContain("ausgeführt");
    expect(ok.text()).toContain("Zuletzt ausgelöst");
    expect(ok.get(".dot").classes()).toContain("ok");
    const off = wrapper.get("[data-test='overview-automation-morgens']");
    expect(off.text()).toContain("Rollladen morgens");
    expect(off.text()).toContain("Aus");
    expect(off.get(".dot").classes()).toContain("idle");
    const failed = wrapper.get("[data-test='overview-automation-nachts']");
    expect(failed.text()).toContain("fehlgeschlagen");
    expect(failed.text()).toContain("noch nie");
    expect(failed.get(".dot").classes()).toContain("bad");
    expect(ok.get("a").attributes("href")).toBe("/automationen");
  });

  it("a newer release is announced with the command to run, which can be copied", async () => {
    const writeText = vi.fn(async () => undefined);
    vi.stubGlobal("navigator", { clipboard: { writeText } });
    const { wrapper } = await open();
    const notice = wrapper.get("[data-test=update-notice]");
    expect(notice.text()).toContain("Version 0.2.0 ist verfügbar");
    expect(notice.text()).toContain("sudo confluxius-update");
    await wrapper.get("[data-test=update-copy]").trigger("click");
    await flushPromises();
    expect(writeText).toHaveBeenCalledWith("sudo confluxius-update");
  });

  it("in a container the notice names the new image instead of confluxius-update", async () => {
    const writeText = vi.fn(async () => undefined);
    vi.stubGlobal("navigator", { clipboard: { writeText } });
    const { wrapper } = await open({}, "container");
    const notice = wrapper.get("[data-test=update-notice]");
    expect(notice.text()).toContain("Version 0.2.0 ist verfügbar");
    expect(notice.text()).toContain("docker compose pull && docker compose up -d");
    expect(notice.text()).not.toContain("sudo confluxius-update");
    expect(notice.text()).toContain("Container Manager");
    expect(wrapper.find("[data-test=update-container-hint]").exists()).toBe(true);
    await wrapper.get("[data-test=update-copy]").trigger("click");
    await flushPromises();
    expect(writeText).toHaveBeenCalledWith("docker compose pull && docker compose up -d");
  });

  it("as a service the notice keeps the confluxius-update command", async () => {
    const { wrapper } = await open({}, "service");
    expect(wrapper.get("[data-test=update-notice]").text()).toContain("sudo confluxius-update");
    expect(wrapper.find("[data-test=update-container-hint]").exists()).toBe(false);
  });

  it("no newer release shows no notice", async () => {
    const { wrapper } = await open({
      "GET /api/v1/system/update": reply(200, { ...UPDATE, latest: "0.1.0", newer: false }),
    });
    expect(wrapper.find("[data-test=update-notice]").exists()).toBe(false);
  });

  const status = async (answer: object) => {
    const { wrapper } = await open({ "GET /api/v1/system/update": reply(200, { ...UPDATE, ...answer }) });
    return wrapper;
  };

  it("says that the running version is the newest, and when that was found out", async () => {
    const wrapper = await status({ latest: "0.1.0", newer: false });
    // the time of the browser's zone, so only the shape of it is fixed
    expect(wrapper.get("[data-test=update-status]").text()).toMatch(
      /^Version 0\.1\.0 ist aktuell · geprüft am 6\.12\., \d{2}:00 Uhr$/,
    );
  });

  it("does not call a version current before a check has given a result", async () => {
    const wrapper = await status({ latest: null, newer: false, checked_at: null });
    expect(wrapper.get("[data-test=update-status]").text()).toBe("Noch nicht auf neue Versionen geprüft");
  });

  it("says that the check is switched off", async () => {
    const wrapper = await status({ latest: null, newer: false, checked_at: null, enabled: false });
    expect(wrapper.get("[data-test=update-status]").text()).toBe("Die Prüfung auf neue Versionen ist abgeschaltet");
  });

  it("shows the notice of a newer release alone, and neither of both without an answer", async () => {
    const newer = await status({});
    expect(newer.find("[data-test=update-status]").exists()).toBe(false);
    const { wrapper } = await open({ "GET /api/v1/system/update": reply(503, { detail: "x" }) });
    expect(wrapper.find("[data-test=update-status]").exists()).toBe(false);
  });

  it("the overview itself no longer carries the version line (it sits in the side navigation)", async () => {
    const { wrapper } = await open();
    expect(wrapper.find("[data-test=running-version]").exists()).toBe(false);
  });

  it("a failed update request changes nothing else", async () => {
    const { wrapper } = await open({ "GET /api/v1/system/update": reply(503, { detail: "x" }) });
    expect(wrapper.find("[data-test=update-notice]").exists()).toBe(false);
    expect(tile(wrapper, "cpu").text()).toContain("12,5 %");
    expect(wrapper.find("[data-test='overview-device-m:a']").exists()).toBe(true);
  });

  it("the update status is asked once, without a timer", async () => {
    vi.useFakeTimers();
    const { api } = await open();
    const asked = () => api.fetchMock.mock.calls.filter((c) => c[0] === "/api/v1/system/update").length;
    expect(asked()).toBe(1);
    await vi.advanceTimersByTimeAsync(60000);
    expect(asked()).toBe(1);
  });

  it("the polling stops when the page is left", async () => {
    vi.useFakeTimers();
    const { wrapper, api } = await open();
    const asked = () => api.fetchMock.mock.calls.filter((c) => c[0] === "/api/v1/system").length;
    const before = asked();
    wrapper.unmount();
    await vi.advanceTimersByTimeAsync(20000);
    expect(asked()).toBe(before);
  });

  it("the start page is the overview", async () => {
    mockApi({ "GET /api/v1/ui/start": reply(200, START) });
    setActivePinia(createPinia());
    useSession().token = "tok";
    const router = createAppRouter(createMemoryHistory());
    await router.push("/");
    await router.isReady();
    expect(router.currentRoute.value.fullPath).toBe("/uebersicht");
  });
});

describe("outages in the overview", () => {
  const since = "2026-12-17T10:42:00Z";
  const dach = { id: "dach", name: "Wechselrichter Dach", since, reported: true };

  it("a reported outage stands first, with its beginning, and leads to the devices", async () => {
    const waiting = { ...dach, id: "neu", name: "Stromzähler", reported: false };
    const { wrapper } = await open({
      "GET /api/v1/notifications": reply(200, notifications({ outages: [dach, waiting] })),
    });
    const box = wrapper.get("[data-test=outages]");
    expect(box.text()).toContain("Wechselrichter Dach antwortet nicht");
    expect(box.text()).toContain(new Date(since).toLocaleString("de", { dateStyle: "medium", timeStyle: "short" }));
    expect(box.get("a").attributes("href")).toBe("/geraete");
    expect(box.text()).not.toContain("Stromzähler"); // it is still within the waiting time
    const order = box.element.compareDocumentPosition(tile(wrapper, "cpu").element);
    expect(order & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
  });

  it("a problem with the delivery leads to the notifications", async () => {
    const delivery = { waiting: 1, dropped: 0, last_delivered: null, problem: "notifications_refused" };
    const { wrapper } = await open({ "GET /api/v1/notifications": reply(200, notifications({ delivery })) });
    const note = wrapper.get("[data-test=delivery-problem]");
    expect(note.text()).toContain("Prüfen Sie Thema und Token");
    expect(note.get("a").attributes("href")).toBe("/benachrichtigungen");
  });

  it("without either nothing is there", async () => {
    const { wrapper } = await open();
    expect(wrapper.find("[data-test=outages]").exists()).toBe(false);
    expect(wrapper.find("[data-test=delivery-problem]").exists()).toBe(false);
  });

  it("when only this cannot be read, the rest stays, and no old outage is shown", async () => {
    let fails = false;
    const { wrapper } = await open({
      "GET /api/v1/notifications": () =>
        fails
          ? reply(503, { error: { code: "config_unavailable", message: "x", params: {} } })
          : reply(200, notifications({ outages: [dach] })),
    });
    expect(wrapper.find("[data-test=outages]").exists()).toBe(true);
    fails = true;
    await useNotifications().load();
    await flushPromises();
    expect(wrapper.find("[data-test=outages]").exists()).toBe(false);
    expect(tile(wrapper, "cpu").text()).toContain("12,5 %");
  });
});
