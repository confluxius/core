import { createPinia, setActivePinia } from "pinia";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { createMemoryHistory } from "vue-router";
import { createAppRouter } from "../router";
import { isStaleChunk, reloader, reloadForUpdate } from "../staleBundle";
import { useSession } from "../stores/session";
import { mockApi, reply } from "./helpers";

// After an update, a page opened before asked for files of the old interface and stayed broken
// ("error loading dynamically imported module", the file came back as JSON).
describe("a page from before an update", () => {
  const go = vi.fn();
  const original = reloader.go;

  beforeEach(() => {
    setActivePinia(createPinia());
    sessionStorage.clear();
    go.mockClear();
    reloader.go = go;
  });
  afterEach(() => {
    reloader.go = original;
  });

  it("knows the messages of the browsers", () => {
    expect(isStaleChunk(new TypeError("error loading dynamically imported module: https://x/assets/A.js"))).toBe(true);
    expect(isStaleChunk(new TypeError("Failed to fetch dynamically imported module: https://x/assets/A.js"))).toBe(true);
    expect(isStaleChunk(new TypeError("Importing a module script failed."))).toBe(true);
    expect(isStaleChunk(new Error("network down"))).toBe(false);
  });

  it("loads the page anew, but not again right after", () => {
    expect(reloadForUpdate("/geraete", sessionStorage, 100_000)).toBe(true);
    expect(go).toHaveBeenCalledWith("/geraete");
    expect(reloadForUpdate("/geraete", sessionStorage, 105_000)).toBe(false);
    expect(reloadForUpdate("/geraete", sessionStorage, 111_000)).toBe(true);
    expect(go).toHaveBeenCalledTimes(2);
  });

  it("is loaded anew when the router cannot load a page", async () => {
    mockApi({ "GET /api/v1/ui/start": reply(200, { setup_pending: false }) });
    const session = useSession();
    session.token = "tok";
    session.role = "operator";
    const router = createAppRouter(createMemoryHistory());
    router.addRoute({
      path: "/alt",
      component: () => Promise.reject(new TypeError("error loading dynamically imported module: /assets/Old.js")),
    });

    await router.push("/alt").catch(() => undefined);

    expect(go).toHaveBeenCalledWith("/alt");
  });
});
