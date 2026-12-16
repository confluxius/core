import { flushPromises, mount } from "@vue/test-utils";
import { createPinia, setActivePinia } from "pinia";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import MasterEditor from "../components/MasterEditor.vue";
import { useSession } from "../stores/session";
import { language, translateIssue } from "../text";
import { masterDoc, mockApi, reply, START, ZONES, defined, instance, type Routes, readPath } from "./helpers";

const GET = "GET /api/v1/config/master";
const PUT = "PUT /api/v1/config/master";
const ZONE_LIST = "GET /api/v1/config/timezones";

let asViewer = false;

async function open(routes: Routes, props: Record<string, unknown> = {}) {
  const api = mockApi({ [ZONE_LIST]: reply(200, ZONES), ...routes });
  const pinia = createPinia();
  setActivePinia(pinia);
  useSession().token = "tok";
  if (asViewer) useSession().role = "viewer";
  const wrapper = mount(MasterEditor, { props, global: { plugins: [pinia] } });
  await flushPromises();
  return { wrapper, api };
}

async function submit(wrapper: ReturnType<typeof mount>) {
  await wrapper.get("form").trigger("submit");
  await flushPromises();
}

beforeEach(() => {
  asViewer = false;
  sessionStorage.clear();
  localStorage.clear();
  language.value = "de";
});
afterEach(() => vi.unstubAllGlobals());

describe("master data editor", () => {
  it("the browser settings sit outside the form and say they apply at once", async () => {
    const { wrapper } = await open({ [GET]: reply(200, masterDoc()) });
    expect(wrapper.find("form [data-test=browser-group]").exists()).toBe(false);
    expect(wrapper.get("[data-test=browser-group]").text()).toContain("sofort");
  });

  it("the name of the plant is required", async () => {
    const { wrapper, api } = await open({ [GET]: reply(200, masterDoc()) });
    await wrapper.get("#master-name").setValue("   ");
    await submit(wrapper);
    expect(api.calls.some((c) => c.key === PUT)).toBe(false);
    expect(wrapper.get("[data-test=issue-name]").text()).toContain("Name");
    expect(wrapper.get("#master-name").attributes("aria-invalid")).toBe("true");
  });

  it("shows the saved values", async () => {
    const { wrapper } = await open({ [GET]: reply(200, masterDoc()) });
    expect(instance(wrapper.get("#master-name").element, HTMLInputElement).value).toBe("Mein Haus");
    expect(instance(wrapper.get("#master-timezone").element, HTMLSelectElement).value).toBe("Europe/Berlin");
    expect(instance(wrapper.get("#master-latitude").element, HTMLInputElement).value).toBe("51.2");
  });

  it("save sends base revision and values", async () => {
    const saved = reply(200, { ok: true, revision: 3, restart_required: true });
    const { wrapper, api } = await open({ [GET]: reply(200, masterDoc()), [PUT]: saved });
    await wrapper.get("#master-name").setValue("Neues Haus");
    await submit(wrapper);
    const put = defined(api.calls.find((c) => c.key === PUT));
    expect(put.body).toEqual({
      base_revision: 2,
      values: {
        name: "Neues Haus",
        language: "de",
        location: { latitude: 51.2, longitude: 6.8, elevation: 40, timezone: "Europe/Berlin" },
      },
    });
  });

  it("success shows restart notice", async () => {
    const saved = reply(200, { ok: true, revision: 3, restart_required: true });
    const { wrapper } = await open({ [GET]: reply(200, masterDoc()), [PUT]: saved });
    await submit(wrapper);
    // also true if the platform could not take the data over: it claims no more than that
    expect(wrapper.get("[data-test=restart]").text()).toBe("Gespeichert. Eine Änderung wartet noch auf einen Neustart.");
  });

  it("success without a restart shows no restart notice", async () => {
    const saved = reply(200, { ok: true, revision: 3, restart_required: false });
    const { wrapper } = await open({ [GET]: reply(200, masterDoc()), [PUT]: saved });
    await submit(wrapper);
    expect(wrapper.find("[data-test=restart]").exists()).toBe(false);
    expect(wrapper.get("[data-test=saved]").text()).toBe("Gespeichert. Die Angaben gelten sofort.");
  });

  it("stale response keeps the typed values and offers reload", async () => {
    const stale = { error: { code: "stale_revision", params: { active: 5 }, message: "x" }, issues: [] };
    const { wrapper, api } = await open({ [GET]: reply(200, masterDoc()), [PUT]: reply(409, stale) });
    await wrapper.get("#master-name").setValue("Mein Entwurf");
    await submit(wrapper);
    expect(instance(wrapper.get("#master-name").element, HTMLInputElement).value).toBe("Mein Entwurf");
    expect(wrapper.get("[data-test=stale]").text()).toContain("5");
    api.fetchMock.mockClear();
    await wrapper.get("[data-test=reload]").trigger("click");
    await flushPromises();
    expect(api.fetchMock.mock.calls.some((c) => c[0] === "/api/v1/config/master")).toBe(true);
  });

  it("yaml section is read only and names its source", async () => {
    const doc = masterDoc({ location: { value: { latitude: 1, longitude: 2, elevation: 0, timezone: "UTC" }, source: "yaml", editable: false } });
    const { wrapper } = await open({ [GET]: reply(200, doc) });
    expect(wrapper.get("#master-latitude").attributes("disabled")).toBeDefined();
    expect(wrapper.get("#master-timezone").attributes("disabled")).toBeDefined();
    expect(wrapper.get("[data-test=source-location]").text()).toContain("YAML");
    expect(wrapper.get("#master-name").attributes("disabled")).toBeUndefined();
  });

  it("a language from the yaml file is locked and names its source", async () => {
    const doc = masterDoc({ language: { value: "de", source: "yaml", editable: false } });
    const { wrapper } = await open({ [GET]: reply(200, doc) });
    expect(wrapper.get("#master-language").attributes("disabled")).toBeDefined();
    expect(wrapper.get("[data-test=source-language]").text()).toContain("YAML");
  });

  it("issues are shown translated at their fields", async () => {
    const body = {
      error: { code: "invalid", params: {}, message: "x" },
      issues: [{ path: ["location", "timezone"], code: "timezone_unknown", params: {}, message: "Server text", hint: "" }],
    };
    const { wrapper } = await open({ [GET]: reply(200, masterDoc()), [PUT]: reply(422, body) });
    await submit(wrapper);
    expect(wrapper.get("[data-test=issue-timezone]").text()).toContain("Zeitzonenname");
    expect(wrapper.get("#master-timezone").attributes("aria-invalid")).toBe("true");
  });

  it("an issue outside the visible fields is still shown", async () => {
    const body = {
      error: { code: "invalid", params: {}, message: "x" },
      issues: [
        { path: ["integrations", 0, "availability"], code: "requires_location", params: {}, message: "Needs a location", hint: "" },
        { path: ["language"], code: "pattern", params: {}, message: "Name not allowed", hint: "" },
      ],
    };
    const { wrapper } = await open({ [GET]: reply(200, masterDoc()), [PUT]: reply(422, body) });
    await submit(wrapper);
    const text = wrapper.get("[data-test=issues-general]").text();
    expect(text).toContain(translateIssue({ code: "requires_location", params: {}, message: "" }).message);
    expect(text).not.toContain("Needs a location");
    expect(text).toContain("Name not allowed");
  });

  it("latitude without longitude is flagged before sending", async () => {
    const { wrapper, api } = await open({ [GET]: reply(200, masterDoc()) });
    await wrapper.get("#master-longitude").setValue("");
    await submit(wrapper);
    expect(api.calls.some((c) => c.key === PUT)).toBe(false);
    expect(wrapper.get("#master-longitude").attributes("aria-invalid")).toBe("true");
  });

  it("comma decimal is accepted", async () => {
    const saved = reply(200, { ok: true, revision: 3, restart_required: true });
    const { wrapper, api } = await open({ [GET]: reply(200, masterDoc()), [PUT]: saved });
    await wrapper.get("#master-latitude").setValue("51,25");
    await submit(wrapper);
    const put = defined(api.calls.find((c) => c.key === PUT));
    expect(readPath(put.body, "values", "location", "latitude")).toBe(51.25);
  });

  it("out of range coordinates are flagged", async () => {
    const { wrapper, api } = await open({ [GET]: reply(200, masterDoc()) });
    await wrapper.get("#master-latitude").setValue("95");
    await submit(wrapper);
    expect(api.calls.some((c) => c.key === PUT)).toBe(false);
    expect(wrapper.get("#master-latitude").attributes("aria-invalid")).toBe("true");
  });

  it("proposes the browser time zone while none is set", async () => {
    const doc = masterDoc({ location: { value: { latitude: null, longitude: null, elevation: 0, timezone: null }, source: "default", editable: true } });
        const options = new Intl.DateTimeFormat().resolvedOptions();
    vi.spyOn(Intl.DateTimeFormat.prototype, "resolvedOptions").mockReturnValue({ ...options, timeZone: "Europe/Vienna" });
    const { wrapper } = await open({ [GET]: reply(200, doc) });
    expect(instance(wrapper.get("#master-timezone").element, HTMLSelectElement).value).toBe("Europe/Vienna");
  });

  it("the browser group is left out during the first-time setup", async () => {
    const { wrapper } = await open({ [GET]: reply(200, masterDoc()) }, { showBrowser: false });
    expect(wrapper.find("[data-test=browser-group]").exists()).toBe(false);
    const full = await open({ [GET]: reply(200, masterDoc()) });
    expect(full.wrapper.find("[data-test=browser-group]").exists()).toBe(true);
  });

  it("emits saved after a successful save", async () => {
    const saved = reply(200, { ok: true, revision: 3, restart_required: true });
    const { wrapper } = await open({ [GET]: reply(200, masterDoc()), [PUT]: saved });
    await submit(wrapper);
    expect(wrapper.emitted("saved")).toHaveLength(1);
  });
});

void START;

describe("a viewer cannot change the master data", () => {
  it("sees the values locked, no save button, and says why", async () => {
    asViewer = true;
    const { wrapper } = await open({ [GET]: reply(200, masterDoc()) });
    expect(instance(wrapper.get("#master-name").element, HTMLInputElement).disabled).toBe(true);
    expect(wrapper.find("button[type=submit]").exists()).toBe(false);
    expect(wrapper.find("[data-test=read-only-note]").exists()).toBe(true);
  });

  it("an operator can still save", async () => {
    const { wrapper } = await open({ [GET]: reply(200, masterDoc()) });
    expect(wrapper.find("button[type=submit]").exists()).toBe(true);
    expect(wrapper.find("[data-test=read-only-note]").exists()).toBe(false);
  });
});

describe("one language", () => {
  it("there is a single language field, no second one for the interface", async () => {
    const { wrapper } = await open({ [GET]: reply(200, masterDoc()) });
    expect(wrapper.findAll("select#master-language")).toHaveLength(1);
    expect(wrapper.find("#browser-language").exists()).toBe(false);
  });

  it("the page keeps its language while the field is changed and follows once it is saved", async () => {
    const saved = reply(200, { ok: true, revision: 3, restart_required: true });
    const { wrapper } = await open({ [GET]: reply(200, masterDoc()), [PUT]: saved });
    await wrapper.get("#master-language").setValue("en");
    expect(language.value).toBe("de");
    await submit(wrapper);
    expect(language.value).toBe("en");
  });

  it("a refused save leaves the page in its language", async () => {
    const body = { error: { code: "invalid", params: {}, message: "x" }, issues: [] };
    const { wrapper } = await open({ [GET]: reply(200, masterDoc()), [PUT]: reply(422, body) });
    await wrapper.get("#master-language").setValue("en");
    await submit(wrapper);
    expect(language.value).toBe("de");
  });

  it("a viewer sees the language locked", async () => {
    asViewer = true;
    const { wrapper } = await open({ [GET]: reply(200, masterDoc()) });
    expect(wrapper.get("#master-language").attributes("disabled")).toBeDefined();
  });

  it("during the first-time setup the field still switches the page at once", async () => {
    const { wrapper } = await open({ [GET]: reply(200, masterDoc()) }, { showBrowser: false });
    await wrapper.get("#master-language").setValue("en");
    expect(language.value).toBe("en");
  });
});
