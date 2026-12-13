import { flushPromises, mount } from "@vue/test-utils";
import { createPinia, setActivePinia } from "pinia";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { createMemoryHistory } from "vue-router";
import { createAppRouter } from "../router";
import { useSession } from "../stores/session";
import { language } from "../text";
import DevicesView from "../views/DevicesView.vue";
import { mockApi, nth, reply, START } from "./helpers";

const DEVICES = {
  items: [
    { uid: "meter:a", integration: "meter", device_key: "AABB", name: "Hof", manufacturer: "", model: "", firmware: "", instance: "hof", orphaned: false },
    { uid: "meter:b", integration: "meter", device_key: "CCDD", name: "Aus YAML", manufacturer: "", model: "", firmware: "", instance: "zaehler_yaml", orphaned: false },
  ],
};
const INTEGRATIONS = {
  items: [
    { id: "hof", plugin: "meter", state: "running", editable: true },
    { id: "zaehler_yaml", plugin: "meter", state: "running", editable: false },
  ],
};
const DETAILS = { id: "hof", revision: 7, plugin: "meter", address: "3", title: "Hof", entities: {} };
const out = (uid: string, key: string, instance: string, deviceKey: string, editable: boolean, extra: Record<string, unknown> = {}) => ({
  device_uid: uid,
  device_key: deviceKey,
  instance,
  key,
  kind: "switch",
  editable,
  attached_choices: ["light", "socket", "door", "other"],
  settings: { allowed: false, attached: null, confirm: false, name: "" },
  withdrawn: false,
  blocked: null,
  values: [],
  ...extra,
});
const OWN = out("meter:a", "relay_0", "hof", "AABB", true);
const YAML = out("meter:b", "relay_0", "zaehler_yaml", "CCDD", false, {
  settings: { allowed: true, attached: "socket", confirm: false, name: "" },
});
const OUTPUTS = { control_active: true, items: [OWN, YAML] };
const PATCH = "PATCH /api/v1/integrations/hof";
const ok = (revision: number) => reply(200, { ok: true, state: null, revision, restart_required: false });

function sequence(...items: (() => Response)[]) {
  let i = 0;
  return () => nth(items, Math.min(i++, items.length - 1))();
}

async function open(extra: Record<string, unknown> = {}, role: "operator" | "viewer" = "operator") {
  const api = mockApi({
    "GET /api/v1/ui/start": reply(200, { ...START, restart_available: true }),
    "GET /api/v1/devices": reply(200, DEVICES),
    "GET /api/v1/entities": reply(200, { items: [] }),
    "GET /api/v1/states": reply(200, { items: [] }),
    "GET /api/v1/integrations": reply(200, INTEGRATIONS),
    "GET /api/v1/outputs": reply(200, OUTPUTS),
    "GET /api/v1/integrations/hof": reply(200, DETAILS),
    "GET /api/v1/exports": reply(200, { revision: 7, items: [] }),
    "GET /api/v1/outputs?device=meter%3Aa": reply(200, { control_active: true, items: [OWN] }),
    ...(extra as Record<string, Response>),
  });
  const pinia = createPinia();
  setActivePinia(pinia);
  const session = useSession();
  session.token = "tok";
  session.role = role;
  const router = createAppRouter(createMemoryHistory());
  await router.push("/geraete");
  await router.isReady();
  const wrapper = mount(DevicesView, { global: { plugins: [pinia, router] } });
  await flushPromises();
  return { wrapper, api };
}

const patches = (api: ReturnType<typeof mockApi>) => api.calls.filter((c) => c.key === PATCH);

async function release(wrapper: ReturnType<typeof mount>) {
  await wrapper.get("[data-test='edit-meter:a']").trigger("click");
  await flushPromises();
  await wrapper.get("[data-test=output-attached-relay_0]").setValue("socket");
  await wrapper.get("[data-test=output-allow-relay_0]").setValue(true);
}

beforeEach(() => {
  sessionStorage.clear();
  localStorage.clear();
  language.value = "de";
});
afterEach(() => vi.unstubAllGlobals());

describe("outputs in the edit dialog", () => {
  it("saves outputs first, then the rest on the new revision", async () => {
    const { wrapper, api } = await open({ [PATCH]: sequence(() => ok(8), () => ok(9)) });
    await release(wrapper);
    await wrapper.get("[data-test=edit-title]").setValue("Neu");
    await wrapper.get("[data-test=save-edit]").trigger("click");
    await flushPromises();
    expect(patches(api)).toHaveLength(2);
    expect(nth(patches(api), 0).body).toEqual({
      base_revision: 7,
      changes: { outputs: { AABB: { relay_0: { allowed: true, attached: "socket", confirm: false, name: "" } } } },
    });
    expect(nth(patches(api), 1).body).toEqual({ base_revision: 8, changes: { title: "Neu" } });
  });

  it("saves only the outputs when nothing else changed", async () => {
    const { wrapper, api } = await open({ [PATCH]: ok(8) });
    await release(wrapper);
    await wrapper.get("[data-test=save-edit]").trigger("click");
    await flushPromises();
    expect(patches(api)).toHaveLength(1);
    expect(Object.keys((nth(patches(api), 0).body as { changes: object }).changes)).toEqual(["outputs"]);
    expect(wrapper.find("form").exists()).toBe(false);
  });

  it("stops after a failing outputs save", async () => {
    const { wrapper, api } = await open({
      [PATCH]: reply(422, {
        error: { code: "invalid_parameter", params: { name: "changes.outputs.AABB.relay_0.attached" }, message: "x" },
      }),
    });
    await release(wrapper);
    await wrapper.get("[data-test=edit-title]").setValue("Neu");
    await wrapper.get("[data-test=save-edit]").trigger("click");
    await flushPromises();
    expect(patches(api)).toHaveLength(1);
    expect(wrapper.get("[data-test=output-error-relay_0]").text()).toBeTruthy();
    expect(wrapper.find("form").exists()).toBe(true);
  });

  it("says outputs are saved when the rest fails", async () => {
    const { wrapper, api } = await open({
      [PATCH]: sequence(() => ok(8), () => reply(409, { error: { code: "stale_revision", params: {}, message: "x" } })),
    });
    await release(wrapper);
    await wrapper.get("[data-test=edit-title]").setValue("Neu");
    await wrapper.get("[data-test=save-edit]").trigger("click");
    await flushPromises();
    expect(patches(api)).toHaveLength(2);
    expect(wrapper.get("[data-test=action-error]").text()).toContain("„Schalten“ ist gespeichert, der Rest nicht");
  });

  it("a yaml device offers a read only view of its outputs", async () => {
    const { wrapper, api } = await open();
    await wrapper.get("[data-test='outputs-meter:b']").trigger("click");
    await flushPromises();
    expect(wrapper.get("[data-test=output-where]").text()).toContain(
      "integrations → zaehler_yaml → devices → CCDD → outputs",
    );
    expect(wrapper.get("[data-test=output-allow-relay_0]").attributes("disabled")).toBeDefined();
    expect(api.calls.some((c) => c.key === "GET /api/v1/outputs?device=meter%3Ab")).toBe(false);
    expect(wrapper.find("[data-test='outputs-meter:a']").exists()).toBe(false);
  });

  it("a viewer sees no switching section", async () => {
    const { wrapper, api } = await open({}, "viewer");
    expect(wrapper.find("[data-test='outputs-meter:b']").exists()).toBe(false);
    // a viewer has no edit button at all, so the releases are never read for them
    expect(wrapper.find("[data-test='edit-meter:a']").exists()).toBe(false);
    expect(wrapper.find("[data-test=output-settings]").exists()).toBe(false);
    expect(api.calls.some((c) => c.key.startsWith("GET /api/v1/outputs?device="))).toBe(false);
  });

  it("says so when the releases cannot be read", async () => {
    const { wrapper } = await open({
      "GET /api/v1/outputs?device=meter%3Aa": reply(503, { error: { code: "unavailable", params: {}, message: "x" } }),
    });
    await wrapper.get("[data-test='edit-meter:a']").trigger("click");
    await flushPromises();
    expect(wrapper.find("[data-test=output-settings]").exists()).toBe(false);
    expect(wrapper.get("[data-test=outputs-unreadable]").text()).toContain("ließen sich nicht lesen");
    expect(wrapper.find("[data-test=save-edit]").exists()).toBe(true);
  });
});
