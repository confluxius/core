import { createPinia, setActivePinia } from "pinia";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { createMemoryHistory } from "vue-router";
import { createAppRouter } from "../router";
import { useSession } from "../stores/session";
import { mockApi, reply, START } from "./helpers";

const ME = { name: "probe", role: "operator", token_id: null };

function setup(routes: Record<string, Response>) {
  const api = mockApi({ "GET /api/v1/ui/start": reply(200, START), ...routes });
  const pinia = createPinia();
  setActivePinia(pinia);
  const session = useSession();
  session.token = "tok";
  const router = createAppRouter(createMemoryHistory());
  return { api, session, router };
}

function meCalls(api: ReturnType<typeof mockApi>): number {
  return api.calls.filter((c) => c.key === "GET /api/v1/auth/me").length;
}

beforeEach(() => {
  sessionStorage.clear();
  localStorage.clear();
});
afterEach(() => vi.unstubAllGlobals());

describe("role after a reload", () => {
  it("reads the role after a reload", async () => {
    const { api, session, router } = setup({ "GET /api/v1/auth/me": reply(200, ME) });
    await router.push("/geraete");
    expect(meCalls(api)).toBe(1);
    expect(session.role).toBe("operator");
  });

  it("does not read the role again once known", async () => {
    const { api, router } = setup({ "GET /api/v1/auth/me": reply(200, ME) });
    await router.push("/geraete");
    await router.push("/stammdaten");
    expect(meCalls(api)).toBe(1);
  });

  it("keeps the role unknown when me fails", async () => {
    const { session, router } = setup({
      "GET /api/v1/auth/me": reply(503, { error: { code: "unavailable", message: "x" } }),
    });
    await router.push("/geraete");
    expect(session.role).toBeNull();
    expect(router.currentRoute.value.name).toBe("devices");
  });

  it("logs out when me answers 401", async () => {
    const { session, router } = setup({
      "GET /api/v1/auth/me": reply(401, { error: { code: "unauthorized", message: "x" } }),
    });
    await router.push("/geraete");
    expect(session.token).toBeNull();
    expect(session.expired).toBe(true);
    expect(router.currentRoute.value.name).toBe("login");
  });
});

describe("pages that only an operator can use", () => {
  it.each([
    ["/geraete/neu", "devices"],
    ["/geraete/berechnet/neu", "devices"],
    ["/geraete/berechnet/calc", "devices"],
    ["/exporte/neu", "exports"],
  ])("sends a viewer from %s to the list", async (path, list) => {
    const { router, session } = setup({});
    session.role = "viewer";
    await router.push(path);
    await router.isReady();
    expect(router.currentRoute.value.name).toBe(list);
  });

  it("lets an operator in", async () => {
    const { router, session } = setup({});
    session.role = "operator";
    await router.push("/exporte/neu");
    await router.isReady();
    expect(router.currentRoute.value.name).toBe("export-new");
  });
});
