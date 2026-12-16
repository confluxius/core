import { flushPromises, mount } from "@vue/test-utils";
import { createPinia, setActivePinia } from "pinia";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import AccountView from "../views/AccountView.vue";
import { useSession } from "../stores/session";
import { language } from "../text";
import { mockApi, reply, defined, instance, type Routes } from "./helpers";

const PASSWORD = "POST /api/v1/auth/password";
const OLD = "correct horse";
const NEW = "a different secret";

async function open(routes: Routes, role: "operator" | "viewer" = "operator") {
  const api = mockApi({
    "GET /api/v1/auth/users": reply(200, { items: [] }),
    "GET /api/v1/auth/tokens": reply(200, { items: [] }),
    ...routes,
  });
  const pinia = createPinia();
  setActivePinia(pinia);
  const session = useSession();
  session.token = "tok";
  session.role = role;
  session.name = "admin";
  const wrapper = mount(AccountView, { global: { plugins: [pinia] } });
  await flushPromises();
  return { wrapper, api };
}

async function fill(wrapper: ReturnType<typeof mount>, current = OLD, next = NEW, repeat = next) {
  await wrapper.get("#account-current").setValue(current);
  await wrapper.get("#account-new").setValue(next);
  await wrapper.get("#account-repeat").setValue(repeat);
}

async function submit(wrapper: ReturnType<typeof mount>) {
  await wrapper.get("[data-test=password-form]").trigger("submit");
  await flushPromises();
}

beforeEach(() => {
  sessionStorage.clear();
  localStorage.clear();
  language.value = "de";
});
afterEach(() => vi.unstubAllGlobals());

describe("account page, own password", () => {
  it("sends the current and the new password", async () => {
    const { wrapper, api } = await open({ [PASSWORD]: reply(204) });
    await fill(wrapper);
    await submit(wrapper);
    const sent = defined(api.calls.find((c) => c.key === PASSWORD));
    expect(sent.body).toEqual({ current: OLD, new: NEW });
  });

  it("refuses two different new passwords without sending", async () => {
    const { wrapper, api } = await open({ [PASSWORD]: reply(204) });
    await fill(wrapper, OLD, NEW, "something else entirely");
    await submit(wrapper);
    expect(api.calls.some((c) => c.key === PASSWORD)).toBe(false);
    expect(wrapper.get("[data-test=issue-repeat]").text()).toContain("nicht gleich");
  });

  it("refuses a short new password without sending", async () => {
    const { wrapper, api } = await open({ [PASSWORD]: reply(204) });
    await fill(wrapper, OLD, "short", "short");
    await submit(wrapper);
    expect(api.calls.some((c) => c.key === PASSWORD)).toBe(false);
    expect(wrapper.get("[data-test=issue-new]").text()).toContain("12");
  });

  it("shows the refusal of the server at the current password", async () => {
    const body = { error: { code: "password_wrong", params: {}, message: "x" } };
    const { wrapper } = await open({ [PASSWORD]: reply(403, body) });
    await fill(wrapper);
    await submit(wrapper);
    expect(wrapper.get("[data-test=issue-current]").text()).toContain("stimmt nicht");
    expect(wrapper.get("#account-current").attributes("aria-invalid")).toBe("true");
  });

  it("confirms, clears the fields and names the other devices", async () => {
    const { wrapper } = await open({ [PASSWORD]: reply(204) });
    await fill(wrapper);
    await submit(wrapper);
    expect(wrapper.get("[data-test=password-done]").text()).toContain("anderen Geräten");
    expect(instance(wrapper.get("#account-current").element, HTMLInputElement).value).toBe("");
    expect(instance(wrapper.get("#account-new").element, HTMLInputElement).value).toBe("");
  });

  it("a viewer sees only the password section", async () => {
    const { wrapper, api } = await open({}, "viewer");
    expect(wrapper.find("[data-test=users-section]").exists()).toBe(false);
    expect(wrapper.find("[data-test=tokens-section]").exists()).toBe(false);
    expect(api.calls).toHaveLength(0);
  });
});
