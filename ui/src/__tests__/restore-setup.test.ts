import { flushPromises, mount, type VueWrapper } from "@vue/test-utils";
import { createPinia, setActivePinia } from "pinia";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { createMemoryHistory } from "vue-router";
import { createAppRouter } from "../router";
import { language } from "../text";
import SetupView from "../views/SetupView.vue";
import { nth, reply, defined, instance } from "./helpers";

const CODE = "K7M2-PX9R-W4TD";
const START = { language: "de", setup_pending: true, setup_local: true, version: "1" };
const UI = "GET /api/v1/ui/start";
const STATUS = "GET /api/v1/restore";
const SEND = "PUT /api/v1/restore/file";
const CHECK = "POST /api/v1/restore/check";
const CONFIRM = "POST /api/v1/restore/confirm";
const DISCARD = "DELETE /api/v1/restore";

const INFO = {
  created: "2026-11-22T04:00:00Z",
  version: "0.1.0",
  databases: ["confluxius.db", "config.db", "auth.db"],
  missing: ["closings.db"],
  configuration: true,
  secrets: true,
  operators: ["stefanie"],
};

function status(state: string, extra: Record<string, unknown> = {}) {
  return { state, problem: null, info: null, restart_available: true, ...extra };
}

interface Call {
  key: string;
  url: string;
  headers: Headers;
  body: unknown;
}

/** The connection breaks: the request gets no answer. */
const LOST = new Response(null, { status: 299 });

/** Answers by "METHOD /path"; a list is answered one by one, its last entry stays. */
function server(routes: Record<string, Response | Response[]>) {
  const calls: Call[] = [];
  vi.stubGlobal(
    "fetch",
    vi.fn(async (url: string, init: RequestInit = {}) => {
      const key = `${init.method ?? "GET"} ${url}`;
      calls.push({ key, url, headers: new Headers(init.headers), body: init.body });
      const found = routes[key];
      if (found === undefined) throw new Error(`unexpected request ${key}`);
      const answer = !Array.isArray(found) ? found : found.length > 1 ? defined(found.shift()) : nth(found, 0);
      if (answer === LOST) throw new TypeError("connection lost");
      return answer.clone();
    }),
  );
  return { calls, count: (key: string) => calls.filter((c) => c.key === key).length };
}

const mounted: VueWrapper[] = [];

async function open(routes: Record<string, Response | Response[]> = {}, start: object = START) {
  const api = server({ [UI]: reply(200, start), ...routes });
  const pinia = createPinia();
  setActivePinia(pinia);
  const router = createAppRouter(createMemoryHistory());
  await router.push("/einrichtung");
  await router.isReady();
  const wrapper = mount(SetupView, { global: { plugins: [pinia, router] } });
  mounted.push(wrapper);
  await flushPromises();
  return { wrapper, api, router };
}

const FILE = new File(["cfx-bytes"], "confluxius-backup.cfxbackup");

async function fill(wrapper: VueWrapper, password = "correct horse") {
  await wrapper.get("[data-test=choose-restore]").trigger("click");
  await wrapper.get("#restore-code").setValue(CODE);
  const input = instance(wrapper.get("#restore-file").element, HTMLInputElement);
  Object.defineProperty(input, "files", { value: [FILE], configurable: true });
  await wrapper.get("#restore-file").trigger("change");
  await wrapper.get("#restore-password").setValue(password);
  await wrapper.get("form").trigger("submit");
  await flushPromises();
}

const wait = async () => {
  await vi.advanceTimersByTimeAsync(2000);
  await flushPromises();
};

const uploaded = (extra: Record<string, unknown> = {}) => ({
  [SEND]: reply(201, status("uploaded")),
  [CHECK]: reply(202, status("checking")),
  ...extra,
});

beforeEach(() => {
  vi.useFakeTimers();
  sessionStorage.clear();
  localStorage.clear();
  language.value = "de";
});
afterEach(() => {
  mounted.splice(0).forEach((w) => w.unmount());
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

describe("choice at the first setup", () => {
  it("asks first, and a new setup shows the form of the first user", async () => {
    const { wrapper } = await open();
    expect(wrapper.text()).not.toContain("Legen wir den ersten Benutzer an");
    expect(wrapper.find("#setup-code").exists()).toBe(false);
    expect(wrapper.find("[data-test=choose-restore]").exists()).toBe(true);
    await wrapper.get("[data-test=choose-new]").trigger("click");
    expect(wrapper.find("#setup-code").exists()).toBe(true);
    await wrapper.get("[data-test=back]").trigger("click");
    expect(wrapper.find("[data-test=choose-new]").exists()).toBe(true);
  });

  it("offers nothing from another device", async () => {
    const { wrapper } = await open({}, { ...START, setup_local: false });
    expect(wrapper.find("[data-test=choose-restore]").exists()).toBe(false);
    expect(wrapper.text()).toContain("setup-code.txt");
  });

  it("says why the last restore failed", async () => {
    const start = { ...START, restore: { confirmed: false, failed: "checksum_mismatch" } };
    const { wrapper } = await open({}, start);
    expect(wrapper.get("[data-test=restore-failed]").text()).toContain("beschädigt");
    expect(wrapper.find("[data-test=choose-new]").exists()).toBe(true);
  });

  it("waits at once when a restore was confirmed", async () => {
    const start = { ...START, restore: { confirmed: true, failed: null } };
    const { wrapper } = await open({}, start);
    expect(wrapper.find("[data-test=waiting]").exists()).toBe(true);
    expect(wrapper.find("[data-test=choose-new]").exists()).toBe(false);
  });
});

describe("upload and check", () => {
  it("sends the file as the body and the code only in the header", async () => {
    const { wrapper, api } = await open(uploaded({ [STATUS]: reply(200, status("checking")) }));
    await fill(wrapper);
    const sent = defined(api.calls.find((c) => c.key === SEND));
    expect(sent.body).toBe(FILE);
    expect(sent.headers.get("X-Setup-Code")).toBe(CODE);
    const check = defined(api.calls.find((c) => c.key === CHECK));
    expect(JSON.parse(String(check.body))).toEqual({ password: "correct horse" });
    expect(check.headers.get("X-Setup-Code")).toBe(CODE);
    expect(api.calls.some((c) => c.url.includes(CODE))).toBe(false);
    expect(wrapper.text()).toContain("einige Minuten");
    await wait();
    await wait();
    expect(api.count(STATUS)).toBeGreaterThanOrEqual(2);
  });

  it("shows a refusal of the upload on the form", async () => {
    const body = { error: { code: "setup_code_invalid", params: {}, message: "no" } };
    const { wrapper, api } = await open({ [SEND]: reply(401, body) });
    await fill(wrapper);
    expect(wrapper.find("#restore-code").exists()).toBe(true);
    expect(wrapper.get("[role=alert]").text()).not.toBe("no");
    expect(api.count(CHECK)).toBe(0);
  });

  it("asks only for the password again when it was wrong", async () => {
    const wrong = status("uploaded", { problem: "password_wrong" });
    const { wrapper, api } = await open(uploaded({ [STATUS]: reply(200, wrong) }));
    await fill(wrapper, "wrong one");
    await wait();
    expect(wrapper.text()).toContain("Es gilt das Passwort, das beim Erstellen der Datei galt.");
    expect(wrapper.find("#restore-file").exists()).toBe(false);
    await wrapper.get("#restore-password").setValue("correct horse");
    await wrapper.get("form").trigger("submit");
    await flushPromises();
    expect(api.count(SEND)).toBe(1);
    expect(api.count(CHECK)).toBe(2);
  });

  it("returns to the form with the reason when the file is refused", async () => {
    const bad = status("idle", { problem: "version_too_new" });
    const { wrapper } = await open(uploaded({ [STATUS]: reply(200, bad) }));
    await fill(wrapper);
    await wait();
    expect(wrapper.find("#restore-file").exists()).toBe(true);
    expect(wrapper.get("[role=alert]").text()).toContain("neueren");
  });

  it("goes on asking after a reload during the check", async () => {
    sessionStorage.setItem("confluxius.setup-code", CODE);
    const { wrapper, api } = await open({
      [STATUS]: [reply(200, status("checking")), reply(200, status("checked", { info: INFO }))],
    });
    expect(wrapper.text()).toContain("einige Minuten");
    await wait();
    expect(wrapper.find("[data-test=summary]").exists()).toBe(true);
    expect(defined(api.calls.find((c) => c.key === STATUS)).headers.get("X-Setup-Code")).toBe(CODE);
  });

  it("forgets a code that no longer fits after a reload", async () => {
    sessionStorage.setItem("confluxius.setup-code", CODE);
    const body = { error: { code: "setup_code_invalid", params: {}, message: "no" } };
    const { wrapper } = await open({ [STATUS]: reply(401, body) });
    expect(wrapper.find("#restore-code").exists()).toBe(true);
    expect(sessionStorage.getItem("confluxius.setup-code")).toBeNull();
  });
});

describe("summary and restart", () => {
  const checked = (extra: Record<string, unknown> = {}) =>
    uploaded({ [STATUS]: reply(200, status("checked", { info: INFO })), ...extra });

  it("tells what comes back and what that means", async () => {
    const { wrapper } = await open(checked());
    await fill(wrapper);
    await wait();
    const text = wrapper.get("[data-test=summary]").text();
    expect(text).toContain("2026");
    expect(text).toContain("0.1.0");
    expect(text).toContain("stefanie");
    expect(text).toContain("Abschlüsse");
    expect(text).toContain("Hauptschalter");
    expect(text).toContain("Ausgangsfreigaben");
    expect(text).toContain("anderen Adresse");
  });

  it("cancels: the staged data goes and the choice returns", async () => {
    const { wrapper, api } = await open(checked({ [DISCARD]: reply(204) }));
    await fill(wrapper);
    await wait();
    await wrapper.get("[data-test=cancel]").trigger("click");
    await flushPromises();
    expect(api.count(DISCARD)).toBe(1);
    expect(wrapper.find("[data-test=choose-new]").exists()).toBe(true);
    expect(sessionStorage.getItem("confluxius.setup-code")).toBeNull();
  });

  it("waits for the restart and leads to the login", async () => {
    const confirmed = { ...START, restore: { confirmed: true, failed: null } };
    const done = { ...START, setup_pending: false };
    const { wrapper, router } = await open(
      checked({
        [UI]: [reply(200, START), reply(200, confirmed), reply(200, done)],
        [CONFIRM]: reply(202, { restarting: true }),
      }),
    );
    await fill(wrapper);
    await wait();
    await wrapper.get("[data-test=apply]").trigger("click");
    await flushPromises();
    expect(wrapper.find("[data-test=waiting]").exists()).toBe(true);
    await wait();
    expect(wrapper.find("[data-test=waiting]").exists()).toBe(true);
    await wait();
    expect(sessionStorage.getItem("confluxius.setup-code")).toBeNull();
    await wrapper.get("[data-test=to-login]").trigger("click");
    await vi.dynamicImportSettled(); // the login page is loaded on demand
    await flushPromises();
    expect(router.currentRoute.value.path).toBe("/anmelden");
  });

  it("asks to stop and start by hand where it cannot restart itself", async () => {
    const { wrapper } = await open(checked({ [CONFIRM]: reply(202, { restarting: false }) }));
    await fill(wrapper);
    await wait();
    await wrapper.get("[data-test=apply]").trigger("click");
    await flushPromises();
    expect(wrapper.get("[data-test=manual]").text()).toContain("Beenden Sie confluxius");
  });

  it("comes back to the choice with the reason when applying failed", async () => {
    const failed = { ...START, restore: { confirmed: false, failed: "restore_failed" } };
    const { wrapper } = await open(
      checked({
        [UI]: [reply(200, START), reply(200, failed)],
        [CONFIRM]: reply(202, { restarting: true }),
      }),
    );
    await fill(wrapper);
    await wait();
    await wrapper.get("[data-test=apply]").trigger("click");
    await flushPromises();
    await wait();
    expect(wrapper.find("[data-test=restore-failed]").exists()).toBe(true);
    expect(wrapper.find("[data-test=choose-restore]").exists()).toBe(true);
  });
});

describe("a connection that breaks", () => {
  const checkedStatus = () => reply(200, status("checked", { info: INFO }));
  const confirmed = (extra: Record<string, unknown> = {}) => reply(200, status("confirmed", { info: INFO, ...extra }));

  it("asks how the check went when its answer is lost, without a second upload", async () => {
    const { wrapper, api } = await open({ [SEND]: reply(201, status("uploaded")), [CHECK]: LOST, [STATUS]: checkedStatus() });
    await fill(wrapper);
    await wait();
    expect(wrapper.find("[data-test=summary]").exists()).toBe(true);
    expect(api.count(SEND)).toBe(1);
  });

  it("returns to the form and says so when the upload did not arrive", async () => {
    const { wrapper } = await open({ [SEND]: LOST, [STATUS]: reply(200, status("idle")) });
    await fill(wrapper);
    await wait();
    expect(wrapper.find("#restore-file").exists()).toBe(true);
    expect(wrapper.get("[role=alert]").text()).not.toBe("");
  });

  it("finds out that the confirmation arrived, also while the platform restarts", async () => {
    const done = { ...START, setup_pending: false };
    const gone = { error: { code: "already_set_up", params: {}, message: "set up" } };
    const { wrapper } = await open({
      [SEND]: reply(201, status("uploaded")),
      [CHECK]: reply(202, status("checking")),
      [STATUS]: [checkedStatus(), LOST, reply(409, gone)],
      [CONFIRM]: LOST,
      [UI]: [reply(200, START), reply(200, done)],
    });
    await fill(wrapper);
    await wait();
    await wrapper.get("[data-test=apply]").trigger("click");
    await flushPromises();
    expect(wrapper.find("[data-test=waiting]").exists()).toBe(true);
    await wait();
    await wait();
    await wait();
    expect(wrapper.find("[data-test=to-login]").exists()).toBe(true);
  });

  it("returns to the summary when the confirmation never arrived", async () => {
    const { wrapper } = await open({
      [SEND]: reply(201, status("uploaded")),
      [CHECK]: reply(202, status("checking")),
      [STATUS]: checkedStatus(),
      [CONFIRM]: LOST,
    });
    await fill(wrapper);
    await wait();
    await wrapper.get("[data-test=apply]").trigger("click");
    await flushPromises();
    await wait();
    expect(wrapper.find("[data-test=summary]").exists()).toBe(true);
    expect(wrapper.find("[role=alert]").exists()).toBe(true);
  });

  it("says what to do by hand also after a reload where it cannot restart itself", async () => {
    const start = { ...START, restart_available: false, restore: { confirmed: true, failed: null } };
    const { wrapper } = await open({}, start);
    expect(wrapper.get("[data-test=manual]").text()).toContain("Beenden Sie confluxius");
  });

  it("says what to do by hand when only the status tells of the confirmation", async () => {
    sessionStorage.setItem("confluxius.setup-code", CODE);
    const { wrapper } = await open({ [STATUS]: confirmed({ restart_available: false }) });
    expect(wrapper.find("[data-test=manual]").exists()).toBe(true);
  });
});

describe("a confirmed restore that does not go through", () => {
  const confirmed = (failed: string | null = null) => ({
    ...START,
    restart_available: false,
    restore: { confirmed: true, failed, applied: false },
  });

  it("can be withdrawn where somebody has to restart by hand", async () => {
    sessionStorage.setItem("confluxius.setup-code", CODE);
    const { wrapper, api } = await open(
      { [UI]: [reply(200, confirmed()), reply(200, START)], [DISCARD]: reply(204) },
      confirmed(),
    );
    await wrapper.get("[data-test=withdraw]").trigger("click");
    await flushPromises();
    expect(api.count(DISCARD)).toBe(1);
    expect(defined(api.calls.find((c) => c.key === DISCARD)).headers.get("X-Setup-Code")).toBe(CODE);
    expect(wrapper.find("[data-test=choose-new]").exists()).toBe(true);
  });

  it("asks for the code first where this tab does not know it", async () => {
    const { wrapper, api } = await open(
      { [DISCARD]: [reply(403, { error: { code: "setup_code_invalid" } }), reply(204)] },
      confirmed(),
    );
    await wrapper.get("#restore-withdraw-code").setValue("FALSCH");
    await wrapper.get("[data-test=withdraw]").trigger("click");
    await flushPromises();
    expect(wrapper.find("[data-test=manual]").exists()).toBe(true);
    expect(wrapper.find("[role=alert]").exists()).toBe(true);
    await wrapper.get("#restore-withdraw-code").setValue(CODE);
    await wrapper.get("[data-test=withdraw]").trigger("click");
    await flushPromises();
    expect(api.count(DISCARD)).toBe(2);
  });

  it("says why the start could not apply it, also while it goes on asking", async () => {
    const { wrapper, api } = await open({ [UI]: reply(200, confirmed("platform_running")) }, confirmed("platform_running"));
    expect(wrapper.get("[data-test=manual]").text()).toContain("andere Instanz");
    const before = api.count(UI);
    await wait();
    expect(api.count(UI)).toBeGreaterThan(before);
  });

  it("learns of the failure while it waits for the restart", async () => {
    const waiting = { ...START, restart_available: true, restore: { confirmed: true, failed: null, applied: false } };
    const failed = { ...waiting, restore: { confirmed: true, failed: "restore_failed", applied: false } };
    const { wrapper } = await open({ [UI]: [reply(200, waiting), reply(200, failed)] }, waiting);
    expect(wrapper.find("[data-test=waiting]").exists()).toBe(true);
    await wait();
    expect(wrapper.get("[data-test=manual]").text()).toContain("nicht verarbeitet");
  });

  it("says that it worked when the backup brought no users", async () => {
    const waiting = { ...START, restart_available: true, restore: { confirmed: true, failed: null, applied: false } };
    const done = { ...START, restore: { confirmed: false, failed: null, applied: true } };
    const { wrapper } = await open({ [UI]: [reply(200, waiting), reply(200, done)] }, waiting);
    await wait();
    expect(wrapper.find("[data-test=choose-new]").exists()).toBe(true);
    expect(wrapper.get("[data-test=restore-applied]").text()).toContain("keine Benutzer");
    expect(wrapper.find("[data-test=restore-failed]").exists()).toBe(false);
  });
});
