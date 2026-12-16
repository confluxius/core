import { flushPromises, mount } from "@vue/test-utils";
import { createPinia, setActivePinia } from "pinia";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import UserAdmin from "../components/UserAdmin.vue";
import { useSession } from "../stores/session";
import { language } from "../text";
import { mockApi, reply, defined, instance, type Routes } from "./helpers";

const LIST = "GET /api/v1/auth/users";
const CREATE = "POST /api/v1/auth/users";
const USERS = {
  items: [
    { name: "admin", role: "operator", disabled: false, created_at: "2026-11-01T10:00:00Z" },
    { name: "anna", role: "viewer", disabled: false, created_at: "2026-11-02T10:00:00Z" },
  ],
};

async function open(routes: Routes) {
  const api = mockApi({ [LIST]: reply(200, USERS), ...routes });
  const pinia = createPinia();
  setActivePinia(pinia);
  const session = useSession();
  session.token = "tok";
  session.role = "operator";
  session.name = "admin";
  const wrapper = mount(UserAdmin, { global: { plugins: [pinia] } });
  await flushPromises();
  return { wrapper, api };
}

const sent = (api: { calls: { key: string }[] }, key: string) => api.calls.some((c) => c.key === key);

beforeEach(() => {
  sessionStorage.clear();
  localStorage.clear();
  language.value = "de";
});
afterEach(() => vi.unstubAllGlobals());

describe("user administration", () => {
  it("lists the users with role and state", async () => {
    const { wrapper } = await open({});
    expect(wrapper.get("[data-test=user-row-anna]").text()).toContain("anna");
    expect(instance(wrapper.get("[data-test=role-anna]").element, HTMLSelectElement).value).toBe("viewer");
    expect(wrapper.get("[data-test=user-row-admin]").text()).toContain("Aktiv");
  });

  it("creates a user and lists again", async () => {
    const { wrapper, api } = await open({ [CREATE]: reply(201, { name: "ben", role: "viewer" }) });
    await wrapper.get("#new-user-name").setValue("ben");
    await wrapper.get("#new-user-password").setValue("long enough secret");
    await wrapper.get("#new-user-role").setValue("operator");
    await wrapper.get("[data-test=create-form]").trigger("submit");
    await flushPromises();
    expect(defined(api.calls.find((c) => c.key === CREATE)).body).toEqual({
      name: "ben",
      password: "long enough secret",
      role: "operator",
    });
    expect(api.calls.filter((c) => c.key === LIST)).toHaveLength(2);
  });

  it("shows user_exists at the name field", async () => {
    const body = { error: { code: "user_exists", params: {}, message: "x" } };
    const { wrapper } = await open({ [CREATE]: reply(409, body) });
    await wrapper.get("#new-user-name").setValue("anna");
    await wrapper.get("#new-user-password").setValue("long enough secret");
    await wrapper.get("[data-test=create-form]").trigger("submit");
    await flushPromises();
    expect(wrapper.get("[data-test=issue-new-name]").text()).toContain("gibt es schon");
  });

  const PATCH = "PATCH /api/v1/auth/users/anna";
  const roleBox = (wrapper: Awaited<ReturnType<typeof open>>["wrapper"]) =>
    instance(wrapper.get("[data-test=role-anna]").element, HTMLSelectElement);

  it("changes the role of another user only after a confirmation", async () => {
    const { wrapper, api } = await open({ [PATCH]: reply(204) });
    await wrapper.get("[data-test=role-anna]").setValue("operator");
    await flushPromises();
    expect(sent(api, PATCH)).toBe(false);
    expect(roleBox(wrapper).value).toBe("operator");
    const question = wrapper.get("[data-test=confirm-dialog]").text();
    expect(question).toContain("Rolle von anna auf „Bediener“ ändern?");
    expect(question).toContain("anna wird dabei abgemeldet.");
    expect(wrapper.get("[data-test=confirm-ok]").text()).toBe("Ändern");
    await wrapper.get("[data-test=confirm-ok]").trigger("click");
    await flushPromises();
    expect(defined(api.calls.find((c) => c.key === PATCH)).body).toEqual({ role: "operator" });
  });

  it("puts the old role back when the question is cancelled", async () => {
    const { wrapper, api } = await open({ [PATCH]: reply(204) });
    await wrapper.get("[data-test=role-anna]").setValue("operator");
    await wrapper.get("[data-test=confirm-cancel]").trigger("click");
    await flushPromises();
    expect(sent(api, PATCH)).toBe(false);
    expect(roleBox(wrapper).value).toBe("viewer");
    expect(wrapper.find("[data-test=confirm-dialog]").exists()).toBe(false);
  });

  it("asks nothing when the old role is chosen again", async () => {
    const { wrapper, api } = await open({ [PATCH]: reply(204) });
    await wrapper.get("[data-test=role-anna]").setValue("operator");
    await wrapper.get("[data-test=role-anna]").setValue("viewer");
    expect(wrapper.find("[data-test=confirm-dialog]").exists()).toBe(false);
    expect(sent(api, PATCH)).toBe(false);
  });

  it("puts the old role back when another question takes its place", async () => {
    const { wrapper } = await open({});
    await wrapper.get("[data-test=role-anna]").setValue("operator");
    await wrapper.get("[data-test=delete-anna]").trigger("click");
    expect(roleBox(wrapper).value).toBe("viewer");
  });

  it("disables only after a confirmation", async () => {
    const { wrapper, api } = await open({ "PATCH /api/v1/auth/users/anna": reply(204) });
    await wrapper.get("[data-test=disable-anna]").trigger("click");
    expect(sent(api, "PATCH /api/v1/auth/users/anna")).toBe(false);
    await wrapper.get("[data-test=confirm-cancel]").trigger("click");
    expect(sent(api, "PATCH /api/v1/auth/users/anna")).toBe(false);
    await wrapper.get("[data-test=disable-anna]").trigger("click");
    await wrapper.get("[data-test=confirm-ok]").trigger("click");
    await flushPromises();
    expect(defined(api.calls.find((c) => c.key === "PATCH /api/v1/auth/users/anna")).body).toEqual({ disabled: true });
  });

  it("deletes only after a confirmation", async () => {
    const { wrapper, api } = await open({ "DELETE /api/v1/auth/users/anna": reply(204) });
    await wrapper.get("[data-test=delete-anna]").trigger("click");
    expect(sent(api, "DELETE /api/v1/auth/users/anna")).toBe(false);
    await wrapper.get("[data-test=confirm-ok]").trigger("click");
    await flushPromises();
    expect(sent(api, "DELETE /api/v1/auth/users/anna")).toBe(true);
  });

  it("sets a password for another user and refuses a short one", async () => {
    const { wrapper, api } = await open({ "PATCH /api/v1/auth/users/anna": reply(204) });
    await wrapper.get("[data-test=password-open-anna]").trigger("click");
    await wrapper.get("[data-test=password-input-anna]").setValue("short");
    await wrapper.get("[data-test=password-save-anna]").trigger("click");
    await flushPromises();
    expect(sent(api, "PATCH /api/v1/auth/users/anna")).toBe(false);
    expect(wrapper.get("[data-test=issue-password-anna]").text()).toContain("12");
    await wrapper.get("[data-test=password-input-anna]").setValue("long enough secret");
    await wrapper.get("[data-test=password-save-anna]").trigger("click");
    await flushPromises();
    expect(defined(api.calls.find((c) => c.key === "PATCH /api/v1/auth/users/anna")).body).toEqual({
      password: "long enough secret",
    });
  });

  it("the own entry cannot be deleted, disabled or demoted", async () => {
    const { wrapper } = await open({});
    expect(wrapper.get("[data-test=delete-admin]").attributes("disabled")).toBeDefined();
    expect(wrapper.get("[data-test=disable-admin]").attributes("disabled")).toBeDefined();
    expect(wrapper.get("[data-test=role-admin]").attributes("disabled")).toBeDefined();
  });

  it("shows a readable message for the last operator", async () => {
    const body = { error: { code: "last_operator", params: {}, message: "x" } };
    const { wrapper } = await open({ "DELETE /api/v1/auth/users/anna": reply(409, body) });
    await wrapper.get("[data-test=delete-anna]").trigger("click");
    await wrapper.get("[data-test=confirm-ok]").trigger("click");
    await flushPromises();
    expect(wrapper.get("[data-test=users-error]").text()).toContain("Bediener");
  });
});

describe("user administration, review findings", () => {
  it("the own entry cannot get a password here either", async () => {
    const { wrapper } = await open({});
    expect(wrapper.get("[data-test=password-open-admin]").attributes("disabled")).toBeDefined();
    expect(wrapper.get("[data-test=password-open-anna]").attributes("disabled")).toBeUndefined();
  });
});
