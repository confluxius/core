import { flushPromises, mount, RouterLinkStub, type VueWrapper } from "@vue/test-utils";
import { createPinia, setActivePinia } from "pinia";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { copyText } from "../clipboard";
import { useDevices } from "../stores/devices";
import { listValues } from "../stores/display";
import { useSession } from "../stores/session";
import { language, t } from "../text";
import DevicesView from "../views/DevicesView.vue";
import { mockApi, reply } from "./helpers";

vi.mock("../clipboard", () => ({ copyText: vi.fn(async () => true) }));
vi.mock("../stores/display", async (original) => {
  const real = await original<typeof import("../stores/display")>();
  return { ...real, listValues: vi.fn(real.listValues) };
});

const device = (uid: string, name: string, extra: Record<string, unknown> = {}) => ({
  uid, integration: "meter", device_key: uid, name, manufacturer: "EMH", model: "eHZ", firmware: null,
  instance: `i_${uid}`, orphaned: false, ...extra,
});
const entity = (device_uid: string, id: string, unit: string | null, extra: Record<string, unknown> = {}) => ({
  uid: `${device_uid}:${id}`, entity_id: `sensor.${id}`, device_uid, point: id, entity_type: "sensor", unit,
  measurement_class: null, ...extra,
});
const state = (entity_uid: string, value: string | null, quality = "valid") => ({
  entity_uid, value_type: "decimal", value, received_at: "2026-11-27T07:12:00Z", quality, flags: [],
});

const DEVICES = {
  items: [
    device("a", "Netz"), // locked: it stands in the configuration file
    device("b", "Garage"),
    device("leer", "Noch ohne Werte"),
    device("alt", "Entfernt", { orphaned: true, instance: null }),
  ],
};
const ENTITIES = {
  items: [
    entity("a", "a_power", "W", { name_text: "Leistung" }),
    entity("a", "a_energy", "kWh", { name_text: "Bezug", name: "Mein Zähler" }),
    entity("a", "a_limit", "W", { name_text: "Grenze" }),
    entity("a", "a_gone", "W", { name_text: "Weg", orphaned: true }),
    entity("b", "b_power", "W", { name_text: "Leistung" }),
    entity("leer", "leer_old", "W", { orphaned: true }),
    entity("alt", "alt_power", "W"),
  ],
};
const STATES = {
  items: [state("a:a_power", "-1240"), state("a:a_limit", "500", "unavailable"), state("b:b_power", "3")],
};
const INTEGRATIONS = {
  items: [
    { id: "i_a", plugin: "meter", state: "running", editable: false },
    { id: "i_b", plugin: "meter", state: "running", editable: true },
    { id: "i_leer", plugin: "meter", state: "running", editable: true },
  ],
};

let mounted: VueWrapper | null = null;

async function open() {
  mockApi({
    "GET /api/v1/devices": reply(200, DEVICES),
    "GET /api/v1/entities": reply(200, ENTITIES),
    "GET /api/v1/states": reply(200, STATES),
    "GET /api/v1/integrations": reply(200, INTEGRATIONS),
  });
  const pinia = createPinia();
  setActivePinia(pinia);
  useSession().token = "tok";
  await useDevices().loadAll();
  mounted = mount(DevicesView, { global: { plugins: [pinia], stubs: { RouterLink: RouterLinkStub, DeviceActions: true } } });
  await flushPromises();
  return mounted;
}

type Page = Awaited<ReturnType<typeof open>>;
const get = (w: Page, id: string) => w.get(`[data-test='${id}']`);
/** The button "All values" of a device (DeviceActions is a stub here; it only sends the event). */
async function unfold(w: Page, uid: string): Promise<void> {
  const actions = w.findAllComponents({ name: "DeviceActions" }).find((c) => {
    const device: unknown = c.props("device");
    return typeof device === "object" && device !== null && "uid" in device && device.uid === uid;
  });
  if (!actions) throw new Error(`no actions for ${uid}`);
  actions.vm.$emit("toggle-values");
  await flushPromises();
}
const row = (w: Page, id: string) => get(w, `id-row-sensor.${id}`).text().replaceAll(/\s+/g, " ");
async function copy(w: Page, id: string): Promise<void> {
  await get(w, `copy-sensor.${id}`).trigger("click");
  await flushPromises();
}
const status = (w: Page, id: string) => get(w, `copy-status-sensor.${id}`).text();
/** As `copy`, for fake timers: `flushPromises` waits on a timer of its own. */
async function copy2(w: Page, id: string): Promise<void> {
  await get(w, `copy-sensor.${id}`).trigger("click");
  await vi.advanceTimersByTimeAsync(0);
}
async function fold(w: Page, uid: string): Promise<void> {
  await get(w, `ids-close-${uid}`).trigger("click");
  await flushPromises();
}

beforeEach(() => {
  sessionStorage.clear();
  localStorage.clear();
  language.value = "de";
  vi.mocked(copyText).mockReset().mockResolvedValue(true);
  vi.mocked(listValues).mockClear();
});
afterEach(() => {
  mounted?.unmount();
  mounted = null;
  vi.unstubAllGlobals();
});

describe("the values and ids of a device", () => {
  it("is closed until \u201eAlle Werte\u201c opens it, in a box with the name of the device", async () => {
    const w = await open();
    expect(w.findAll("[data-test^='ids-']")).toHaveLength(0);
    expect(w.text()).not.toContain("sensor.");
    await unfold(w, "a");
    expect(get(w, "ids-a").get(".title").text()).toBe("„Netz“: alle Werte");
    expect(w.find("[data-test='ids-b']").exists()).toBe(false);
  });

  it("closes with Esc as with \u201eSchließen\u201c", async () => {
    const w = await open();
    await unfold(w, "a");
    await get(w, "ids-a").trigger("keydown", { key: "Escape" });
    await flushPromises();
    expect(w.find("[data-test='ids-a']").exists()).toBe(false);
  });

  it("lists name, value and id", async () => {
    const w = await open();
    await unfold(w, "a");
    expect(row(w, "a_power")).toContain("Leistung");
    expect(row(w, "a_power")).toContain("−1.240 W");
    expect(row(w, "a_power")).toContain("sensor.a_power");
    const cells = (id: string) => ["name", "figure"].map((c) => get(w, `id-row-sensor.${id}`).get(`.${c}`).text());
    expect(cells("a_energy")).toEqual(["Mein Zähler", "–"]);
    expect(cells("a_limit")).toEqual(["Grenze", "–"]);
    expect(row(w, "a_limit")).not.toContain("500");
    expect(w.find("[data-test='id-row-sensor.a_gone']").exists()).toBe(false);
    expect(w.find("[data-test='id-row-sensor.b_power']").exists()).toBe(false); // still closed
    expect(get(w, "ids-a").get("[data-test=ids-help]").text()).toContain("Basisthema/Kennung");
  });

  it("stays open and follows new values", async () => {
    const w = await open();
    await unfold(w, "a");
    useDevices().apply({ event: "state", data: state("a:a_power", "-900") });
    await flushPromises();
    expect(w.find("[data-test='ids-a']").exists()).toBe(true);
    expect(row(w, "a_power")).toContain("−900 W");
  });

  it("closes again", async () => {
    const w = await open();
    await unfold(w, "a");
    await fold(w, "a");
    expect(w.text()).not.toContain("sensor.");
  });

  it("copies exactly the id", async () => {
    const w = await open();
    await unfold(w, "a");
    expect(status(w, "a_power")).toBe("");
    expect(get(w, "copy-sensor.a_power").attributes("aria-label")).toBe("Kennung sensor.a_power kopieren");
    await copy(w, "a_power");
    expect(copyText).toHaveBeenCalledWith("sensor.a_power");
    expect(status(w, "a_power")).toBe("Kopiert");
  });

  it("only the last copy is marked, also across devices", async () => {
    const w = await open();
    await unfold(w, "a");
    await unfold(w, "b");
    await copy(w, "a_power");
    await copy(w, "a_energy");
    expect(status(w, "a_power")).toBe("");
    expect(status(w, "a_energy")).toBe("Kopiert");
    await copy(w, "b_power");
    expect(status(w, "a_energy")).toBe("");
    expect(status(w, "b_power")).toBe("Kopiert");
  });

  it("never claims a copy that failed", async () => {
    vi.mocked(copyText).mockResolvedValue(false);
    const w = await open();
    await unfold(w, "a");
    await copy(w, "a_power");
    expect(status(w, "a_power")).toBe(t("devices.ids.copy_failed"));
    expect(status(w, "a_power")).toContain("Markiere");
  });

  it("works out no rows while it is closed", async () => {
    const w = await open();
    useDevices().apply({ event: "state", data: state("a:a_power", "-900") });
    await flushPromises();
    expect(listValues).not.toHaveBeenCalled();
    await unfold(w, "a");
    expect(listValues).toHaveBeenCalled();
  });

  it.each([true, false])("the message about a copy goes again by itself (copied: %s)", async (ok) => {
    vi.mocked(copyText).mockResolvedValue(ok);
    const w = await open();
    await unfold(w, "a");
    vi.useFakeTimers();
    try {
      await copy2(w, "a_power");
      await vi.advanceTimersByTimeAsync(9000);
      await copy2(w, "a_energy"); // a later copy gets its own full time
      await vi.advanceTimersByTimeAsync(9000);
      expect(status(w, "a_energy")).not.toBe("");
      await vi.advanceTimersByTimeAsync(1500);
      expect(status(w, "a_energy")).toBe("");
    } finally {
      vi.useRealTimers();
    }
  });

  it("closing the list takes its message with it, another list keeps its own", async () => {
    const w = await open();
    await unfold(w, "a");
    await unfold(w, "b");
    await copy(w, "b_power");
    await fold(w, "a");
    expect(status(w, "b_power")).toBe("Kopiert");
    await fold(w, "b");
    await unfold(w, "b");
    expect(status(w, "b_power")).toBe("");
  });

  it("a device without values has no list", async () => {
    const w = await open();
    expect(w.find("[data-device='leer']").exists()).toBe(true);
    expect(w.find("[data-test='ids-leer']").exists()).toBe(false);
  });
});

it("leads from the name of a value to its course", async () => {
  const w = await open();
  await unfold(w, "a");
  const targets = (id: string) => w.findAllComponents(RouterLinkStub).filter((c) => c.attributes("data-test") === id);
  const query = { zeige: "messwerte", ansicht: "tag", werte: "sensor.a_power" };
  const [listed] = targets("course-sensor.a_power");
  expect(listed?.props("to")).toEqual({ name: "energy", query });
  expect(listed?.attributes("aria-label")).toBe("Verlauf von Leistung");
  expect(targets("course-a-a_power")[0]?.props("to")).toEqual({ name: "energy", query });
  expect(targets("course-a-sum:power")).toEqual([]);
});
