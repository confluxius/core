import { createPinia, setActivePinia } from "pinia";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { useSession } from "../stores/session";
import { language } from "../text";
import { nth } from "./helpers";

function reply(status: number, body?: unknown): Response {
  return new Response(body === undefined ? null : JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

const LOGIN = { token: "tok-1", role: "operator", expires_at: "2026-11-24T00:00:00Z" };
const START = { language: "de", setup_pending: false, setup_local: true, version: "1" };

beforeEach(() => {
  setActivePinia(createPinia());
  sessionStorage.clear();
  localStorage.clear();
});
afterEach(() => {
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

describe("session", () => {
  it("login stores token in sessionStorage", async () => {
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(reply(200, LOGIN)));
    const session = useSession();
    await session.login("admin", "pw", false);
    expect(session.token).toBe("tok-1");
    expect(session.role).toBe("operator");
    expect(sessionStorage.getItem("confluxius.token")).toBe("tok-1");
    expect(localStorage.getItem("confluxius.token")).toBeNull();
  });

  it("remember uses localStorage", async () => {
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(reply(200, LOGIN)));
    const session = useSession();
    await session.login("admin", "pw", true);
    expect(localStorage.getItem("confluxius.token")).toBe("tok-1");
    expect(sessionStorage.getItem("confluxius.token")).toBeNull();
  });

  it("a new store picks the stored token up", () => {
    sessionStorage.setItem("confluxius.token", "old");
    expect(useSession().token).toBe("old");
  });

  it("logout clears token and calls api", async () => {
    const fetchMock = vi
      .fn()
      .mockResolvedValueOnce(reply(200, LOGIN))
      .mockResolvedValueOnce(reply(200, { name: "admin", role: "operator", token_id: 1 }))
      .mockResolvedValueOnce(reply(204));
    vi.stubGlobal("fetch", fetchMock);
    const session = useSession();
    await session.login("admin", "pw", false);
    await session.logout();
    expect(session.token).toBeNull();
    expect(sessionStorage.getItem("confluxius.token")).toBeNull();
    expect(nth(fetchMock.mock.calls, 2)[0]).toBe("/api/v1/auth/logout");
  });

  it("logout clears the token even when the server is gone", async () => {
    const fetchMock = vi
      .fn()
      .mockResolvedValueOnce(reply(200, LOGIN))
      .mockRejectedValueOnce(new TypeError("x"));
    vi.stubGlobal("fetch", fetchMock);
    const session = useSession();
    await session.login("admin", "pw", false);
    await session.logout();
    expect(session.token).toBeNull();
  });

  it("an unauthorized answer to a request with a token ends the session", async () => {
    const body = { error: { code: "unauthorized", params: {}, message: "x" } };
    vi.stubGlobal(
      "fetch",
      vi.fn().mockResolvedValueOnce(reply(200, LOGIN)).mockResolvedValueOnce(reply(401, body)),
    );
    const session = useSession();
    await session.login("admin", "pw", false);
    await expect(session.api.get("/api/v1/devices")).rejects.toBeDefined();
    expect(session.token).toBeNull();
    expect(session.expired).toBe(true);
  });

  it("storage failure keeps the session in memory", async () => {
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(reply(200, LOGIN)));
    vi.spyOn(Storage.prototype, "setItem").mockImplementation(() => {
      throw new Error("blocked");
    });
    const session = useSession();
    await session.login("admin", "pw", false);
    expect(session.token).toBe("tok-1");
  });

  it("the page speaks the language of the platform, whatever the browser says", async () => {
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(reply(200, { ...START, language: "en" })));
    const session = useSession();
    await session.loadStart();
    expect(session.start?.language).toBe("en");
    expect(language.value).toBe("en"); // the tests run in a German browser
  });

  it("the page follows the browser while the platform language was not set", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn().mockResolvedValue(reply(200, { ...START, language: "en", language_explicit: false })),
    );
    const session = useSession();
    await session.loadStart();
    expect(session.start?.language).toBe("en"); // the platform keeps its own language
    expect(language.value).toBe("de"); // the tests run in a German browser
  });

  it("an old language choice of the browser is ignored", async () => {
    localStorage.setItem("confluxius.language", "de");
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(reply(200, { ...START, language: "en" })));
    await useSession().loadStart();
    expect(language.value).toBe("en");
  });

  it("setup creates the user and logs it in", async () => {
    const fetchMock = vi
      .fn()
      .mockResolvedValueOnce(reply(201, { role: "operator" }))
      .mockResolvedValueOnce(reply(200, LOGIN))
      .mockResolvedValueOnce(reply(200, { name: "admin", role: "operator", token_id: 1 }))
      .mockResolvedValueOnce(reply(200, START));
    vi.stubGlobal("fetch", fetchMock);
    const session = useSession();
    await session.setup("K7M2-PX9R-W4TD", "admin", "a-long-password");
    expect(nth(fetchMock.mock.calls, 0)[0]).toBe("/api/v1/auth/setup");
    expect(session.token).toBe("tok-1");
    expect(session.settingUp).toBe(true);
  });
});

describe("session, the name of the account", () => {
  it("login reads the name of the account at once", async () => {
    const fetchMock = vi.fn(async (url: string) =>
      url === "/api/v1/auth/me"
        ? reply(200, { name: "admin", role: "operator", token_id: 1 })
        : reply(200, LOGIN),
    );
    vi.stubGlobal("fetch", fetchMock);
    const session = useSession();
    await session.login("admin", "pw", false);
    expect(session.name).toBe("admin");
  });

  it("a failing name lookup does not undo the login", async () => {
    const fetchMock = vi.fn(async (url: string) => (url === "/api/v1/auth/me" ? reply(500) : reply(200, LOGIN)));
    vi.stubGlobal("fetch", fetchMock);
    const session = useSession();
    await session.login("admin", "pw", false);
    expect(session.token).toBe("tok-1");
    expect(session.role).toBe("operator");
    expect(session.name).toBeNull();
  });
});
