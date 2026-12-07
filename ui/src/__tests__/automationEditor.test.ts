import { createPinia, setActivePinia } from "pinia";
import { beforeEach, describe, expect, it } from "vitest";
import type { AutomationRule } from "../api/types";
import { errorTarget, useAutomationEditor } from "../stores/automationEditor";
import { useSession } from "../stores/session";
import { mockApi, reply } from "./helpers";

const LIST = "GET /api/v1/automations";
const OUTPUTS = "GET /api/v1/outputs";
const ENTITIES = "GET /api/v1/entities";
const MASTER = "GET /api/v1/config/master";

const rule = (extra: Partial<AutomationRule> = {}): AutomationRule => ({
  id: "abends",
  name: "Abends",
  enabled: true,
  min_interval_seconds: 60,
  trigger: [{ time: { at: "21:00" } }],
  action: [{ output: { device: "d", output: "o", do: "off" } }],
  ...extra,
});
const doc = (rules: AutomationRule[] = [rule()], extra: Record<string, unknown> = {}) => ({
  revision: 7,
  from_yaml: false,
  items: rules.map((r) => ({ rule: r, status: null })),
  ...extra,
});
const master = (latitude: number | null = 52.5) => ({
  revision: 1,
  restart_required: false,
  sections: { location: { value: { latitude, longitude: 13.4, elevation: 0, timezone: "UTC" } } },
});
const routes = (list: unknown = doc(), more: Record<string, unknown> = {}) =>
  ({
    [LIST]: reply(200, list),
    [OUTPUTS]: reply(200, { control_active: true, items: [] }),
    [ENTITIES]: reply(200, { items: [{ uid: "u", entity_id: "a", device_uid: "d" }] }),
    [MASTER]: reply(200, master()),
    ...more,
  }) as never;

function editor() {
  setActivePinia(createPinia());
  const session = useSession();
  session.token = "tok";
  session.role = "operator";
  return useAutomationEditor();
}

const stale = () => reply(409, { error: { code: "stale_revision", params: {}, message: "x" } });
const invalid = (name: string) =>
  reply(422, { error: { code: "invalid_parameter", params: { name }, message: "x" } });

beforeEach(() => sessionStorage.clear());

describe("opening", () => {
  it("a new rule starts with an empty form and knows the outputs, the entities and the location", async () => {
    const store = editor();
    mockApi(routes());
    await store.open(null);
    expect(store.loaded).toBe(true);
    expect(store.id).toBeNull();
    expect(store.form.name).toBe("");
    expect(store.entities.map((e) => e.entity_id)).toEqual(["a"]);
    expect(store.hasLocation).toBe(true);
    expect(store.dirty).toBe(false);
  });

  it("without a place the location is missing", async () => {
    const store = editor();
    mockApi(routes(doc(), { [MASTER]: reply(200, master(null)) }));
    await store.open(null);
    expect(store.hasLocation).toBe(false);
  });

  it("an existing rule fills the form", async () => {
    const store = editor();
    mockApi(routes());
    await store.open("abends");
    expect(store.id).toBe("abends");
    expect(store.form.triggers).toEqual([{ kind: "time", at: "21:00", days: [] }]);
    expect(store.dirty).toBe(false);
  });

  it("a rule that cannot be shown is kept as it is and has no form to save", async () => {
    const store = editor();
    const deep = rule({ condition: { any: [{ sun: { is: "day" } }] } });
    mockApi(routes(doc([deep])));
    await store.open("abends");
    expect(store.unsupported).toEqual(deep);
    expect(await store.save()).toBe(false);
  });

  it("an unknown id is an error", async () => {
    const store = editor();
    mockApi(routes());
    await store.open("gibtsnicht");
    expect(store.error?.code).toBe("not_found");
  });

  it("dirty follows the changes", async () => {
    const store = editor();
    mockApi(routes());
    await store.open("abends");
    store.form.name = "Anders";
    expect(store.dirty).toBe(true);
  });
});

describe("saving", () => {
  const PUT_NEW = "PUT /api/v1/automations/morgens";

  it("a new rule gets an id from its name that is not taken, and the revision that was read", async () => {
    const store = editor();
    const api = mockApi(
      routes(doc([rule({ id: "morgens" })]), {
        "PUT /api/v1/automations/morgens_2": reply(200, { ok: true, state: null, revision: 8, restart_required: false }),
      }),
    );
    await store.open(null);
    store.form.name = "Morgens";
    store.form.triggers = [{ kind: "time", at: "07:00", days: [] }];
    store.form.actions = [{ device: "d", output: "o", do: "on", value: null }];
    expect(await store.save()).toBe(true);
    const sent = api.calls.find((c) => c.key.startsWith("PUT"))!;
    expect(sent.key).toBe("PUT /api/v1/automations/morgens_2");
    expect(sent.body).toMatchObject({ base_revision: 7, rule: { id: "morgens_2", name: "Morgens" } });
  });

  it("an existing rule keeps its id", async () => {
    const store = editor();
    const api = mockApi(
      routes(doc(), {
        "PUT /api/v1/automations/abends": reply(200, { ok: true, state: null, revision: 8, restart_required: false }),
      }),
    );
    await store.open("abends");
    store.form.name = "Spät";
    expect(await store.save()).toBe(true);
    expect(api.calls.find((c) => c.key.startsWith("PUT"))!.key).toBe("PUT /api/v1/automations/abends");
  });

  it("a refused rule shows where the mistake is", async () => {
    const store = editor();
    mockApi(routes(doc(), { "PUT /api/v1/automations/abends": invalid("3.action.1.output") }));
    await store.open("abends");
    expect(await store.save()).toBe(false);
    expect(store.error).toEqual({ code: "invalid_parameter", section: "action", index: 1 });
  });

  it("a stale revision keeps the entries, says so, and the next save carries the new revision", async () => {
    const store = editor();
    const answers = [stale(), reply(200, { ok: true, state: null, revision: 10, restart_required: false })];
    let reads = 0;
    const api = mockApi(
      routes(doc(), {
        // the first read has revision 7, every later one 9 (the rules changed meanwhile)
        [LIST]: () => reply(200, doc([rule()], { revision: reads++ === 0 ? 7 : 9 })),
        "PUT /api/v1/automations/abends": () => answers.shift()!,
      }),
    );
    await store.open("abends");
    store.form.name = "Mein Name";
    expect(await store.save()).toBe(false);
    expect(store.stale).toBe(true);
    expect(store.form.name).toBe("Mein Name");
    expect(await store.save()).toBe(true);
    const puts = api.calls.filter((c) => c.key.startsWith("PUT"));
    expect(puts.map((c) => (c.body as { base_revision: number }).base_revision)).toEqual([7, 9]);
  });

  it("rules from the file are not sent", async () => {
    const store = editor();
    const api = mockApi(routes(doc([rule()], { from_yaml: true })));
    await store.open("abends");
    expect(await store.save()).toBe(false);
    expect(await store.remove()).toBe(false);
    expect(api.calls.some((c) => c.key.startsWith("PUT") || c.key.startsWith("DELETE"))).toBe(false);
  });
});

describe("removing", () => {
  it("sends DELETE with the revision", async () => {
    const store = editor();
    const api = mockApi(
      routes(doc(), {
        "DELETE /api/v1/automations/abends": reply(200, { ok: true, state: null, revision: 8, restart_required: false }),
      }),
    );
    await store.open("abends");
    expect(await store.remove()).toBe(true);
    const sent = api.calls.find((c) => c.key.startsWith("DELETE"))!;
    expect(sent.body).toEqual({ base_revision: 7 });
  });
});

describe("where an error belongs", () => {
  it.each([
    ["0.trigger", "trigger", null],
    ["0.trigger.2.value", "trigger", 2],
    ["3.action.1.output", "action", 1],
    ["2.condition", "condition", null],
    ["0.name", "name", null],
    ["0.id", "top", null],
    ["", "top", null],
    ["something else", "top", null],
  ])("%s", (path, section, index) => {
    expect(errorTarget(path)).toEqual({ section, index });
  });
});

describe("what the review found", () => {
  it("a rule that does not exist leaves no form behind and cannot be saved", async () => {
    const store = editor();
    mockApi(routes(doc([rule()])));
    await store.open("abends"); // something is in the form now
    await store.open("gibtsnicht");
    expect(store.loaded).toBe(false);
    expect(store.form.name).toBe("");
    expect(store.form.actions).toEqual([]);
    expect(await store.save()).toBe(false);
  });

  it("an open that is overtaken by a later one does not fill the form", async () => {
    const store = editor();
    let gate!: () => void;
    const held = new Promise<void>((resolve) => (gate = resolve));
    let reads = 0;
    mockApi(
      routes(doc(), {
        [LIST]: async () => {
          if (reads++ === 0) await held; // the first read (rule a) is slow
          return reply(200, doc([rule({ id: "a", name: "A" }), rule({ id: "b", name: "B" })]));
        },
      }),
    );
    const first = store.open("a");
    await store.open("b");
    gate();
    await first;
    expect(store.id).toBe("b");
    expect(store.form.name).toBe("B");
  });

  it("a stale save of a rule that was changed meanwhile shows the new version and does not save it over", async () => {
    const store = editor();
    let reads = 0;
    const answers = [stale()];
    const api = mockApi(
      routes(doc(), {
        [LIST]: () => reply(200, doc([reads++ === 0 ? rule() : rule({ name: "Von einem anderen" })], { revision: reads === 1 ? 7 : 9 })),
        "PUT /api/v1/automations/abends": () => answers.shift() ?? reply(200, {}),
      }),
    );
    await store.open("abends");
    store.form.name = "Meine Änderung";
    expect(await store.save()).toBe(false);
    expect(store.stale).toBe(true);
    expect(store.replaced).toBe(true);
    expect(store.form.name).toBe("Von einem anderen");
    expect(store.dirty).toBe(false);
    expect(api.calls.filter((c) => c.key.startsWith("PUT"))).toHaveLength(1);
  });

  it("a stale save of a rule that was deleted meanwhile does not bring it back", async () => {
    const store = editor();
    let reads = 0;
    mockApi(
      routes(doc(), {
        [LIST]: () => reply(200, reads++ === 0 ? doc() : doc([], { revision: 9 })),
        "PUT /api/v1/automations/abends": stale,
      }),
    );
    await store.open("abends");
    store.form.name = "Meine Änderung";
    expect(await store.save()).toBe(false);
    expect(store.loaded).toBe(false);
    expect(store.error?.code).toBe("not_found");
    expect(await store.save()).toBe(false);
  });
});
