import { flushPromises, mount, type VueWrapper } from "@vue/test-utils";
import { createPinia, setActivePinia } from "pinia";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { createMemoryHistory } from "vue-router";
import type { BatteryGroupDoc } from "../api/types";
import { createAppRouter } from "../router";
import { useSession } from "../stores/session";
import { language } from "../text";
import BatteryGroupView from "../views/BatteryGroupView.vue";
import { mockApi, reply, START } from "./helpers";

const GET = "GET /api/v1/battery-groups/bank";
const NOW = new Date(2026, 11, 28, 14, 30, 0);
const at = (hour: number, minute: number) => new Date(2026, 11, 28, hour, minute, 0).toISOString();

const DOC: BatteryGroupDoc = {
  name: "Victron-Speicher",
  level: "warning",
  level_since: at(14, 5),
  soc: "68.0",
  remaining: "272.00",
  capacity: "400.00",
  reference: { name: "SmartShunt", value: "81.0" },
  deviation: "13.0",
  gaps: [],
  batteries: [
    { name: "Power Queen 1", soc: "68", remaining: "68.0", capacity: "100", capacity_typed: false, cell_delta: "0.012", measured_at: at(14, 29) },
    { name: "Nachtspeicher", soc: "67", remaining: "67.1", capacity: "100", capacity_typed: true, cell_delta: null, measured_at: at(12, 0) },
  ],
};

let mounted: VueWrapper | null = null;

async function open(doc: Partial<BatteryGroupDoc> | Response = {}, role: "operator" | "viewer" = "operator") {
  let answer = doc instanceof Response ? doc : reply(200, { ...DOC, ...doc });
  const api = mockApi({ "GET /api/v1/ui/start": reply(200, START), [GET]: () => answer.clone() });
  const pinia = createPinia();
  setActivePinia(pinia);
  const session = useSession();
  session.token = "tok";
  session.role = role;
  const router = createAppRouter(createMemoryHistory());
  await router.push("/geraete/batteriegruppe/bank");
  await router.isReady();
  mounted = mount(BatteryGroupView, { global: { plugins: [pinia, router] } });
  await flushPromises();
  return { wrapper: mounted, api, answerWith: (next: Response) => (answer = next) };
}
const get = (w: VueWrapper, name: string) => w.get(`[data-test='${name}']`);
const has = (w: VueWrapper, name: string) => w.find(`[data-test='${name}']`).exists();

beforeEach(() => {
  vi.useFakeTimers({ now: NOW, toFake: ["setInterval", "clearInterval", "setTimeout", "clearTimeout", "Date"] });
  language.value = "de";
});
afterEach(() => {
  mounted?.unmount();
  mounted = null;
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

describe("the page of a battery group", () => {
  it("shows group, shunt and deviation", async () => {
    const { wrapper } = await open();
    expect(wrapper.get("h1").text()).toBe("Victron-Speicher");
    expect(get(wrapper, "level").text()).toBe("Warnung seit 14:05 Uhr");
    expect(get(wrapper, "group-soc").text()).toBe("68 %");
    expect(get(wrapper, "group-charge").text()).toBe("272 von 400 Ah");
    expect(get(wrapper, "reference").text()).toContain("SmartShunt");
    expect(get(wrapper, "reference").text()).toContain("81 %");
    expect(get(wrapper, "deviation").text()).toBe("+13 Prozentpunkte: Das Strommessgerät am Batteriekabel (Shunt) zeigt mehr als die Akkus.");
  });

  it("writes less and equal in words", async () => {
    const less = await open({ deviation: "-6.5", level: "hint" });
    expect(get(less.wrapper, "deviation").text()).toBe("−6,5 Prozentpunkte: Das Strommessgerät am Batteriekabel (Shunt) zeigt weniger als die Akkus.");
    expect(get(less.wrapper, "level").text()).toContain("Hinweis");
    less.wrapper.unmount();
    const same = await open({ deviation: "0.0", level: "ok" });
    expect(get(same.wrapper, "deviation").text()).toBe("0 Prozentpunkte: Beide zeigen gleich viel.");
    expect(get(same.wrapper, "level").text()).toBe("In Ordnung");
  });

  it("names what pauses the comparison", async () => {
    const { wrapper } = await open({
      soc: null, remaining: null, capacity: null, deviation: null, level: "ok",
      gaps: [
        { name: "Power Queen 3", gap: "old", since: at(14, 20) },
        { name: null, gap: "missing", since: null },
        { name: "SmartShunt", gap: "implausible", since: at(14, 29) },
      ],
    });
    const text = get(wrapper, "gaps").text();
    expect(text).toContain("Vergleich pausiert");
    expect(text).toContain("Power Queen 3 liefert seit 14:20 Uhr keine Werte.");
    expect(text).toContain("Ein Gerät der Gruppe ist nicht mehr vorhanden.");
    expect(text).toContain("SmartShunt");
    expect(get(wrapper, "group-soc").text()).toBe("nicht verfügbar");
    expect(has(wrapper, "deviation")).toBe(false);
  });

  it("leaves out what is not there", async () => {
    const { wrapper } = await open({
      reference: null, deviation: null, level: "ok",
      batteries: DOC.batteries.map((b) => ({ ...b, cell_delta: null })),
      gaps: [{ name: "Nachtspeicher", gap: "invalid", since: null }],
    });
    for (const name of ["reference", "deviation", "level"]) expect(has(wrapper, name)).toBe(false);
    expect(wrapper.text()).not.toContain("Zellspreizung");
    expect(wrapper.text()).not.toContain("Vergleich");
  });

  it("lists every battery with its age and marks a typed capacity", async () => {
    const { wrapper } = await open();
    const [first, second] = wrapper.findAll("[data-test='battery']").map((r) => r.text());
    expect(first).toContain("0,012 V");
    expect(first).toContain("vor 1 Min.");
    expect(first).not.toContain("eingetragen");
    expect(second).toContain("eingetragen");
    expect(second).toContain("vor 2 Std.");
  });

  it("names the day of a level from before today", async () => {
    const { wrapper } = await open({ level_since: new Date(2026, 11, 26, 9, 7).toISOString() });
    expect(get(wrapper, "level").text()).toBe("Warnung seit 26.12., 09:07 Uhr");
  });

  it("refreshes every 30 seconds and stops when left", async () => {
    const { wrapper, api, answerWith } = await open();
    answerWith(reply(200, { ...DOC, soc: "69.0" }));
    await vi.advanceTimersByTimeAsync(30_000);
    expect(get(wrapper, "group-soc").text()).toBe("69 %");
    answerWith(reply(503, { error: { code: "x", message: "" } }));
    await vi.advanceTimersByTimeAsync(30_000);
    expect(has(wrapper, "lost")).toBe(true);
    const count = api.calls.length;
    wrapper.unmount();
    mounted = null;
    await vi.advanceTimersByTimeAsync(120_000);
    expect(api.calls).toHaveLength(count);
  });

  it("asks again soon while a new group has not calculated yet", async () => {
    const { wrapper, answerWith } = await open({ soc: null, remaining: null, capacity: null, deviation: null, level: null });
    answerWith(reply(200, DOC));
    await vi.advanceTimersByTimeAsync(2_000);
    expect(get(wrapper, "group-soc").text()).toBe("68 %");
  });

  it("offers changing to an operator only", async () => {
    const operator = await open();
    expect(get(operator.wrapper, "edit").attributes("href")).toBe("/geraete/batteriegruppe/bank/aendern");
    operator.wrapper.unmount();
    const viewer = await open({}, "viewer");
    expect(has(viewer.wrapper, "edit")).toBe(false);
  });

  it("says that a group does not exist", async () => {
    const { wrapper } = await open(reply(404, { error: { code: "not_found", message: "" } }));
    expect(get(wrapper, "missing").text()).not.toBe("");
  });
});
