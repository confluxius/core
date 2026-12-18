import { flushPromises, mount } from "@vue/test-utils";
import { createPinia, setActivePinia } from "pinia";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { createMemoryHistory } from "vue-router";
import type { NotificationDevice, NotificationsDoc } from "../api/types";
import { createAppRouter } from "../router";
import { newTopic } from "../stores/notificationDraft";
import { useSession } from "../stores/session";
import { language } from "../text";
import NotificationsView from "../views/NotificationsView.vue";
import { control, mockApi, readPath, reply, START, type Routes } from "./helpers";

const READ = "GET /api/v1/notifications";
const SAVE = "PUT /api/v1/notifications";
const TRIAL = "POST /api/v1/notifications/test";
const NIGHT = "PATCH /api/v1/integrations/dach";
const CHATS = "POST /api/v1/notifications/telegram/chats";

const night = (extra: Partial<NotificationDevice["night"]> = {}) => ({
  asked: false, answer: null, own_times: false, editable: true, ...extra,
});
const device = (id: string, extra: Partial<NotificationDevice> = {}): NotificationDevice => ({
  id, name: id, watched: false, limited: false, night: night(), ...extra,
});

function doc(extra: Partial<NotificationsDoc> = {}): NotificationsDoc {
  return {
    revision: 4,
    from_yaml: false,
    enabled: true,
    after_minutes: 15,
    location_set: true,
    channel: "ntfy",
    ntfy: { server: "https://ntfy.sh", topic: "altes-thema", topic_set: true, token_set: false },
    telegram: { token_set: false, chat_id: "", chat_set: false, chat_name: "" },
    devices: [
      device("dach", { name: "Wechselrichter Dach", night: night({ asked: true }) }),
      device("zaehler", { name: "Stromzähler", watched: true }),
    ],
    outages: [],
    delivery: { waiting: 0, dropped: 0, last_delivered: null, problem: null },
    ...extra,
  };
}

const saved = (revision: number) => reply(200, { ok: true, state: null, revision, restart_required: false });
const refused = (status: number, code: string, params: object = {}, extra: object = {}) =>
  reply(status, { error: { code, message: code, params }, ...extra });

async function open(
  first: NotificationsDoc = doc(),
  routes: Routes = {},
  role: "operator" | "viewer" = "operator",
) {
  let current = first;
  const api = mockApi({ [READ]: () => reply(200, current), ...routes });
  const pinia = createPinia();
  setActivePinia(pinia);
  const session = useSession();
  session.token = "tok";
  session.role = role;
  session.start = { ...START, language: "de", restart_available: false };
  const router = createAppRouter(createMemoryHistory());
  const wrapper = mount(NotificationsView, { global: { plugins: [pinia, router] }, attachTo: document.body });
  await flushPromises();
  const value = (id: string) => control(wrapper.get(`#${id}`).element).value;
  const press = async (name: string) => {
    await wrapper.get(`[data-test=${name}]`).trigger("click");
    await flushPromises();
  };
  const submit = async () => {
    await wrapper.get("form").trigger("submit");
    await flushPromises();
  };
  const sent = () => api.calls.filter((c) => !c.key.startsWith("GET"));
  return { wrapper, api, value, press, submit, sent, change: (next: NotificationsDoc) => (current = next) };
}

beforeEach(() => {
  vi.useFakeTimers();
  sessionStorage.clear();
  localStorage.clear();
  language.value = "de";
});
afterEach(() => {
  vi.useRealTimers();
  vi.unstubAllGlobals();
  document.body.innerHTML = "";
});

describe("the topic", () => {
  it("is random and fits the rules of ntfy", () => {
    const topics = new Set(Array.from({ length: 50 }, newTopic));
    expect(topics.size).toBe(50);
    for (const topic of topics) expect(topic).toMatch(/^confluxius-[a-z0-9]{20}$/);
  });

  it("is suggested while none is stored, and the suggestion stays", async () => {
    const empty = doc({ ntfy: { server: "https://ntfy.sh", topic: "", topic_set: false, token_set: false } });
    const { value, press } = await open(empty);
    const first = value("ntfy-topic");
    expect(first).toMatch(/^confluxius-/);
    await vi.advanceTimersByTimeAsync(6000);
    expect(value("ntfy-topic")).toBe(first);
    await press("new-topic"); // nobody reads the old one: no question
    expect(value("ntfy-topic")).not.toBe(first);
  });

  it("is replaced only after a question once it is stored", async () => {
    const { wrapper, value, press } = await open();
    await press("new-topic");
    expect(value("ntfy-topic")).toBe("altes-thema");
    await press("confirm-cancel");
    expect(value("ntfy-topic")).toBe("altes-thema");
    await press("new-topic");
    await press("confirm-ok");
    expect(value("ntfy-topic")).toMatch(/^confluxius-/);
    expect(wrapper.find("[data-test=confirm-dialog]").exists()).toBe(false);
  });
});

describe("saving", () => {
  it("sends the settings; topic and token only if they were changed", async () => {
    const { wrapper, submit, sent } = await open(doc(), { [SAVE]: saved(5) });
    await wrapper.get("#notify-after").setValue("30");
    await submit();
    expect(sent().map((c) => c.body)).toEqual([
      {
        base_revision: 4,
        settings: {
          enabled: true,
          after_minutes: 30,
          backup: true,
          devices: ["zaehler"],
          channel: "ntfy",
          ntfy: { server: "https://ntfy.sh" },
          telegram: { chat_id: "", chat_name: "" },
        },
      },
    ]);
    expect(wrapper.find("[data-test=saved]").exists()).toBe(true);
  });

  it("sends a typed topic and token, and null for a token that is to go", async () => {
    const first = doc({ ntfy: { server: "https://ntfy.sh", topic: "a", topic_set: true, token_set: true } });
    const { wrapper, submit, sent } = await open(first, { [SAVE]: () => saved(5) });
    await wrapper.get("#ntfy-topic").setValue(" neu ");
    await wrapper.get("#ntfy-token").setValue("tk_1");
    await submit();
    await wrapper.get("[data-test=token-remove]").setValue(true);
    await submit();
    const targets = sent().map((c) => readPath(c.body, "settings", "ntfy"));
    expect(targets).toEqual([
      { server: "https://ntfy.sh", topic: "neu", token: "tk_1" },
      { server: "https://ntfy.sh", token: null },
    ]);
  });

  it("needs an answer for an inverter that is watched", async () => {
    const { wrapper, submit, sent } = await open();
    expect(wrapper.find("[data-test=night-dach]").exists()).toBe(false);
    await wrapper.get("[data-test=watch-dach]").setValue(true);
    expect(wrapper.find("[data-test=night-missing-dach]").exists()).toBe(true);
    expect(control(wrapper.get("[data-test=save]").element).disabled).toBe(true);
    await submit();
    expect(sent()).toEqual([]);
  });

  it("saves the answer first, an hour away from the sun, and goes on with its revision", async () => {
    const { wrapper, submit, sent } = await open(doc(), { [NIGHT]: saved(5), [SAVE]: saved(6) });
    await wrapper.get("[data-test=watch-dach]").setValue(true);
    await wrapper.get("[data-test=night-yes-dach]").setValue(true);
    await submit();
    expect(sent().map((c) => [c.key, c.body])).toEqual([
      [
        NIGHT,
        {
          base_revision: 4,
          changes: {
            availability: { offline_at_night: true, after_sunset_minutes: -60, before_sunrise_minutes: -60 },
          },
        },
      ],
      [SAVE, expect.objectContaining({ base_revision: 5 })],
    ]);
    expect(sent()[1]?.body).toMatchObject({ settings: { devices: ["dach", "zaehler"] } });
  });

  it("leaves times of one's own alone, and sends no answer that is stored already", async () => {
    const own = device("dach", { watched: true, night: night({ asked: true, answer: false, own_times: true }) });
    const { wrapper, submit, sent } = await open(doc({ devices: [own] }), {
      [NIGHT]: saved(5), [SAVE]: () => saved(6),
    });
    await submit();
    expect(sent().map((c) => c.key)).toEqual([SAVE]);
    await wrapper.get("[data-test=night-yes-dach]").setValue(true);
    await submit();
    expect(sent()[1]?.body).toMatchObject({ changes: { availability: { offline_at_night: true } } });
    expect(JSON.stringify(sent()[1]?.body)).not.toContain("minutes");
  });

  it("stops when an answer is refused; the entries stay", async () => {
    const issues = [{ path: [], code: "requires_location", params: {}, message: "x", hint: "y" }];
    const { wrapper, submit, sent } = await open(doc(), {
      [NIGHT]: refused(422, "invalid", {}, { issues }), [SAVE]: saved(6),
    });
    await wrapper.get("[data-test=watch-dach]").setValue(true);
    await wrapper.get("[data-test=night-yes-dach]").setValue(true);
    await wrapper.get("#notify-after").setValue("45");
    await submit();
    expect(sent().map((c) => c.key)).toEqual([NIGHT]);
    expect(wrapper.get("[data-test=save-failure]").text()).toContain("Standort");
    expect(control(wrapper.get("#notify-after").element).value).toBe("45");
    expect(wrapper.find("[data-test=saved]").exists()).toBe(false);
  });

  it("names the field that is wrong", async () => {
    const { wrapper, submit } = await open(doc(), {
      [SAVE]: refused(422, "invalid_parameter", { name: "ntfy.server" }),
    });
    await submit();
    expect(wrapper.get("[data-test=save-failure]").text()).toContain("Adresse des Servers ist ungültig");
  });

  it("does not overwrite a change from elsewhere without saying so", async () => {
    const { wrapper, submit, sent, change } = await open(doc(), {
      [SAVE]: () => refused(409, "stale_revision", { active: 9 }),
    });
    await wrapper.get("#notify-after").setValue("30");
    change(doc({ revision: 9, after_minutes: 60 }));
    await vi.advanceTimersByTimeAsync(6000);
    await submit();
    expect(sent()[0]?.body).toMatchObject({ base_revision: 4 });
    expect(wrapper.find("[data-test=stale]").exists()).toBe(true);
    expect(control(wrapper.get("#notify-after").element).value).toBe("30");
    await submit();
    expect(sent()[1]?.body).toMatchObject({ base_revision: 9, settings: { after_minutes: 30 } });
  });

  it("a change of something else elsewhere is no conflict", async () => {
    const { wrapper, submit, sent, change } = await open(doc(), { [SAVE]: saved(10) });
    await wrapper.get("#notify-after").setValue("30");
    change(doc({ revision: 9 }));
    await vi.advanceTimersByTimeAsync(6000);
    expect(control(wrapper.get("#notify-after").element).value).toBe("30");
    await submit();
    expect(sent()[0]?.body).toMatchObject({ base_revision: 9 });
  });
});

describe("the trial message", () => {
  it("goes to what was typed and says when the server took it", async () => {
    let answer: (value: Response) => void = () => undefined;
    const { wrapper, press, sent } = await open(doc(), {
      [TRIAL]: () => new Promise<Response>((resolve) => (answer = resolve)),
    });
    await wrapper.get("#ntfy-topic").setValue("neu");
    await press("trial");
    expect(control(wrapper.get("[data-test=trial]").element).disabled).toBe(true);
    answer(reply(200, { ok: true }));
    await flushPromises();
    expect(sent()[0]?.body).toEqual({ channel: "ntfy", ntfy: { server: "https://ntfy.sh", topic: "neu" } });
    expect(wrapper.get("[data-test=trial-ok]").text()).toMatch(/Um \d\d:\d\d Uhr vom Server angenommen/);
  });

  it("says why it failed", async () => {
    const { wrapper, press } = await open(doc(), { [TRIAL]: refused(502, "notifications_unreachable") });
    await press("trial");
    expect(wrapper.get("[data-test=trial-failure]").text()).toContain("nicht erreichbar");
    expect(wrapper.find("[data-test=trial-ok]").exists()).toBe(false);
  });
});

describe("what the page says", () => {
  it("about devices that are not watched, and about MQTT", async () => {
    const devices = [device("a"), device("b"), device("c", { watched: true, limited: true })];
    const { wrapper } = await open(doc({ devices }));
    expect(wrapper.get("[data-test=unwatched]").text()).toBe("2 Geräte werden nicht überwacht.");
    expect(wrapper.get("[data-test=limited-c]").text()).toContain("nur der Ausfall des Brokers");
    await wrapper.get("[data-test=watch-a]").setValue(true);
    expect(wrapper.get("[data-test=unwatched]").text()).toBe("1 Gerät wird nicht überwacht.");
    expect(wrapper.text()).toContain("wenn es selbst, der Raspberry Pi oder das Internet ausfällt");
  });

  it("about a missing location", async () => {
    const { wrapper } = await open(doc({ location_set: false }));
    await wrapper.get("[data-test=watch-dach]").setValue(true);
    expect(wrapper.find("[data-test=night-location-dach]").exists()).toBe(false);
    await wrapper.get("[data-test=night-yes-dach]").setValue(true);
    expect(wrapper.get("[data-test=night-location-dach] a").attributes("href")).toBe("/stammdaten");
    expect(control(wrapper.get("[data-test=save]").element).disabled).toBe(true);
  });

  it("about a device of the configuration file", async () => {
    const own = device("dach", { watched: true, night: night({ asked: true, answer: false, editable: false }) });
    const { wrapper } = await open(doc({ devices: [own] }));
    expect(wrapper.find("[data-test=night-yes-dach]").exists()).toBe(false);
    expect(wrapper.get("[data-test=night-yaml-dach]").text()).toContain("Schweigt nachts: nein");
    expect(control(wrapper.get("[data-test=save]").element).disabled).toBe(false);
  });

  it("about the delivery", async () => {
    const { wrapper } = await open(
      doc({ delivery: { waiting: 2, dropped: 1, last_delivered: "2026-12-17T10:42:00Z", problem: "notifications_refused" } }),
    );
    const shown = wrapper.get("[data-test=delivery]").text();
    expect(shown).toContain("Wartende Meldungen: 2");
    expect(shown).toContain("verworfen: 1");
    expect(shown).toContain("Prüfen Sie Thema und Token");
  });

  it("that the file holds the settings", async () => {
    const { wrapper } = await open(doc({ from_yaml: true }));
    expect(wrapper.find("[data-test=yaml]").exists()).toBe(true);
    expect(wrapper.find("[data-test=save]").exists()).toBe(false);
    expect(control(wrapper.get("#notify-after").element).disabled).toBe(true);
    expect(wrapper.find("[data-test=trial]").exists()).toBe(true); // trying it changes nothing
  });

  it("to a viewer: no topic and no buttons", async () => {
    const hidden = doc({ ntfy: { server: "https://ntfy.sh", topic: null, topic_set: true, token_set: false } });
    const { wrapper } = await open(hidden, {}, "viewer");
    expect(wrapper.find("#ntfy-topic").exists()).toBe(false);
    for (const name of ["save", "trial", "new-topic"]) {
      expect(wrapper.find(`[data-test=${name}]`).exists()).toBe(false);
    }
    expect(control(wrapper.get("[data-test=watch-dach]").element).disabled).toBe(true);
  });

  it("when it cannot be loaded", async () => {
    const { wrapper } = await open(doc(), { [READ]: refused(503, "config_unavailable") });
    expect(wrapper.find("[data-test=load-failed]").exists()).toBe(true);
    expect(wrapper.find("form").exists()).toBe(false);
  });
});

describe("Telegram", () => {
  const TOKEN = "123456:ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghi";
  const FOUND = {
    bot: { username: "pv_bot", name: "PV" },
    chats: [
      { id: "7", type: "private", name: "Stefan" },
      { id: "-42", type: "group", name: "Familie" },
    ],
  };
  const onTelegram = (extra: Partial<NotificationsDoc> = {}) =>
    doc({ channel: "telegram", telegram: { token_set: true, chat_id: "7", chat_set: true, chat_name: "Stefan" }, ...extra });

  it("is chosen instead of ntfy and shows its steps", async () => {
    const { wrapper } = await open();
    expect(wrapper.find("[data-test=telegram]").exists()).toBe(false);
    await wrapper.get("[data-test=channel-telegram]").setValue(true);
    expect(wrapper.find("[data-test=telegram]").text()).toContain("@BotFather");
    expect(wrapper.find("#ntfy-topic").exists()).toBe(false);
  });

  it("finds the chats with the typed token, and saves the one chosen", async () => {
    const { wrapper, press, submit, sent } = await open(doc(), {
      [CHATS]: reply(200, FOUND),
      [SAVE]: saved(5),
    });
    await wrapper.get("[data-test=channel-telegram]").setValue(true);
    await wrapper.get("#telegram-token").setValue(` ${TOKEN} `);
    await press("chat-search");
    expect(sent()[0]?.body).toEqual({ token: TOKEN });
    expect(wrapper.get("[data-test=bot]").text()).toContain("@pv_bot");
    await wrapper.get("[data-test=chat--42]").setValue(true);
    expect(wrapper.get("[data-test=chat-chosen]").text()).toContain("Familie");
    await submit();
    expect(readPath(sent()[1]?.body, "settings", "channel")).toBe("telegram");
    expect(readPath(sent()[1]?.body, "settings", "telegram")).toEqual({
      token: TOKEN, chat_id: "-42", chat_name: "Familie",
    });
  });

  it("asks with the stored token when none is typed, and keeps it", async () => {
    const { wrapper, press, submit, sent } = await open(onTelegram(), {
      [CHATS]: reply(200, FOUND),
      [SAVE]: saved(5),
    });
    expect(wrapper.get("#telegram-token").attributes("placeholder")).toBe("gespeichert");
    await press("chat-search");
    expect(sent()[0]?.body).toEqual({});
    await submit();
    expect(readPath(sent()[1]?.body, "settings", "telegram")).toEqual({ chat_id: "7", chat_name: "Stefan" });
  });

  it("says when no chat wrote, and why a search failed", async () => {
    let answer = reply(200, { bot: FOUND.bot, chats: [] });
    const { wrapper, press } = await open(onTelegram(), { [CHATS]: () => answer });
    await press("chat-search");
    expect(wrapper.get("[data-test=chats-none]").text()).toContain("/start@pv_bot");
    answer = refused(422, "notifications_token_invalid");
    await press("chat-search");
    expect(wrapper.get("[data-test=chats-failure]").text()).toContain("BotFather");
    expect(wrapper.find("[data-test=chats-none]").exists()).toBe(false);
  });

  it("sends a trial message to the chosen chat", async () => {
    const { press, sent } = await open(onTelegram(), { [TRIAL]: reply(200, { ok: true }) });
    await press("trial");
    expect(sent()[0]?.body).toEqual({ channel: "telegram", telegram: { chat_id: "7", chat_name: "Stefan" } });
  });

  it("needs a chat before it is saved", async () => {
    const { wrapper, submit, sent } = await open(doc(), { [SAVE]: saved(5) });
    await wrapper.get("[data-test=channel-telegram]").setValue(true);
    expect(wrapper.find("[data-test=chat-missing]").exists()).toBe(true);
    await submit();
    expect(sent()).toEqual([]);
  });

  it("asks for a chat only while notifications are on", async () => {
    const { wrapper } = await open(doc({ enabled: false }));
    await wrapper.get("[data-test=channel-telegram]").setValue(true);
    expect(wrapper.find("[data-test=chat-missing]").exists()).toBe(false);
    await wrapper.get("#notify-enabled").setValue(true);
    expect(wrapper.find("[data-test=chat-missing]").exists()).toBe(true);
  });

  it("shows a viewer a chat that has no name as chosen", async () => {
    const hidden = onTelegram({ telegram: { token_set: true, chat_id: null, chat_set: true, chat_name: "" } });
    const { wrapper } = await open(hidden, {}, "viewer");
    expect(wrapper.find("[data-test=chat-missing]").exists()).toBe(false);
    expect(wrapper.find("[data-test=chat-chosen]").exists()).toBe(true);
  });

  it("forgets the chat of the old bot when a new token is typed", async () => {
    const { wrapper, submit, sent } = await open(onTelegram(), { [SAVE]: saved(5) });
    await wrapper.get("#telegram-token").setValue(TOKEN);
    expect(wrapper.find("[data-test=chat-missing]").exists()).toBe(true);
    await submit();
    expect(sent()).toEqual([]);
  });

  it("shows a viewer only the way and the chat", async () => {
    const hidden = onTelegram({ telegram: { token_set: true, chat_id: null, chat_set: true, chat_name: "Stefan" } });
    const { wrapper } = await open(hidden, {}, "viewer");
    expect(wrapper.get("[data-test=chat-chosen]").text()).toContain("Stefan");
    expect(wrapper.find("#telegram-token").exists()).toBe(false);
    expect(wrapper.find("[data-test=chat-search]").exists()).toBe(false);
    expect(control(wrapper.get("[data-test=channel-ntfy]").element).disabled).toBe(true);
  });
});
