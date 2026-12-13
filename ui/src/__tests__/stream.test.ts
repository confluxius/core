import { describe, expect, it, vi } from "vitest";
import { openEventStream, type StreamEvent } from "../api/stream";
import { nth } from "./helpers";

const encoder = new TextEncoder();

/** A response whose body the test feeds chunk by chunk. */
function liveResponse() {
  let controller!: ReadableStreamDefaultController<Uint8Array>;
  const body = new ReadableStream<Uint8Array>({ start: (c) => (controller = c) });
  return {
    response: new Response(body, { status: 200, headers: { "Content-Type": "text/event-stream" } }),
    push: (text: string) => controller.enqueue(encoder.encode(text)),
    end: () => controller.close(),
  };
}

function collect() {
  const events: StreamEvent[] = [];
  const states: string[] = [];
  const controller = new AbortController();
  return { events, states, controller };
}

describe("event stream", () => {
  it("parses events split across chunks", async () => {
    const live = liveResponse();
    const { events, states, controller } = collect();
    const fetchMock = vi.fn().mockResolvedValue(live.response);
    const done = openEventStream({
      token: () => "tok",
      onEvent: (e) => events.push(e),
      onState: (s) => states.push(s),
      onUnauthorized: () => undefined,
      signal: controller.signal,
      fetch: fetchMock,
    });
    live.push("event: sta");
    live.push('te\ndata: {"value":"1"}\n\nevent: plugin\ndata: {"inst');
    live.push('ance":"a"}\n\n');
    await vi.waitFor(() => expect(events).toHaveLength(2));
    expect(events[0]).toEqual({ event: "state", data: { value: "1" } });
    expect(events[1]).toEqual({ event: "plugin", data: { instance: "a" } });
    controller.abort();
    await done;
  });

  it("ignores keepalive comments and the retry line", async () => {
    const live = liveResponse();
    const { events, controller } = collect();
    const done = openEventStream({
      token: () => "tok",
      onEvent: (e) => events.push(e),
      onState: () => undefined,
      onUnauthorized: () => undefined,
      signal: controller.signal,
      fetch: vi.fn().mockResolvedValue(live.response),
    });
    live.push("retry: 5000\n\n: keepalive\n\nevent: stopping\ndata: {}\n\n");
    await vi.waitFor(() => expect(events).toHaveLength(1));
    expect(nth(events, 0).event).toBe("stopping");
    controller.abort();
    await done;
  });

  it("sends the bearer header and reports connected", async () => {
    const live = liveResponse();
    const { states, controller } = collect();
    const fetchMock = vi.fn().mockResolvedValue(live.response);
    const done = openEventStream({
      token: () => "tok",
      onEvent: () => undefined,
      onState: (s) => states.push(s),
      onUnauthorized: () => undefined,
      signal: controller.signal,
      fetch: fetchMock,
    });
    await vi.waitFor(() => expect(states).toEqual(["connected"]));
    const [url, init] = nth(fetchMock.mock.calls, 0);
    expect(url).toBe("/api/v1/events");
    expect(new Headers(init.headers).get("Authorization")).toBe("Bearer tok");
    controller.abort();
    await done;
  });

  it("reconnects after the body ends", async () => {
    const first = liveResponse();
    const second = liveResponse();
    const { states, controller } = collect();
    const fetchMock = vi.fn().mockResolvedValueOnce(first.response).mockResolvedValueOnce(second.response);
    const done = openEventStream({
      token: () => "tok",
      onEvent: () => undefined,
      onState: (s) => states.push(s),
      onUnauthorized: () => undefined,
      signal: controller.signal,
      fetch: fetchMock,
      retryMs: 1,
    });
    await vi.waitFor(() => expect(states).toEqual(["connected"]));
    first.end();
    await vi.waitFor(() => expect(states).toEqual(["connected", "lost", "connected"]));
    expect(fetchMock).toHaveBeenCalledTimes(2);
    controller.abort();
    await done;
  });

  it("reconnects after a network failure", async () => {
    const live = liveResponse();
    const { states, controller } = collect();
    const fetchMock = vi
      .fn()
      .mockRejectedValueOnce(new TypeError("Failed to fetch"))
      .mockResolvedValueOnce(live.response);
    const done = openEventStream({
      token: () => "tok",
      onEvent: () => undefined,
      onState: (s) => states.push(s),
      onUnauthorized: () => undefined,
      signal: controller.signal,
      fetch: fetchMock,
      retryMs: 1,
    });
    await vi.waitFor(() => expect(states).toEqual(["lost", "connected"]));
    controller.abort();
    await done;
  });

  it("stops on 401", async () => {
    const { states, controller } = collect();
    const onUnauthorized = vi.fn();
    const fetchMock = vi.fn().mockResolvedValue(new Response("{}", { status: 401 }));
    await openEventStream({
      token: () => "tok",
      onEvent: () => undefined,
      onState: (s) => states.push(s),
      onUnauthorized,
      signal: controller.signal,
      fetch: fetchMock,
      retryMs: 1,
    });
    expect(onUnauthorized).toHaveBeenCalledOnce();
    expect(fetchMock).toHaveBeenCalledTimes(1);
  });

  it("a busy server (503, too many streams) is retried, not fatal", async () => {
    const live = liveResponse();
    const { states, controller } = collect();
    const fetchMock = vi
      .fn()
      .mockResolvedValueOnce(new Response("{}", { status: 503 }))
      .mockResolvedValueOnce(live.response);
    const done = openEventStream({
      token: () => "tok",
      onEvent: () => undefined,
      onState: (s) => states.push(s),
      onUnauthorized: () => undefined,
      signal: controller.signal,
      fetch: fetchMock,
      retryMs: 1,
    });
    await vi.waitFor(() => expect(states).toEqual(["lost", "connected"]));
    controller.abort();
    await done;
  });
});
