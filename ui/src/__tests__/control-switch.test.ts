import { flushPromises, mount } from "@vue/test-utils";
import { createPinia, setActivePinia } from "pinia";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import MasterView from "../views/MasterView.vue";
import { useSession } from "../stores/session";
import { language } from "../text";
import { masterDoc, mockApi, nth, reply, ZONES } from "./helpers";

const CONTROL = "GET /api/v1/control";
const PUT_CONTROL = "PUT /api/v1/control";
const doc = (extra: Record<string, unknown> = {}) => ({
  active: false, source: "version", editable: true, revision: 4, unsaved_off: false, ...extra,
});
const err = (code: string, extra: Record<string, unknown> = {}) => ({
  error: { code, params: {}, message: "x" }, ...extra,
});

async function open(routes: Record<string, unknown>, role: "operator" | "viewer" = "operator") {
  const api = mockApi({
    "GET /api/v1/config/master": reply(200, masterDoc()),
    "GET /api/v1/config/timezones": reply(200, ZONES),
    "GET /api/v1/devices": reply(200, { items: [] }),
    "GET /api/v1/entities": reply(200, { items: [] }),
    "GET /api/v1/states": reply(200, { items: [] }),
    "GET /api/v1/integrations": reply(200, { items: [] }),
    "GET /api/v1/outputs": reply(200, { control_active: false, items: [] }),
    ...(routes as Record<string, Response>),
  });
  const pinia = createPinia();
  setActivePinia(pinia);
  const session = useSession();
  session.token = "tok";
  session.role = role;
  const wrapper = mount(MasterView, { global: { plugins: [pinia] } });
  await flushPromises();
  return { wrapper, api };
}

const puts = (api: ReturnType<typeof mockApi>) => api.calls.filter((c) => c.key === PUT_CONTROL);
const pressed = (w: ReturnType<typeof mount>, which: "on" | "off") =>
  w.get(`[data-test=control-${which}]`).attributes("aria-pressed");

beforeEach(() => {
  sessionStorage.clear();
  language.value = "de";
});
afterEach(() => vi.unstubAllGlobals());

describe("master switch for control", () => {
  it("shows the switch as it stands and switches it on", async () => {
    const { wrapper, api } = await open({
      [CONTROL]: reply(200, doc()),
      [PUT_CONTROL]: reply(200, { ok: true, state: null, revision: 5, restart_required: false }),
    });
    expect(wrapper.get("[data-test=control-switch] legend").text()).toBe("Steuerung");
    expect(pressed(wrapper, "off")).toBe("true");
    expect(pressed(wrapper, "on")).toBe("false");
    expect(wrapper.text()).toContain("ein fahrender Rollladen hält dadurch nicht an");
    expect(wrapper.text()).toContain("keine Sperre gegen wiederholte Anmeldeversuche");
    // the interface runs over HTTPS in the home network
    expect(wrapper.text()).not.toContain("TLS");
    await wrapper.get("[data-test=control-on]").trigger("click");
    await flushPromises();
    expect(puts(api)).toHaveLength(1);
    expect(nth(puts(api), 0).body).toEqual({ base_revision: 4, active: true });
  });

  it("a viewer sees the switch but cannot change it", async () => {
    const { wrapper, api } = await open({ [CONTROL]: reply(200, doc()) }, "viewer");
    expect(wrapper.get("[data-test=control-on]").attributes("disabled")).toBeDefined();
    expect(wrapper.get("[data-test=control-off]").attributes("disabled")).toBeDefined();
    expect(wrapper.text()).toContain("Nur ein Operator kann die Steuerung umschalten.");
    await wrapper.get("[data-test=control-on]").trigger("click");
    expect(puts(api)).toHaveLength(0);
  });

  it("a switch from the yaml file is shown only, with where to change it", async () => {
    const { wrapper } = await open({ [CONTROL]: reply(200, doc({ source: "yaml", editable: false, active: true })) });
    expect(wrapper.get("[data-test=control-on]").attributes("disabled")).toBeDefined();
    expect(pressed(wrapper, "on")).toBe("true");
    expect(wrapper.text()).toContain("Steht in der Konfigurationsdatei unter control.");
  });

  it("says when off is not saved", async () => {
    const { wrapper, api } = await open({
      [CONTROL]: reply(200, doc({ active: true })),
      [PUT_CONTROL]: reply(503, err("config_unavailable", { control_off_unsaved: true })),
    });
    await wrapper.get("[data-test=control-off]").trigger("click");
    await flushPromises();
    expect(wrapper.text()).toContain("Die Steuerung ist aus, das ist aber nicht gespeichert.");
    expect(api.calls.filter((c) => c.key === CONTROL).length).toBe(2);
  });

  it("reads the switch again after any refusal", async () => {
    let n = 0;
    const { wrapper, api } = await open({
      [CONTROL]: () => reply(200, ++n === 1 ? doc() : doc({ active: true, revision: 6 })),
      [PUT_CONTROL]: reply(409, err("stale_revision")),
    });
    await wrapper.get("[data-test=control-on]").trigger("click");
    await flushPromises();
    expect(api.calls.filter((c) => c.key === CONTROL).length).toBe(2);
    expect(pressed(wrapper, "on")).toBe("true");
    expect(wrapper.text()).toContain("Die Konfiguration wurde inzwischen geändert.");
  });

  it("master data saved after switching uses the new revision and keeps the unsaved name", async () => {
    const { wrapper, api } = await open({
      [CONTROL]: reply(200, doc()),
      [PUT_CONTROL]: reply(200, { ok: true, state: null, revision: 5, restart_required: false }),
      "PUT /api/v1/config/master": reply(200, { ok: true, revision: 6, restart_required: false }),
    });
    await wrapper.get("#master-name").setValue("Neuer Name");
    await wrapper.get("[data-test=control-on]").trigger("click");
    await flushPromises();
    expect((wrapper.get("#master-name").element as HTMLInputElement).value).toBe("Neuer Name");
    await wrapper.get("form").trigger("submit");
    await flushPromises();
    const save = api.calls.find((c) => c.key === "PUT /api/v1/config/master");
    expect((save?.body as { base_revision: number }).base_revision).toBe(5);
  });

  it("a diagnose mode platform says it is not available", async () => {
    const { wrapper } = await open({ [CONTROL]: reply(503, err("config_unavailable")) });
    expect(wrapper.text()).toContain("Gerade nicht verfügbar");
    expect(wrapper.get("[data-test=control-on]").attributes("disabled")).toBeDefined();
  });
});
