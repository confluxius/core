import { describe, expect, it, vi } from "vitest";
import { ApiClient, ApiError } from "../api/client";
import { language } from "../text";
import { nth } from "./helpers";

function reply(status: number, body?: unknown): Response {
  return new Response(body === undefined ? null : JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

function client(fetchMock: typeof fetch, token: string | null = "tok") {
  const onUnauthorized = vi.fn();
  return {
    api: new ApiClient({ token: () => token, onUnauthorized, fetch: fetchMock }),
    onUnauthorized,
  };
}

describe("ApiClient", () => {
  it("sends bearer token", async () => {
    const fetchMock = vi.fn().mockResolvedValue(reply(200, { items: [] }));
    const { api } = client(fetchMock);
    expect(await api.get("/api/v1/devices")).toEqual({ items: [] });
    const [url, init] = nth(fetchMock.mock.calls, 0);
    expect(url).toBe("/api/v1/devices");
    expect(new Headers(init.headers).get("Authorization")).toBe("Bearer tok");
  });

  it("sends no authorization header without a token", async () => {
    const fetchMock = vi.fn().mockResolvedValue(reply(200, {}));
    await client(fetchMock, null).api.get("/api/v1/ui/start");
    expect(new Headers(nth(fetchMock.mock.calls, 0)[1].headers).has("Authorization")).toBe(false);
  });

  it("sends json bodies", async () => {
    const fetchMock = vi.fn().mockResolvedValue(reply(200, { ok: true }));
    await client(fetchMock).api.send("PUT", "/api/v1/config/master", { a: 1 });
    const init = nth(fetchMock.mock.calls, 0)[1];
    expect(init.method).toBe("PUT");
    expect(init.body).toBe('{"a":1}');
    expect(new Headers(init.headers).get("Content-Type")).toBe("application/json");
  });

  it("401 calls onUnauthorized and throws ApiError", async () => {
    const body = { error: { code: "unauthorized", params: {}, message: "Login required" } };
    const { api, onUnauthorized } = client(vi.fn().mockResolvedValue(reply(401, body)));
    await expect(api.get("/api/v1/devices")).rejects.toMatchObject({
      status: 401,
      code: "unauthorized",
    });
    expect(onUnauthorized).toHaveBeenCalledOnce();
  });

  it("401 without a token (a failed login) does not log anyone out", async () => {
    const body = { error: { code: "login_invalid", params: {}, message: "no" } };
    const { api, onUnauthorized } = client(vi.fn().mockResolvedValue(reply(401, body)), null);
    await expect(api.send("POST", "/api/v1/auth/login", {})).rejects.toBeInstanceOf(ApiError);
    expect(onUnauthorized).not.toHaveBeenCalled();
  });

  it("error body becomes code and params", async () => {
    const body = { error: { code: "stale_revision", params: { active: 5 }, message: "Changed" } };
    const { api } = client(vi.fn().mockResolvedValue(reply(409, body)));
    const error = await api.get("/x").catch((error_: ApiError) => error_);
    expect(error).toMatchObject({
      status: 409,
      code: "stale_revision",
      params: { active: 5 },
      message: "Changed",
    });
  });

  it("an answer that is not json still becomes an ApiError", async () => {
    const { api } = client(vi.fn().mockResolvedValue(new Response("<html>", { status: 502 })));
    await expect(api.get("/x")).rejects.toMatchObject({ status: 502, code: "http_502" });
  });

  it("network failure becomes code network", async () => {
    const { api } = client(vi.fn().mockRejectedValue(new TypeError("Failed to fetch")));
    await expect(api.get("/x")).rejects.toMatchObject({ status: 0, code: "network" });
  });

  it("204 gives undefined", async () => {
    const { api } = client(vi.fn().mockResolvedValue(new Response(null, { status: 204 })));
    expect(await api.send("POST", "/api/v1/auth/logout")).toBeUndefined();
  });
});

describe("language of the page", () => {
  it("is sent with every request, so the server answers its texts in it", async () => {
    const fetchMock = vi.fn().mockImplementation(async () => reply(200, {}));
    const { api } = client(fetchMock);
    language.value = "en";
    await api.get("/api/v1/setup/plugins");
    expect(new Headers(nth(fetchMock.mock.calls, 0)[1].headers).get("X-UI-Language")).toBe("en");
    language.value = "de";
    await api.get("/api/v1/setup/plugins");
    expect(new Headers(nth(fetchMock.mock.calls, 1)[1].headers).get("X-UI-Language")).toBe("de");
  });
});
