import { flushPromises, mount } from "@vue/test-utils";
import { createPinia, setActivePinia } from "pinia";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { useSession } from "../stores/session";
import { language } from "../text";
import BackupView from "../views/BackupView.vue";
import { mockApi, reply, START, defined, instance, type Routes } from "./helpers";

const LIST = "GET /api/v1/backups";
const RUN = "POST /api/v1/backups";
const SAVE = "PUT /api/v1/backups/settings";
const NAME = "confluxius-backup-20261122T033000Z.cfxbackup";
const FILE = `GET /api/v1/backups/${NAME}`;

function doc(overrides: Record<string, unknown> = {}) {
  return {
    state: "ok",
    running: false,
    enabled: true,
    last_success: "2026-11-22T03:30:00Z",
    last_error: null,
    next_run: "2026-11-23T03:30:00Z",
    same_device: false,
    owner: { name: "stefanie", since: "2026-11-01T10:00:00Z" },
    folder: "/var/backups/confluxius",
    items: [{ name: NAME, size: 26_214_400, created: "2026-11-22T03:30:00Z" }],
    settings: { enabled: true, time: "03:30", keep: 7, target: "" },
    settings_editable: true,
    revision: 4,
    restart_required: false,
    ...overrides,
  };
}

async function open(
  routes: Routes = {},
  { role = "operator", first = doc() }: { role?: "operator" | "viewer"; first?: object } = {},
) {
  const api = mockApi({ [LIST]: reply(200, first), ...routes });
  const pinia = createPinia();
  setActivePinia(pinia);
  const session = useSession();
  session.token = "tok";
  session.role = role;
  session.start = { ...START, language: "de", restart_available: false };
  const wrapper = mount(BackupView, { global: { plugins: [pinia] } });
  await flushPromises();
  return { wrapper, api, session };
}

const count = (calls: { key: string }[], key: string) => calls.filter((c) => c.key === key).length;

beforeEach(() => {
  vi.useFakeTimers();
  sessionStorage.clear();
  localStorage.clear();
  language.value = "de";
});
afterEach(() => {
  vi.useRealTimers();
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

describe("backup page, state", () => {
  it.each([
    [{ state: "ok" }, "Letzte Sicherung:"],
    [{ state: "ok", last_success: null }, "Noch keine Sicherung"],
    [{ state: "off" }, "ausgeschaltet"],
    [{ state: "target_unusable" }, "nicht vorhanden oder nicht beschreibbar"],
    [{ state: "key_unreadable" }, "Schlüsseldatei"],
    [{ state: "waiting_for_password" }, "Die Sicherung beginnt, sobald sich der erste Bediener einmal anmeldet."],
    [{ state: "failed", last_error: "no_space" }, "Nicht genug freier Platz"],
    [{ state: "failed", last_error: "RuntimeError" }, "RuntimeError"],
  ])("%o has its sentence", async (overrides, expected) => {
    const { wrapper } = await open({}, { first: doc(overrides) });
    expect(wrapper.get("[data-test=sentence]").text()).toContain(expected);
  });

  it("names whose password opens the files", async () => {
    const { wrapper } = await open();
    const owner = wrapper.get("[data-test=owner]").text();
    expect(owner).toContain("Die Dateien öffnen sich mit dem Passwort von stefanie.");
    expect(owner).toContain("Ohne dieses Passwort sind sie nicht lesbar.");
  });

  it("names a network drive and another disk, and warns for the same disk only", async () => {
    const network = await open({}, { first: doc({ target_kind: "network" }) });
    expect(network.wrapper.get("[data-test=target-kind]").text()).toContain("Netzlaufwerk");
    expect(network.wrapper.find("[data-test=same-device]").exists()).toBe(false);
    network.wrapper.unmount();
    const usb = await open({}, { first: doc({ target_kind: "other_device" }) });
    expect(usb.wrapper.get("[data-test=target-kind]").text()).toContain("anderen Datenträger");
    usb.wrapper.unmount();
    const same = await open({}, { first: doc({ same_device: true, target_kind: "same_device" }) });
    expect(same.wrapper.find("[data-test=target-kind]").exists()).toBe(false);
    same.wrapper.unmount();
  });

  it("warns when the folder is on the same disk", async () => {
    const { wrapper } = await open({}, { first: doc({ same_device: true }) });
    expect(wrapper.get("[data-test=same-device]").text()).toContain(
      "Der Ordner liegt auf demselben Datenträger wie die Daten. Laden Sie gelegentlich eine Sicherung herunter.",
    );
  });

  it("lists the files with date and size", async () => {
    const { wrapper } = await open();
    const row = wrapper.get("[data-test=file]").text();
    expect(row).toContain("2026");
    expect(row).toContain("25 MB");
  });

  it("says that there are none", async () => {
    const { wrapper } = await open({}, { first: doc({ items: [] }) });
    expect(wrapper.find("[data-test=empty]").exists()).toBe(true);
  });
});

describe("backup page, run now", () => {
  it("starts a backup and asks again until it is over, then stops asking", async () => {
    const answers = [doc(), doc({ running: true }), doc({ running: true }), doc()];
    const { wrapper, api } = await open({
      [LIST]: () => reply(200, answers.shift() ?? doc()),
      [RUN]: reply(202, { ok: true }),
    });
    await wrapper.get("[data-test=start]").trigger("click");
    await flushPromises();
    expect(count(api.calls, RUN)).toBe(1);
    expect(wrapper.find("[data-test=running]").exists()).toBe(true);
    expect(wrapper.get("[data-test=start]").attributes("disabled")).toBeDefined();
    await vi.advanceTimersByTimeAsync(2000);
    await vi.advanceTimersByTimeAsync(2000);
    expect(wrapper.find("[data-test=running]").exists()).toBe(false);
    await vi.advanceTimersByTimeAsync(10_000);
    expect(count(api.calls, LIST)).toBe(4);
  });

  it("stops asking when the page is left", async () => {
    const { wrapper, api } = await open({}, { first: doc({ running: true }) });
    wrapper.unmount();
    await vi.advanceTimersByTimeAsync(10_000);
    expect(count(api.calls, LIST)).toBe(1);
  });

  it("shows why the server refused", async () => {
    const body = { error: { code: "backup_running", params: {}, message: "x" } };
    const { wrapper } = await open({ [RUN]: reply(409, body) });
    await wrapper.get("[data-test=start]").trigger("click");
    await flushPromises();
    expect(wrapper.get("[data-test=start-failure]").text()).toContain("läuft bereits");
  });

  it("cannot be started while it waits for the password", async () => {
    const { wrapper } = await open({}, { first: doc({ state: "waiting_for_password" }) });
    expect(wrapper.get("[data-test=start]").attributes("disabled")).toBeDefined();
  });
});

describe("backup page, download", () => {
  function browser() {
    const clicked: { href: string; download: string }[] = [];
    URL.createObjectURL = vi.fn(() => "blob:made");
    URL.revokeObjectURL = vi.fn();
    vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(function (this: HTMLAnchorElement) {
      clicked.push({ href: this.href, download: this.download });
    });
    return clicked;
  }

  it("reads the file with the token in the header, never in the address", async () => {
    const clicked = browser();
    const { wrapper, api } = await open({ [FILE]: () => new Response("bytes") });
    await wrapper.get("[data-test=download]").trigger("click");
    await flushPromises();
    const call = defined(api.fetchMock.mock.calls.find(([url]) => url.endsWith(NAME)));
    expect(call[0]).toBe(`/api/v1/backups/${NAME}`);
    expect(call[0]).not.toContain("tok");
    expect(instance(defined(call[1]).headers, Headers).get("Authorization")).toBe("Bearer tok");
    expect(clicked).toEqual([{ href: "blob:made", download: NAME }]);
    await vi.advanceTimersByTimeAsync(60_000);
    expect(URL.revokeObjectURL).toHaveBeenCalledWith("blob:made");
  });

  it("shows a failure as a message", async () => {
    const clicked = browser();
    const body = { error: { code: "unknown_backup", params: {}, message: "x" } };
    const { wrapper } = await open({ [FILE]: reply(404, body) });
    await wrapper.get("[data-test=download]").trigger("click");
    await flushPromises();
    expect(wrapper.get("[data-test=list-failure]").text()).toContain("gibt es nicht");
    expect(clicked).toEqual([]);
  });

  it("signs out when the token is refused", async () => {
    browser();
    const body = { error: { code: "unauthorized", params: {}, message: "x" } };
    const { wrapper, session } = await open({ [FILE]: reply(401, body) });
    await wrapper.get("[data-test=download]").trigger("click");
    await flushPromises();
    expect(session.token).toBeNull();
  });
});

describe("backup page, settings", () => {
  it("sends the base revision and only what was changed, then names the restart", async () => {
    const { wrapper, api } = await open({ [SAVE]: reply(200, { ok: true, revision: 5, restart_required: true }) });
    await wrapper.get("#backup-keep").setValue("3");
    await wrapper.get("form").trigger("submit");
    await flushPromises();
    expect(defined(api.calls.find((c) => c.key === SAVE)).body).toEqual({ base_revision: 4, values: { keep: 3 } });
    expect(wrapper.get("[data-test=saved]").text()).toContain("Neustart");
  });

  it("sends nothing when nothing was changed", async () => {
    const { wrapper, api } = await open();
    await wrapper.get("form").trigger("submit");
    await flushPromises();
    expect(count(api.calls, SAVE)).toBe(0);
  });

  it("reloads and says so when the configuration changed meanwhile", async () => {
    const body = { error: { code: "stale_revision", params: { active: 6 }, message: "x" }, issues: [] };
    const { wrapper, api } = await open({ [SAVE]: reply(409, body) });
    await wrapper.get("#backup-keep").setValue("3");
    await wrapper.get("form").trigger("submit");
    await flushPromises();
    expect(count(api.calls, LIST)).toBe(2);
    expect(wrapper.find("[data-test=stale]").exists()).toBe(true);
    expect(instance(wrapper.get("#backup-keep").element, HTMLInputElement).value).toBe("7");
  });

  it("shows the findings of the configuration check", async () => {
    const issue = { path: ["storage", "backup", "keep"], code: "too_small", params: {}, message: "keep zu klein", hint: "" };
    const body = { error: { code: "invalid", params: {}, message: "x" }, issues: [issue] };
    const { wrapper } = await open({ [SAVE]: reply(422, body) });
    await wrapper.get("#backup-keep").setValue("0");
    await wrapper.get("form").trigger("submit");
    await flushPromises();
    expect(wrapper.find("[data-test=issues]").exists()).toBe(true);
  });

  it("says where the settings are when the file owns them", async () => {
    const { wrapper } = await open({}, { first: doc({ settings_editable: false }) });
    expect(wrapper.get("[data-test=yaml]").text()).toContain(
      "Diese Einstellungen stehen in confluxius.yaml im Abschnitt storage.backup und werden dort geändert.",
    );
    expect(wrapper.find("[data-test=save]").exists()).toBe(false);
    expect(wrapper.get("#backup-keep").attributes("disabled")).toBeDefined();
  });

  it("asks only the operator to restart", async () => {
    const pending = { first: doc({ restart_required: true }) };
    expect((await open({}, pending)).wrapper.find("[data-test=restart-hint]").exists()).toBe(true);
    const viewer = await open({}, { ...pending, role: "viewer" });
    expect(viewer.wrapper.find("[data-test=restart-hint]").exists()).toBe(false);
  });

  it("offers a viewer no action", async () => {
    const { wrapper } = await open({}, { role: "viewer", first: doc({ folder: null }) });
    for (const name of ["start", "download", "save", "folder"]) {
      expect(wrapper.find(`[data-test=${name}]`).exists()).toBe(false);
    }
    for (const id of ["enabled", "time", "keep", "target"]) {
      expect(wrapper.get(`#backup-${id}`).attributes("disabled")).toBeDefined();
    }
  });
});
