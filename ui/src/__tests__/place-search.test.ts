import { flushPromises, mount } from "@vue/test-utils";
import { createPinia, setActivePinia } from "pinia";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import MasterEditor from "../components/MasterEditor.vue";
import { useSession } from "../stores/session";
import { language } from "../text";
import de from "../locales/de.json";
import en from "../locales/en.json";
import { masterDoc, mockApi, reply, ZONES } from "./helpers";

const GET = "GET /api/v1/config/master";
const ZONE_LIST = "GET /api/v1/config/timezones";
const GEOCODE = "POST /api/v1/system/geocode";
const HITS = {
  items: [
    { name: "Köln, Nordrhein-Westfalen, Deutschland", latitude: 50.9384, longitude: 6.96 },
    { name: "Köln, Wisconsin, USA", latitude: 43.7, longitude: -88.2 },
  ],
};

async function open(routes: Record<string, unknown> = {}, doc = masterDoc()) {
  const api = mockApi({
    [ZONE_LIST]: reply(200, ZONES),
    [GET]: reply(200, doc),
    ...(routes as Record<string, Response>),
  });
  const pinia = createPinia();
  setActivePinia(pinia);
  useSession().token = "tok";
  const wrapper = mount(MasterEditor, { global: { plugins: [pinia] } });
  await flushPromises();
  return { wrapper, api };
}

async function search(wrapper: ReturnType<typeof mount>, text: string) {
  await wrapper.get("[data-test=place-query]").setValue(text);
  await wrapper.get("[data-test=place-search]").trigger("click");
  await flushPromises();
}

beforeEach(() => {
  sessionStorage.clear();
  localStorage.clear();
  language.value = "de";
});
afterEach(() => vi.unstubAllGlobals());

describe("place search in the master data", () => {
  it("posts text and language and lists the hits with the credit", async () => {
    const { wrapper, api } = await open({ [GEOCODE]: reply(200, HITS) });
    await search(wrapper, "Köln");
    expect(api.calls.find((c) => c.key === GEOCODE)?.body).toEqual({ query: "Köln", language: "de" });
    expect(wrapper.get("[data-test=place-hit-0]").text()).toContain("Nordrhein-Westfalen");
    expect(wrapper.get("[data-test=place-hit-1]").text()).toContain("Wisconsin");
    expect(wrapper.get("[data-test=place-credit]").text()).toContain("OpenStreetMap");
  });

  it("choosing a hit fills latitude and longitude, which stay editable", async () => {
    const { wrapper } = await open({ [GEOCODE]: reply(200, HITS) });
    await search(wrapper, "Köln");
    await wrapper.get("[data-test=place-hit-0]").trigger("click");
    const latitude = wrapper.get("#master-latitude");
    expect((latitude.element as HTMLInputElement).value).toBe("50.9384");
    expect((wrapper.get("#master-longitude").element as HTMLInputElement).value).toBe("6.9600");
    expect(latitude.attributes("disabled")).toBeUndefined();
    expect(wrapper.find("[data-test=place-hit-0]").exists()).toBe(false);
  });

  it("the hint says that the text goes to OpenStreetMap and that entering by hand works", async () => {
    const { wrapper } = await open();
    const hint = wrapper.get("[data-test=place-hint]").text();
    expect(hint).toContain("OpenStreetMap");
    expect(hint).toContain("von Hand");
  });

  it("nothing is sent before the button is pressed", async () => {
    const { wrapper, api } = await open();
    await wrapper.get("[data-test=place-query]").setValue("Köln");
    await wrapper.get("[data-test=place-query]").trigger("input");
    expect(api.calls.some((c) => c.key === GEOCODE)).toBe(false);
  });

  it("an empty text sends nothing", async () => {
    const { wrapper, api } = await open();
    await search(wrapper, "   ");
    expect(api.calls.some((c) => c.key === GEOCODE)).toBe(false);
  });

  it("the search is locked where the location cannot be changed", async () => {
    const doc = masterDoc({
      location: { value: { latitude: 1, longitude: 2, elevation: 0, timezone: null }, source: "yaml", editable: false },
    });
    const { wrapper } = await open({}, doc);
    expect(wrapper.get("[data-test=place-query]").attributes("disabled")).toBeDefined();
    expect(wrapper.get("[data-test=place-search]").attributes("disabled")).toBeDefined();
  });

  it("no connection shows the text with the hint for entering by hand", async () => {
    const body = { error: { code: "geocode_unreachable", message: "x", params: {} } };
    const { wrapper } = await open({ [GEOCODE]: reply(503, body) });
    await search(wrapper, "Köln");
    expect(wrapper.get("[data-test=place-error]").text()).toContain("von Hand");
  });

  it("no hit and too many requests are shown in German", async () => {
    const none = { error: { code: "geocode_no_results", message: "x", params: {} } };
    const { wrapper } = await open({ [GEOCODE]: reply(404, none) });
    await search(wrapper, "Nirgendwo");
    expect(wrapper.get("[data-test=place-error]").text()).toContain("kein Ort gefunden");
  });

  it("too many requests are shown in German", async () => {
    const slow = { error: { code: "geocode_rate_limited", message: "x", params: {} } };
    const { wrapper } = await open({ [GEOCODE]: reply(429, slow) });
    await search(wrapper, "Köln");
    expect(wrapper.get("[data-test=place-error]").text()).toContain("warten");
  });

  it("a second click while searching sends no second request", async () => {
    let release: (value: Response) => void = () => {};
    const pending = new Promise<Response>((resolve) => (release = resolve));
    const { wrapper, api } = await open({ [GEOCODE]: (() => pending) as unknown });
    await wrapper.get("[data-test=place-query]").setValue("Köln");
    await wrapper.get("[data-test=place-search]").trigger("click");
    await wrapper.get("[data-test=place-search]").trigger("click");
    expect(api.calls.filter((c) => c.key === GEOCODE)).toHaveLength(1);
    expect(wrapper.find("[data-test=place-busy]").exists()).toBe(true);
    release(reply(200, HITS));
    await flushPromises();
    expect(wrapper.find("[data-test=place-busy]").exists()).toBe(false);
  });

  it("there is no button for the location of the browser any more", async () => {
    vi.stubGlobal("navigator", {
      ...navigator,
      geolocation: { getCurrentPosition: () => {} },
    });
    const { wrapper } = await open();
    expect(wrapper.find("[data-test=geolocate]").exists()).toBe(false);
    for (const catalog of [de, en] as Record<string, string>[]) {
      expect(Object.keys(catalog).filter((key) => key.startsWith("master.locate"))).toEqual([]);
    }
  });

  it("the texts exist in both languages", () => {
    for (const catalog of [de, en] as Record<string, string>[]) {
      for (const key of ["label", "button", "hint", "credit", "busy"]) {
        expect(catalog[`master.place.${key}`], key).toBeTruthy();
      }
    }
  });
});
