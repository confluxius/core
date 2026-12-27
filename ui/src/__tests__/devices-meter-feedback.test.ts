import { flushPromises, mount } from "@vue/test-utils";
import { createPinia, setActivePinia } from "pinia";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { createMemoryHistory } from "vue-router";
import { createAppRouter } from "../router";
import { useSession } from "../stores/session";
import { language } from "../text";
import DevicesView from "../views/DevicesView.vue";
import { mockApi, reply, START, instance } from "./helpers";

const DEVICES = {
  items: [
    { uid: "d1", integration: "meter", instance: "z", device_key: "k1", name: "EMH 12345678", manufacturer: "EMH", model: "", firmware: "" },
  ],
};
const MESSAGE = {
  format: "sml",
  telegram: "1b1b1b1b01010101",
  telegram_encoding: "hex",
  size: 8,
  values: [{ code: "1-0:1.8.0*255", raw: "15", scaler: 0, unit: 30, point: null, text: false }],
  received_at: "2026-12-12T09:00:05Z",
  dropped: 0,
  failed: 0,
  plugin_version: "1.2.0",
};
const RAW = "GET /api/v1/devices/d1/raw-values";

async function open(feedback: string | null, raws: Response = reply(200, { kind: "message", message: MESSAGE }), plugin = "meter") {
  const api = mockApi({
    "GET /api/v1/devices": reply(200, { items: DEVICES.items.map((d) => ({ ...d, integration: plugin })) }),
    "GET /api/v1/entities": reply(200, { items: [] }),
    "GET /api/v1/states": reply(200, { items: [] }),
    "GET /api/v1/integrations": reply(200, {
      items: [{ id: "z", plugin, state: "running", profile_check_state: "not_required", feedback }],
    }),
    "GET /api/v1/ui/start": reply(200, START),
    [RAW]: raws,
  });
  const pinia = createPinia();
  setActivePinia(pinia);
  useSession().token = "tok";
  const router = createAppRouter(createMemoryHistory());
  await router.push("/geraete");
  await router.isReady();
  const wrapper = mount(DevicesView, { global: { plugins: [pinia, router] } });
  await flushPromises();
  return { wrapper, api };
}

async function dialog(raws?: Response) {
  const opened = await open("message", raws);
  await opened.wrapper.get("[data-test=meter-feedback-d1]").trigger("click");
  await flushPromises();
  return opened;
}

const preview = (wrapper: Awaited<ReturnType<typeof dialog>>["wrapper"]) => wrapper.get("[data-test=feedback-preview]").text();

beforeEach(() => {
  sessionStorage.clear();
  localStorage.clear();
  language.value = "de";
});
afterEach(() => vi.unstubAllGlobals());

describe("the feedback on an electricity meter", () => {
  it("is offered only for a device that reports a message", async () => {
    const meter = (await open("message")).wrapper;
    expect(meter.find("[data-test=meter-feedback-d1]").exists()).toBe(true);
    expect(meter.find("[data-test=profile-feedback-d1]").exists()).toBe(false);
    expect((await open(null)).wrapper.find("[data-test=meter-feedback-d1]").exists()).toBe(false);
  });

  it("loads once and attaches the telegram, also when the meter works", async () => {
    const { wrapper, api } = await dialog();
    expect(instance(wrapper.get("[data-test=feedback-verdict-works]").element, HTMLInputElement).checked).toBe(true);
    expect(instance(wrapper.get("[data-test=feedback-telegram]").element, HTMLInputElement).checked).toBe(true);
    expect(preview(wrapper)).toContain("1-0:1.8.0*255 = 15 Wh");
    expect(preview(wrapper)).toContain("Plugin: meter 1.2.0");
    expect(preview(wrapper)).toContain("1b 1b 1b 1b 01 01 01 01");
    expect(preview(wrapper)).not.toContain("12345678");
    await wrapper.get("[data-test=feedback-verdict-fails]").setValue(true);
    await wrapper.get("[data-test=feedback-telegram]").setValue(false);
    expect(preview(wrapper)).not.toContain("1b 1b 1b 1b");
    expect(api.calls.filter((c) => c.key === RAW)).toHaveLength(1);
  });

  it("says that there was no telegram yet", async () => {
    const { wrapper } = await dialog(reply(200, { kind: "message", message: null }));
    expect(wrapper.get("[data-test=meter-none]").text()).toContain("Telegramm");
  });

  it("says when loading fails", async () => {
    const { wrapper } = await dialog(reply(500, { error: { code: "internal", message: "x" } }));
    expect(wrapper.find("[data-test=feedback-raws-failed]").exists()).toBe(true);
    expect(preview(wrapper)).not.toContain("Telegramm");
    expect(wrapper.find("[data-test=meter-none]").exists()).toBe(false);
  });

  it("speaks of the device where the plugin is no meter", async () => {
    const { wrapper } = await open("message", undefined, "fronius");
    const button = wrapper.get("[data-test=meter-feedback-d1]");
    expect(button.text()).toBe("Rückmeldung zum Gerät geben");
    await button.trigger("click");
    await flushPromises();
    const shown = wrapper.get("[data-test=feedback-dialog]").text();
    expect(shown).toContain("Antworten des Geräts beilegen");
    expect(shown).not.toMatch(/Stromzähler|Telegramm beilegen/);
  });
});
