import { flushPromises, mount } from "@vue/test-utils";
import { createPinia, setActivePinia } from "pinia";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import TokenAdmin from "../components/TokenAdmin.vue";
import { useSession } from "../stores/session";
import { language } from "../text";
import { mockApi, reply } from "./helpers";

const LIST = "GET /api/v1/auth/tokens";
const CREATE = "POST /api/v1/auth/tokens";
const ITEMS = {
  items: [
    { id: 1, user: "admin", role: "operator", label: "session", created_at: "2026-11-30T10:00:00Z", expires_at: "2026-12-01T10:00:00Z", last_used_at: null },
    { id: 2, user: null, role: "viewer", label: "Auswertung", created_at: "2026-11-30T11:00:00Z", expires_at: null, last_used_at: null },
  ],
};

async function open(routes: Record<string, unknown>) {
  const api = mockApi({ [LIST]: reply(200, ITEMS), ...(routes as Record<string, Response>) });
  const pinia = createPinia();
  setActivePinia(pinia);
  const session = useSession();
  session.token = "tok";
  session.role = "operator";
  const wrapper = mount(TokenAdmin, { global: { plugins: [pinia] } });
  await flushPromises();
  return { wrapper, api };
}

async function create(wrapper: ReturnType<typeof mount>, label = "Skript") {
  await wrapper.get("#new-token-label").setValue(label);
  await wrapper.get("[data-test=token-form]").trigger("submit");
  await flushPromises();
}

beforeEach(() => {
  sessionStorage.clear();
  localStorage.clear();
  language.value = "de";
});
afterEach(() => vi.unstubAllGlobals());

describe("api tokens", () => {
  it("lists only the access tokens, not the sessions", async () => {
    const { wrapper } = await open({});
    expect(wrapper.find("[data-test=token-row-2]").exists()).toBe(true);
    expect(wrapper.find("[data-test=token-row-1]").exists()).toBe(false);
  });

  it("creates a token and shows it once with a copy button", async () => {
    const write = vi.fn().mockResolvedValue(undefined);
    vi.stubGlobal("navigator", { clipboard: { writeText: write } });
    const made = { id: 3, user: null, role: "viewer", label: "Skript", created_at: "x", expires_at: null, last_used_at: null, token: "SECRET-TOKEN" };
    const { wrapper, api } = await open({ [CREATE]: reply(201, made) });
    await create(wrapper);
    expect(api.calls.find((c) => c.key === CREATE)!.body).toEqual({ role: "viewer", label: "Skript" });
    expect(wrapper.get("[data-test=token-secret]").text()).toContain("SECRET-TOKEN");
    await wrapper.get("[data-test=token-copy]").trigger("click");
    expect(write).toHaveBeenCalledWith("SECRET-TOKEN");
  });

  it("the secret is gone after leaving and returning to the page", async () => {
    const made = { id: 3, user: null, role: "viewer", label: "Skript", created_at: "x", expires_at: null, last_used_at: null, token: "SECRET-TOKEN" };
    const { wrapper } = await open({ [CREATE]: reply(201, made) });
    await create(wrapper);
    wrapper.unmount();
    const again = await open({});
    expect(again.wrapper.html()).not.toContain("SECRET-TOKEN");
  });

  it("asks before revoking and then lists again", async () => {
    const { wrapper, api } = await open({ "DELETE /api/v1/auth/tokens/2": reply(204) });
    await wrapper.get("[data-test=revoke-2]").trigger("click");
    expect(api.calls.some((c) => c.key === "DELETE /api/v1/auth/tokens/2")).toBe(false);
    await wrapper.get("[data-test=confirm-ok]").trigger("click");
    await flushPromises();
    expect(api.calls.some((c) => c.key === "DELETE /api/v1/auth/tokens/2")).toBe(true);
    expect(api.calls.filter((c) => c.key === LIST).length).toBe(2);
  });

  it("needs a label", async () => {
    const { wrapper, api } = await open({ [CREATE]: reply(201, {}) });
    await create(wrapper, "   ");
    expect(api.calls.some((c) => c.key === CREATE)).toBe(false);
    expect(wrapper.get("[data-test=issue-token-label]").text()).toContain("Beschriftung");
  });
});

describe("api tokens, review findings", () => {
  it("lists a token that is called session when it belongs to no user", async () => {
    const items = {
      items: [
        { id: 7, user: null, role: "operator", label: "session", created_at: "x", expires_at: null, last_used_at: null },
        { id: 8, user: "admin", role: "operator", label: "Anmeldung", created_at: "x", expires_at: "y", last_used_at: null },
      ],
    };
    const { wrapper } = await open({ [LIST]: reply(200, items) });
    expect(wrapper.find("[data-test=token-row-7]").exists()).toBe(true);
    expect(wrapper.find("[data-test=token-row-8]").exists()).toBe(false);
  });

  it("says when the token could not be copied", async () => {
    vi.stubGlobal("navigator", { clipboard: { writeText: vi.fn().mockRejectedValue(new Error("no")) } });
    document.execCommand = vi.fn().mockReturnValue(false);
    const made = { id: 3, user: null, role: "viewer", label: "Skript", created_at: "x", expires_at: null, last_used_at: null, token: "SECRET-TOKEN" };
    const { wrapper } = await open({ [CREATE]: reply(201, made) });
    await create(wrapper);
    await wrapper.get("[data-test=token-copy]").trigger("click");
    await flushPromises();
    expect(wrapper.get("[data-test=token-copy-result]").text()).toContain("nicht geklappt");
  });

  it("says when the token was copied", async () => {
    vi.stubGlobal("navigator", { clipboard: { writeText: vi.fn().mockResolvedValue(undefined) } });
    const made = { id: 3, user: null, role: "viewer", label: "Skript", created_at: "x", expires_at: null, last_used_at: null, token: "SECRET-TOKEN" };
    const { wrapper } = await open({ [CREATE]: reply(201, made) });
    await create(wrapper);
    await wrapper.get("[data-test=token-copy]").trigger("click");
    await flushPromises();
    expect(wrapper.get("[data-test=token-copy-result]").text()).toContain("Kopiert.");
    expect(wrapper.get("[data-test=token-copy-result]").text()).not.toContain("nicht");
  });
});

describe("api tokens, double click", () => {
  it("creates only one token when the form is sent twice", async () => {
    const made = { id: 3, user: null, role: "viewer", label: "Skript", created_at: "x", expires_at: null, last_used_at: null, token: "SECRET-TOKEN" };
    const { wrapper, api } = await open({ [CREATE]: reply(201, made) });
    await wrapper.get("#new-token-label").setValue("Skript");
    const form = wrapper.get("[data-test=token-form]");
    await form.trigger("submit");
    await form.trigger("submit");
    await flushPromises();
    expect(api.calls.filter((c) => c.key === CREATE).length).toBe(1);
  });
});
