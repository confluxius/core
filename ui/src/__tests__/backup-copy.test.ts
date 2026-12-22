import { flushPromises, mount } from "@vue/test-utils";
import { createPinia, setActivePinia } from "pinia";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { useSession } from "../stores/session";
import { language } from "../text";
import BackupView from "../views/BackupView.vue";
import { mockApi, reply, START, type Routes } from "./helpers";

const LIST = "GET /api/v1/backups";
const SAVE = "PUT /api/v1/backups/settings";
const SCAN = "POST /api/v1/backups/remote/scan";
const TEST = "POST /api/v1/backups/remote/test";
const COPY = "POST /api/v1/backups/remote/copy";
const KEY = "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIOMqqnkVzrm0SdG6UOoqKLsabgH5C9okWi0dh2l9GKJl";

function remote(overrides: Record<string, unknown> = {}, settings: Record<string, unknown> = {}) {
  return {
    available: true,
    settings: { enabled: false, host: "", port: 22, user: "", folder: "", host_key: "", auth: "key", ...settings },
    fingerprint: null,
    public_key: "ssh-ed25519 AAAAPUBLIC confluxius@raspi4",
    device_folder: "confluxius-raspi4",
    password_set: false,
    active: false,
    running: false,
    last_copy: null,
    last_error: null,
    ...overrides,
  };
}

function doc(copy: object) {
  return {
    state: "ok",
    running: false,
    enabled: true,
    last_success: "2026-11-22T03:30:00Z",
    last_error: null,
    next_run: null,
    same_device: false,
    owner: null,
    folder: "/var/backups/confluxius",
    items: [],
    settings: { enabled: true, time: "03:30", keep: 7, target: "" },
    remote: copy,
    settings_editable: true,
    revision: 4,
    restart_required: false,
  };
}

async function open(routes: Routes = {}, first: object = doc(remote()), role: "operator" | "viewer" = "operator") {
  const api = mockApi({ [LIST]: reply(200, first), ...routes });
  const pinia = createPinia();
  setActivePinia(pinia);
  const session = useSession();
  session.token = "tok";
  session.role = role;
  session.start = { ...START, language: "de", restart_available: false };
  const wrapper = mount(BackupView, { global: { plugins: [pinia] } });
  await flushPromises();
  return { wrapper, api };
}

beforeEach(() => {
  sessionStorage.clear();
  localStorage.clear();
  language.value = "de";
});
afterEach(() => {
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

describe("backup page, copy to another server", () => {
  it("says when OpenSSH is missing and shows no form", async () => {
    const { wrapper } = await open({}, doc(remote({ available: false })));
    expect(wrapper.get("[data-test=copy-unavailable]").text()).toContain("openssh-client");
    expect(wrapper.find("#copy-host").exists()).toBe(false);
  });

  it("shows the key of the device and where the files go", async () => {
    const { wrapper } = await open();
    await wrapper.get("[data-test=copy-auth-key]").setValue(true);
    expect(wrapper.get<HTMLTextAreaElement>("[data-test=copy-key]").element.value).toContain("ssh-ed25519");
    await wrapper.get("#copy-folder").setValue("/srv/sicherung/");
    expect(wrapper.get("[data-test=copy-target]").text()).toContain("/srv/sicherung/confluxius-raspi4");
  });

  it("checks the server, lets the fingerprint be confirmed, tests and saves", async () => {
    const { wrapper, api } = await open({
      [SCAN]: reply(200, { host_key: KEY, fingerprint: "SHA256:abc" }),
      [TEST]: reply(200, { ok: true }),
      [SAVE]: reply(200, { ok: true, revision: 5, restart_required: false }),
    });
    expect(wrapper.find("[data-test=copy-unconfirmed]").exists()).toBe(true);
    await wrapper.get("#copy-host").setValue("nas.fritz.box");
    await wrapper.get("#copy-user").setValue("sicherung");
    expect(wrapper.get("[data-test=copy-test]").attributes("disabled")).toBeDefined();
    await wrapper.get("#copy-password").setValue(" geheim ");
    await wrapper.get("[data-test=copy-test]").trigger("click");
    await flushPromises();
    expect(wrapper.get("[data-test=copy-scanned]").text()).toContain("SHA256:abc");
    // before the server is trusted, neither user nor password goes out
    expect(api.calls.some((c) => c.key === TEST)).toBe(false);
    await wrapper.get("[data-test=copy-confirm]").trigger("click");
    await flushPromises();
    expect(wrapper.find("[data-test=copy-confirmed-new]").exists()).toBe(true);
    expect(wrapper.find("[data-test=copy-tested]").exists()).toBe(true);
    await wrapper.get("[data-test=copy-enabled]").setValue(true);
    await wrapper.get("[data-test=copy-save]").trigger("click");
    await flushPromises();
    const scan = api.calls.find((c) => c.key === SCAN);
    expect(scan?.body).toEqual({ host: "nas.fritz.box", port: 22 });
    const test = api.calls.find((c) => c.key === TEST);
    expect(test?.body).toEqual({ host: "nas.fritz.box", port: 22, user: "sicherung", folder: "", host_key: KEY, auth: "password", password: " geheim " });
    const save = api.calls.find((c) => c.key === SAVE);
    expect(save?.body).toEqual({
      base_revision: 4,
      values: {
        remote: {
          enabled: true,
          host: "nas.fritz.box",
          port: 22,
          user: "sicherung",
          folder: "",
          host_key: KEY,
          auth: "password",
          password: " geheim ",
        },
      },
    });
    expect(wrapper.get<HTMLInputElement>("#copy-password").element.value).toBe("");
  });

  it("starts a new setup with the password and keeps a saved login with the key", async () => {
    const fresh = (await open()).wrapper;
    expect(fresh.get<HTMLInputElement>("[data-test=copy-auth-password]").element.checked).toBe(true);
    expect(fresh.find("[data-test=copy-key]").exists()).toBe(false);
    const field = fresh.get("#copy-password");
    expect(field.attributes("type")).toBe("password");
    expect(field.attributes("autocomplete")).toBe("new-password");
    // nothing typed: nothing to save
    expect(fresh.get("[data-test=copy-save]").attributes("disabled")).toBeDefined();

    const old = (await open({}, doc(remote({ fingerprint: "SHA256:x" }, { host: "nas", user: "sicherung", host_key: KEY })))).wrapper;
    expect(old.get<HTMLInputElement>("[data-test=copy-auth-key]").element.checked).toBe(true);
    expect(old.find("[data-test=copy-key]").exists()).toBe(true);
    expect(old.find("#copy-password").exists()).toBe(false);
  });

  const LOGIN = { enabled: true, host: "nas", user: "sicherung", host_key: KEY, auth: "password" };
  const WITH_PASSWORD = remote({ fingerprint: "SHA256:x", active: true, password_set: true }, LOGIN);

  it("keeps the saved password while its field is empty", async () => {
    const { wrapper, api } = await open(
      { [TEST]: reply(200, { ok: true }), [SAVE]: reply(200, { ok: true, revision: 5, restart_required: false }) },
      doc(WITH_PASSWORD),
    );
    expect(wrapper.get("[data-test=copy-password-help]").text()).toContain("zu behalten. Legen Sie");
    await wrapper.get("[data-test=copy-test]").trigger("click");
    await flushPromises();
    await wrapper.get("#copy-folder").setValue("anders");
    await wrapper.get("[data-test=copy-save]").trigger("click");
    await flushPromises();
    expect(api.calls.find((c) => c.key === TEST)?.body).not.toHaveProperty("password");
    const save = api.calls.find((c) => c.key === SAVE)?.body;
    expect(save).toMatchObject({ values: { remote: { folder: "anders", auth: "password" } } });
    expect(save).not.toHaveProperty("values.remote.password");
  });

  it.each([
    ["#copy-host", "anderer-nas"],
    ["#copy-port", "2222"],
    ["#copy-user", "andere"],
  ])("asks for the password again after a change of %s", async (field, value) => {
    const { wrapper } = await open({}, doc(WITH_PASSWORD));
    expect(wrapper.find("[data-test=copy-password-again]").exists()).toBe(false);
    await wrapper.get(field).setValue(value);
    expect(wrapper.get("[data-test=copy-password-again]").text()).toContain("neu ein");
    expect(wrapper.get("[data-test=copy-test]").attributes("disabled")).toBeDefined();
    expect(wrapper.get("[data-test=copy-save]").attributes("disabled")).toBeDefined();
    await wrapper.get("#copy-password").setValue("neu");
    expect(wrapper.get("[data-test=copy-save]").attributes("disabled")).toBeUndefined();
  });

  it("tests a confirmed server without asking again", async () => {
    const { wrapper, api } = await open({ [TEST]: reply(200, { ok: true }) }, doc(WITH_PASSWORD));
    await wrapper.get("[data-test=copy-test]").trigger("click");
    await flushPromises();
    expect(api.calls.some((c) => c.key === SCAN)).toBe(false);
    expect(wrapper.find("[data-test=copy-tested]").exists()).toBe(true);
  });

  it("warns when the confirmed server shows another key, and goes on only after a yes", async () => {
    let known = false;
    const { wrapper, api } = await open(
      {
        [SCAN]: reply(200, { host_key: "ssh-ed25519 NEU", fingerprint: "SHA256:neu" }),
        [TEST]: () =>
          known ? reply(200, { ok: true }) : reply(422, { error: { code: "copy_host_key_changed", message: "x", params: {} } }),
      },
      doc(WITH_PASSWORD),
    );
    await wrapper.get("[data-test=copy-test]").trigger("click");
    await flushPromises();
    const box = wrapper.get("[data-test=copy-scanned]").text();
    expect(box).toContain("SHA256:neu");
    expect(box).toContain("Achtung");
    expect(api.calls.filter((c) => c.key === TEST)).toHaveLength(1);
    known = true;
    await wrapper.get("[data-test=copy-confirm]").trigger("click");
    await flushPromises();
    expect(api.calls.filter((c) => c.key === TEST)[1]?.body).toMatchObject({ host_key: "ssh-ed25519 NEU" });
    expect(wrapper.get("[data-test=copy-save]").attributes("disabled")).toBeUndefined();
  });

  it("drops a fingerprint that arrives after the server was changed", async () => {
    let answer: (value: Response) => void = () => {};
    const { wrapper } = await open({ [SCAN]: () => new Promise<Response>((done) => (answer = done)) });
    await wrapper.get("#copy-host").setValue("nas");
    await wrapper.get("#copy-user").setValue("sicherung");
    await wrapper.get("#copy-password").setValue("x");
    await wrapper.get("[data-test=copy-test]").trigger("click");
    await wrapper.get("#copy-host").setValue("anderer-nas");
    answer(new Response(JSON.stringify({ host_key: KEY, fingerprint: "SHA256:abc" }), { status: 200 }));
    await flushPromises();
    expect(wrapper.find("[data-test=copy-scanned]").exists()).toBe(false);
  });

  it("says when the saved password is gone", async () => {
    const { wrapper } = await open({}, doc(remote({ fingerprint: "SHA256:x" }, LOGIN)));
    expect(wrapper.get("[data-test=copy-password-lost]").text()).toContain("fehlt");
    await wrapper.get("#copy-password").setValue("neu");
    expect(wrapper.find("[data-test=copy-password-lost]").exists()).toBe(false);
  });

  it("lets a copy be switched off without the password", async () => {
    const { wrapper } = await open({}, doc(WITH_PASSWORD));
    await wrapper.get("#copy-host").setValue("anderer-nas");
    await wrapper.get("[data-test=copy-enabled]").setValue(false);
    expect(wrapper.get("[data-test=copy-save]").attributes("disabled")).toBeUndefined();
  });

  it("sends no password with the login by key", async () => {
    const { wrapper, api } = await open(
      { [SAVE]: reply(200, { ok: true, revision: 5, restart_required: false }) },
      doc(WITH_PASSWORD),
    );
    await wrapper.get("#copy-password").setValue("getippt");
    await wrapper.get("[data-test=copy-auth-key]").setValue(true);
    await wrapper.get("[data-test=copy-save]").trigger("click");
    await flushPromises();
    const save = api.calls.find((c) => c.key === SAVE)?.body;
    expect(save).toMatchObject({ values: { remote: { auth: "key" } } });
    expect(save).not.toHaveProperty("values.remote.password");
  });

  it("forgets the confirmed key when the server changes", async () => {
    const saved = { enabled: true, host: "nas", user: "sicherung", host_key: KEY };
    const { wrapper } = await open({}, doc(remote({ fingerprint: "SHA256:alt", active: true }, saved)));
    expect(wrapper.get("[data-test=copy-fingerprint]").text()).toContain("SHA256:alt");
    await wrapper.get("#copy-host").setValue("anderer-nas");
    expect(wrapper.find("[data-test=copy-fingerprint]").exists()).toBe(false);
    expect(wrapper.find("[data-test=copy-unconfirmed]").exists()).toBe(true);
    await wrapper.get("#copy-host").setValue("nas");
    expect(wrapper.get("[data-test=copy-fingerprint]").text()).toContain("SHA256:alt");
  });

  it("names a failure of the server in words", async () => {
    const { wrapper } = await open({}, doc(remote({ active: true, last_error: "copy_auth_failed" })));
    expect(wrapper.get("[data-test=copy-error]").text()).toContain("hat die Anmeldung abgelehnt");
  });

  it("copies now only while the copy is on and nothing is typed", async () => {
    const saved = { enabled: true, host: "nas", user: "sicherung", host_key: KEY };
    const { wrapper, api } = await open(
      { [COPY]: reply(202, { ok: true }) },
      doc(remote({ fingerprint: "SHA256:x", active: true, last_copy: "2026-11-22T03:31:00Z" }, saved)),
    );
    expect(wrapper.get("[data-test=copy-last]").text()).toContain("Zuletzt kopiert");
    await wrapper.get("#copy-folder").setValue("anders");
    expect(wrapper.get("[data-test=copy-now]").attributes("disabled")).toBeDefined();
    await wrapper.get("#copy-folder").setValue("");
    await wrapper.get("[data-test=copy-now]").trigger("click");
    await flushPromises();
    expect(api.calls.filter((c) => c.key === COPY)).toHaveLength(1);
  });

  it("shows a refused check", async () => {
    const { wrapper } = await open({
      [SCAN]: reply(422, { error: { code: "copy_unreachable", message: "x", params: {} } }),
    });
    await wrapper.get("#copy-host").setValue("nas");
    await wrapper.get("#copy-user").setValue("sicherung");
    await wrapper.get("#copy-password").setValue("x");
    await wrapper.get("[data-test=copy-test]").trigger("click");
    await flushPromises();
    expect(wrapper.get("[data-test=copy-failure]").text()).toContain("nicht erreichbar");
  });

  it("shows a viewer only the state", async () => {
    const { wrapper } = await open({}, doc(remote({ public_key: null, active: true, last_copy: "2026-11-22T03:31:00Z" })), "viewer");
    expect(wrapper.find("[data-test=copy-last]").exists()).toBe(true);
    expect(wrapper.find("#copy-host").exists()).toBe(false);
    expect(wrapper.find("[data-test=copy-key]").exists()).toBe(false);
  });
});
