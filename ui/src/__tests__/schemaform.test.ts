import { isRecord } from "../guards";
import { control, defined, instance, shaped } from "./helpers";
import { flushPromises, mount } from "@vue/test-utils";
import { beforeEach, describe, expect, it } from "vitest";
import SchemaForm from "../components/SchemaForm.vue";
import type { SetupField } from "../api/types";
import { language } from "../text";

function field(over: Partial<SetupField> & { name: string; kind: string }): SetupField {
  return {
    required: false,
    default: null,
    minimum: null,
    maximum: null,
    choices: [],
    label: over.name.toUpperCase(),
    help: "",
    secret: false,
    visible_when: null,
    ...over,
  };
}

const FIELDS: SetupField[] = [
  field({ name: "format", kind: "choice", choices: ["auto", "sml", "d0"], default: "auto", label: "Telegrammformat", help: "auto erkennt es selbst" }),
  field({ name: "server_id", kind: "string", required: true, label: "Zähler-ID" }),
  field({ name: "interval", kind: "number", label: "Takt", minimum: 0 }),
  field({ name: "count", kind: "integer", label: "Anzahl" }),
  field({ name: "active", kind: "boolean", label: "Aktiv" }),
  field({ name: "extra", kind: "string", label: "Nur bei D0", visible_when: { format: "d0" } }),
];

function render(modelValue: Record<string, unknown> = {}, errors: Record<string, string> = {}) {
  return mount(SchemaForm, { props: { fields: FIELDS, modelValue, errors } });
}

beforeEach(() => {
  language.value = "de";
});

describe("schema form", () => {
  it("renders each kind with its own control", () => {
    const w = render();
    expect(w.get("#sf-format").element.tagName).toBe("SELECT");
    expect(w.findAll("#sf-format option").map((o) => o.attributes("value"))).toEqual(["auto", "sml", "d0"]);
    expect(w.get("#sf-server_id").attributes("type")).toBe("text");
    expect(w.get("#sf-interval").attributes("inputmode")).toBe("decimal");
    expect(w.get("#sf-count").attributes("inputmode")).toBe("numeric");
    expect(w.get("#sf-active").attributes("type")).toBe("checkbox");
    expect(w.get("label[for=sf-format]").text()).toContain("Telegrammformat");
  });

  it("shows help and marks required fields", () => {
    const w = render();
    expect(w.get("[data-test=help-format]").text()).toBe("auto erkennt es selbst");
    expect(w.find("label[for=sf-server_id] [data-test=required]").exists()).toBe(true);
    expect(w.find("label[for=sf-format] [data-test=required]").exists()).toBe(false);
    expect(w.get("#sf-server_id").attributes("aria-required")).toBe("true");
  });

  it("hides fields by visible_when", async () => {
    const w = render({ format: "sml" });
    expect(w.find("#sf-extra").exists()).toBe(false);
    await w.setProps({ modelValue: { format: "d0" } });
    expect(w.find("#sf-extra").exists()).toBe(true);
  });

  it("a field whose default is empty counts as empty for visible_when", async () => {
    const fields = [
      field({ name: "location_id", kind: "string", default: "" }),
      field({ name: "latitude", kind: "number", visible_when: { location_id: "" } }),
      field({ name: "longitude", kind: "number", visible_when: { location_id: "" } }),
    ];
    const w = mount(SchemaForm, { props: { fields, modelValue: {} } });
    expect(w.find("#sf-latitude").exists()).toBe(true); // nothing typed yet
    expect(w.find("#sf-longitude").exists()).toBe(true);
    await w.setProps({ modelValue: { location_id: "2950159" } });
    expect(w.find("#sf-latitude").exists()).toBe(false);
    await w.setProps({ modelValue: {} }); // the id was cleared: typed() deletes the field
    expect(w.find("#sf-latitude").exists()).toBe(true);
  });

  it("emits typed values", async () => {
    const w = render({ format: "auto" });
    await w.get("#sf-interval").setValue("1,5");
    expect(defined(defined(w.emitted("update:modelValue")).at(-1))[0]).toEqual({ format: "auto", interval: 1.5 });
    await w.get("#sf-count").setValue("7");
    expect(defined(defined(w.emitted("update:modelValue")).at(-1))[0]).toEqual({ format: "auto", count: 7 });
    await w.get("#sf-active").setValue(true);
    expect(defined(defined(w.emitted("update:modelValue")).at(-1))[0]).toEqual({ format: "auto", active: true });
    await w.get("#sf-server_id").setValue("abc");
    expect(defined(defined(w.emitted("update:modelValue")).at(-1))[0]).toEqual({ format: "auto", server_id: "abc" });
  });

  it.each([
    ["7,7", 7.7],
    ["7.7", 7.7],
    ["-1,5", -1.5],
    ["0,05", 0.05],
    ["19,0", 19],
    ["-0,5", -0.5],
  ])("a number typed key by key keeps its decimal sign: %s", async (text, expected) => {
    let model: Record<string, unknown> = {};
    const w = mount(SchemaForm, {
      props: {
        fields: FIELDS,
        modelValue: model,
        "onUpdate:modelValue": (value: Record<string, unknown>) => {
          model = value;
          void w.setProps({ modelValue: value });
        },
      },
    });
    const input = w.get("#sf-interval");
    for (const key of text) {
      await input.setValue(instance(input.element, HTMLInputElement).value + key);
      await flushPromises();
    }
    expect(instance(input.element, HTMLInputElement).value).toBe(text);
    expect(model.interval).toBe(expected);
  });

  it("a whole number field never shows another number than it holds", async () => {
    const w = render();
    await w.get("#sf-count").setValue("7,5");
    const model = shaped(defined(defined(w.emitted("update:modelValue")).at(-1))[0], isRecord);
    await w.setProps({ modelValue: model });
    // the same number, written as typed
    expect(Number(instance(w.get("#sf-count").element, HTMLInputElement).value.replace(",", "."))).toBe(model.count);
  });

  it("a value set from outside replaces the typed text", async () => {
    const w = render();
    await w.get("#sf-interval").setValue("1,50");
    await w.setProps({ modelValue: { interval: 1.5 } });
    expect(instance(w.get("#sf-interval").element, HTMLInputElement).value).toBe("1,50");
    await w.setProps({ modelValue: { interval: 3 } });
    expect(instance(w.get("#sf-interval").element, HTMLInputElement).value).toBe("3");
  });

  it("an emptied field leaves the value out, text that is no number stays as typed", async () => {
    const w = render({ interval: 2 });
    await w.get("#sf-interval").setValue("");
    expect(defined(defined(w.emitted("update:modelValue")).at(-1))[0]).toEqual({});
    await w.get("#sf-interval").setValue("abc");
    expect(defined(defined(w.emitted("update:modelValue")).at(-1))[0]).toEqual({ interval: "abc" });
  });

  it("shows errors at the field", () => {
    const w = render({}, { server_id: "Bitte angeben." });
    expect(w.get("[data-test=error-server_id]").text()).toBe("Bitte angeben.");
    expect(w.get("#sf-server_id").attributes("aria-invalid")).toBe("true");
    expect(w.get("#sf-format").attributes("aria-invalid")).toBeUndefined();
  });
});

describe("secret fields with a status", () => {
  const SECRET = field({ name: "appid", kind: "string", secret: true, required: true, label: "Schlüssel" });
  function renderSecret(modelValue: Record<string, unknown>, set: string[]) {
    return mount(SchemaForm, { props: { fields: [SECRET], modelValue, secretsSet: set } });
  }

  it("shows set or not set and no input until Ändern is clicked", async () => {
    const w = renderSecret({}, ["appid"]);
    expect(w.get("[data-test=secret-state-appid]").text()).toBe("gesetzt");
    expect(w.find("#sf-appid").exists()).toBe(false);
    await w.get("[data-test=secret-change-appid]").trigger("click");
    expect(w.get("#sf-appid").attributes("type")).toBe("password");
    expect(instance(w.get("#sf-appid").element, HTMLInputElement).value).toBe("");
    expect(renderSecret({}, []).get("[data-test=secret-state-appid]").text()).toBe("nicht gesetzt");
  });

  it("labels the status group and moves the focus to the input after Ändern", async () => {
    const w = mount(SchemaForm, { props: { fields: [SECRET], modelValue: {}, secretsSet: ["appid"] }, attachTo: document.body });
    expect(w.get("label").attributes("for")).toBeUndefined(); // no control with that id yet
    const group = w.get("[role=group]");
    expect(document.getElementById(defined(group.attributes("aria-labelledby")))?.textContent).toContain("Schlüssel");
    await w.get("[data-test=secret-change-appid]").trigger("click");
    await flushPromises();
    expect(w.get("label").attributes("for")).toBe("sf-appid");
    expect(document.activeElement?.id).toBe("sf-appid");
    w.unmount();
  });

  it("emits only the typed text and drops it on Verwerfen", async () => {
    const w = renderSecret({}, ["appid"]);
    await w.get("[data-test=secret-change-appid]").trigger("click");
    await w.get("#sf-appid").setValue("neu");
    expect(defined(defined(w.emitted("update:modelValue")).at(-1))[0]).toEqual({ appid: "neu" });
    await w.setProps({ modelValue: { appid: "neu" } });
    await w.get("[data-test=secret-discard-appid]").trigger("click");
    expect(defined(defined(w.emitted("update:modelValue")).at(-1))[0]).toEqual({});
    expect(w.find("#sf-appid").exists()).toBe(false);
  });

  it("without secretsSet a secret field stays a plain password input (wizard)", () => {
    const w = mount(SchemaForm, { props: { fields: [SECRET], modelValue: {} } });
    expect(w.get("#sf-appid").attributes("type")).toBe("password");
    expect(w.find("[data-test=secret-change-appid]").exists()).toBe(false);
  });
});

describe("number fields with bounds", () => {
  const BOUNDED: SetupField[] = [
    field({ name: "qos", kind: "integer", minimum: 0, maximum: 1, default: 0 }),
    field({ name: "level", kind: "integer", minimum: 1, maximum: 5 }),
    field({ name: "wide", kind: "integer", minimum: 1, maximum: 6 }),
    field({ name: "interval", kind: "number", minimum: 0.5, maximum: 3600, help: "in Sekunden" }),
    field({ name: "floor", kind: "integer", minimum: 1 }),
    field({ name: "ceil", kind: "number", maximum: 10 }),
  ];

  function bounded(modelValue: Record<string, unknown> = {}, errors: Record<string, string> = {}) {
    const w = mount(SchemaForm, {
      props: {
        fields: BOUNDED,
        modelValue,
        errors,
        "onUpdate:modelValue": (value: Record<string, unknown>) => void w.setProps({ modelValue: value }),
      },
    });
    return w;
  }
  type Form = ReturnType<typeof bounded>;
  const model = (w: Form) => shaped(defined(defined(w.emitted("update:modelValue")).at(-1))[0], isRecord);
  const options = (w: Form, name: string) => w.findAll(`#sf-${name} option`).map((o) => o.attributes("value"));
  const controlOf = (w: Form, name: string) => control(w.get(`#sf-${name}`).element);
  async function type(w: Form, name: string, text: string): Promise<void> {
    await w.get(`#sf-${name}`).setValue(text);
    await flushPromises();
  }
  const hint = (w: Form, name: string) => {
    const found = w.find(`[data-test=error-${name}]`);
    return found.exists() ? found.text() : null;
  };

  it("a small whole range is a list", async () => {
    const w = bounded();
    expect(controlOf(w, "qos").tagName).toBe("SELECT");
    expect(options(w, "qos")).toEqual(["0", "1"]);
    expect(controlOf(w, "qos").value).toBe("0");
    await type(w, "qos", "1");
    expect(model(w)).toEqual({ qos: 1 });
  });

  it("writes the entries as the plugin explains them and sends the value", async () => {
    const explained = [
      field({ name: "qos", kind: "integer", minimum: 0, maximum: 1, default: 0, choice_labels: { "0": "0: ohne", "1": "1: mit" } }),
      field({ name: "payload", kind: "choice", choices: ["value", "json"], default: "value", choice_labels: { value: "value: nur der Wert", json: "json: alles" } }),
    ];
    const w = mount(SchemaForm, { props: { fields: explained, modelValue: { qos: 345 } } });
    const texts = (name: string) => w.findAll(`#sf-${name} option`).map((o) => [o.attributes("value"), o.text()]);
    expect(texts("qos")).toEqual([["0", "0: ohne"], ["1", "1: mit"], ["345", "345"]]);
    expect(texts("payload")).toEqual([["value", "value: nur der Wert"], ["json", "json: alles"]]);
    await w.get("#sf-qos").setValue("1");
    expect(defined(defined(w.emitted("update:modelValue")).at(-1))[0]).toEqual({ qos: 1 });
    await w.get("#sf-payload").setValue("json");
    expect(defined(defined(w.emitted("update:modelValue")).at(-1))[0]).toEqual({ qos: 345, payload: "json" });
  });

  it("a list without default can stay empty", async () => {
    const w = bounded();
    expect(options(w, "level")).toEqual(["", "1", "2", "3", "4", "5"]);
    expect(controlOf(w, "level").value).toBe("");
    await type(w, "level", "3");
    expect(model(w)).toEqual({ level: 3 });
    await type(w, "level", "");
    expect(model(w)).toEqual({});
  });

  it("a wider range stays an input", () => {
    expect(controlOf(bounded(), "wide").tagName).toBe("INPUT");
  });

  it("a stored value outside the list stays visible", () => {
    const w = bounded({ qos: 345 });
    expect(controlOf(w, "qos").value).toBe("345");
    expect(options(w, "qos")).toEqual(["0", "1", "345"]);
    expect(hint(w, "qos")).toBe("Erlaubt ist 0 bis 1.");
    expect(w.emitted("update:modelValue")).toBeUndefined();
  });

  it("says the allowed range while typing", async () => {
    const w = bounded();
    await type(w, "interval", "0,1");
    expect(hint(w, "interval")).toBe("Erlaubt ist 0,5 bis 3600.");
    expect(w.get("#sf-interval").attributes("aria-invalid")).toBe("true");
    const described = defined(w.get("#sf-interval").attributes("aria-describedby")).split(" ");
    expect(described).toHaveLength(2); // the help and the hint
    expect(described).toContain(w.get("[data-test=error-interval]").attributes("id"));
    await type(w, "interval", "2");
    expect(hint(w, "interval")).toBeNull();
    expect(w.get("#sf-interval").attributes("aria-invalid")).toBeUndefined();
    expect(w.get("#sf-interval").attributes("aria-describedby")).toBe("sf-help-interval");
    await type(w, "interval", "");
    expect(hint(w, "interval")).toBeNull();
    await type(w, "floor", "0");
    expect(hint(w, "floor")).toBe("Erlaubt ist 1 oder mehr.");
    await type(w, "ceil", "11");
    expect(hint(w, "ceil")).toBe("Erlaubt ist höchstens 10.");
  });

  it("names the range in the language of the UI", async () => {
    language.value = "en";
    const w = bounded();
    await type(w, "interval", "0.1");
    expect(hint(w, "interval")).toBe("Allowed: 0.5 to 3600.");
  });

  it("says that text is no number", async () => {
    const w = bounded();
    await type(w, "interval", "abc");
    expect(hint(w, "interval")).toBe("Das ist keine Zahl.");
  });

  it("a whole number field keeps what is typed", async () => {
    const w = bounded();
    for (const key of "1,7") await type(w, "floor", controlOf(w, "floor").value + key);
    expect(controlOf(w, "floor").value).toBe("1,7");
    expect(model(w).floor).toBe(1.7);
    expect(hint(w, "floor")).toBe("Bitte eine ganze Zahl eingeben.");
  });

  // a German thousands dot must not turn 5000 into 5 without a word
  it.each(["5.000", "8,000", "1.0"])("a whole number field never reads %s as a smaller number", async (text) => {
    const w = bounded();
    for (const key of text) await type(w, "floor", controlOf(w, "floor").value + key);
    expect(controlOf(w, "floor").value).toBe(text);
    expect(model(w).floor).toBe(text); // not a number: the platform refuses it
    expect(hint(w, "floor")).toBe("Bitte eine ganze Zahl eingeben.");
  });

  it("digits after such an entry make it a number again", async () => {
    const w = bounded();
    await type(w, "floor", "5.");
    await type(w, "floor", "5");
    expect(model(w).floor).toBe(5);
    expect(hint(w, "floor")).toBeNull();
  });

  // a live region that appears together with its text is often not read out
  it("the place for the hint is there before the first hint", async () => {
    const w = bounded();
    const place = w.get("[data-test=live-interval]");
    expect(place.attributes("role")).toBe("status");
    expect(place.text()).toBe("");
    const element = place.element;
    await type(w, "interval", "abc");
    expect(w.get("[data-test=live-interval]").element).toBe(element);
    expect(element.textContent).toContain("Das ist keine Zahl.");
    expect(w.find("[data-test=live-qos]").exists()).toBe(true);
    const plain = mount(SchemaForm, { props: { fields: FIELDS, modelValue: {} } });
    expect(plain.find("[data-test=live-server_id]").exists()).toBe(false);
  });

  const read = (w: Form, name: string) => {
    const found = w.find(`[data-test=read-as-${name}]`);
    return found.exists() ? found.text() : null;
  };

  // in German "5.000" looks like five thousand: say how it was read, change nothing
  it.each([
    ["5.000", 5, "Gelesen als 5: Der Punkt trennt Nachkommastellen."],
    ["48.208", 48.208, "Gelesen als 48,208: Der Punkt trennt Nachkommastellen."],
  ])("a decimal field says how it read %s", async (text, value, said) => {
    const w = bounded();
    await type(w, "interval", text);
    expect(model(w).interval).toBe(value);
    expect(read(w, "interval")).toBe(said);
    expect(w.get("#sf-interval").attributes("aria-invalid")).toBeUndefined();
    expect(defined(w.get("#sf-interval").attributes("aria-describedby")).split(" ")).toContain(
      w.get("[data-test=read-as-interval]").attributes("id"),
    );
  });

  it.each(["5,000", "5.00", "0.005", "5000", "48.2082"])("has nothing to add for %s", async (text) => {
    const w = bounded();
    await type(w, "interval", text);
    expect(read(w, "interval")).toBeNull();
  });

  it("adds nothing in English, for a stored value or beside a hint", async () => {
    expect(read(bounded({ interval: 48.208 }), "interval")).toBeNull();
    const w = bounded();
    await type(w, "ceil", "5.000");
    expect(read(w, "ceil")).not.toBeNull();
    await type(w, "ceil", "50.000");
    expect(hint(w, "ceil")).toBe("Erlaubt ist höchstens 10.");
    expect(read(w, "ceil")).toBeNull();
    language.value = "en";
    const english = bounded();
    await type(english, "interval", "5.000");
    expect(read(english, "interval")).toBeNull();
  });

  it("the platform's finding wins over the hint", () => {
    const w = bounded({ floor: 0 }, { floor: "Vom Server" });
    expect(hint(w, "floor")).toBe("Vom Server");
    expect(w.get("[data-test=error-floor]").attributes("role")).toBe("alert");
  });
});
