import { defined, instance } from "./helpers";
import { describe, expect, it } from "vitest";
import { mount } from "@vue/test-utils";
import { createPinia, getActivePinia, setActivePinia } from "pinia";
import { createMemoryHistory } from "vue-router";
import { kindSections, type KindCard } from "../components/wizard/kindSections";
import StepKind from "../components/wizard/StepKind.vue";
import type { SetupPlugin } from "../api/types";
import { createAppRouter } from "../router";
import { useWizard } from "../stores/wizard";
import { language } from "../text";

const card = (id: string, name: string, category: string, more = ""): KindCard => ({
  id,
  name,
  description: "",
  category,
  search: more,
});

const CARDS = [
  card("sungrow", "Sungrow", "inverter"),
  card("meter", "Stromzähler", "meter"),
  card("kostal", "Kostal-Geräte", "inverter", "Kostal PLENTICORE plus"),
  card("third", "Fremdes Gerät", "toaster"),
  card("plain", "Ohne Angabe", ""),
];

const shown = (query: string) =>
  kindSections(CARDS, query, "de").map((s) => [s.key, s.cards.map((c) => c.id)]);

describe("the sections of the first step of the wizard", () => {
  it("keeps a fixed order, sorts by the shown name and leaves empty sections out", () => {
    expect(shown("")).toEqual([
      ["inverter", ["kostal", "sungrow"]],
      ["meter", ["meter"]],
      ["other", ["third", "plain"]],
    ]);
  });

  it("finds a device by a model of its profiles, in any case and with every word", () => {
    expect(shown("plenticore")).toEqual([["inverter", ["kostal"]]]);
    expect(shown("  PLUS kostal ")).toEqual([["inverter", ["kostal"]]]);
    expect(shown("kostal sungrow")).toEqual([]);
  });
});

describe("the search on the first step of the wizard", () => {
  async function open() {
    language.value = "de";
    const pinia = createPinia();
    setActivePinia(pinia);
    const offered = (id: string, name: string, category: string, model: string): SetupPlugin => ({
      id,
      name,
      category,
      form: [],
      suggested_roles: {},
      setup: {
        attachment: { kinds: [], adapter: "", defaults: {}, shared: false, default_port: null, tls: "off", auth: false, presets: [] },
        steps: [],
      },
      profiles: [{ key: "p", manufacturer: "Acme", model, variants: [] }],
    });
    useWizard().plugins = [offered("kostal", "Kostal", "inverter", "PLENTICORE"), offered("eastron", "Eastron", "meter", "SDM630")];
    const router = createAppRouter(createMemoryHistory());
    return mount(StepKind, { global: { plugins: [pinia, router] } });
  }
  const again = () =>
    mount(StepKind, { global: { plugins: [defined(getActivePinia()), createAppRouter(createMemoryHistory())] } });
  const ids = (wrapper: Awaited<ReturnType<typeof open>>) =>
    wrapper.findAll("[data-test^=kind-]").map((c) => c.attributes("data-test"));

  it("shows the sections with their titles and the missing device at the end", async () => {
    const wrapper = await open();
    expect(wrapper.findAll("h3").map((h) => h.text())).toEqual([
      "Wechselrichter und Speicher",
      "Stromzähler und Messmodule",
      "Schalter und Netzwerkgeräte",
      "Dienste und Berechnungen",
    ]);
    expect(ids(wrapper)).toEqual(["kind-battery-group", "kind-kostal", "kind-eastron", "kind-mqtt", "kind-computed", "kind-missing"]);
  });

  it("narrows to the hits and says so when there is none", async () => {
    const wrapper = await open();
    await wrapper.get("[data-test=wizard-search]").setValue("sdm630");
    expect(ids(wrapper)).toEqual(["kind-eastron", "kind-missing"]);
    // the live region is there before it has something to say, else it is not read out
    expect(wrapper.get("[data-test=wizard-no-hit]").text()).toBe("");
    await wrapper.get("[data-test=wizard-search]").setValue("toaster");
    expect(ids(wrapper)).toEqual(["kind-missing"]);
    expect(wrapper.get("[data-test=wizard-no-hit]").text()).toBe("Zu Ihrer Suche passt kein Gerät.");
  });

  it("keeps the search when the person comes back, until the wizard starts anew", async () => {
    const wrapper = await open();
    await wrapper.get("[data-test=wizard-search]").setValue("sdm630");
    wrapper.unmount();
    expect(ids(again())).toEqual(["kind-eastron", "kind-missing"]);
    useWizard().reset();
    expect(instance(again().get("[data-test=wizard-search]").element, HTMLInputElement).value).toBe("");
  });

  it("follows a change of the language", async () => {
    const wrapper = await open();
    language.value = "en";
    await wrapper.vm.$nextTick();
    expect(defined(wrapper.findAll("h3")[0]).text()).toBe("Inverters and storage");
    expect(wrapper.get("[data-test=kind-computed] b").text()).toBe("Computed values");
    language.value = "de";
  });
});
