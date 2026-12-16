import { createPinia, setActivePinia } from "pinia";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { OutputValue } from "../api/types";
import { POLL_MS, useCommands } from "../stores/commands";
import { useSession } from "../stores/session";
import { mockApi, nth, reply } from "./helpers";

const OUT = "hof/AABB/relay_0";
const PULSE: OutputValue = {
  entity_id: "switch.relay_0_pulse",
  point: "relay_0_pulse",
  entity_type: "button",
  action: "pulse",
  writable: true,
};
const UP: OutputValue = { ...PULSE, entity_id: "cover.roller_0_open", point: "roller_0_open", action: "up" };
const STOP: OutputValue = { ...PULSE, entity_id: "cover.roller_0_stop", point: "roller_0_stop", action: "stop" };

const cmd = (id: number, state: string, reason: string | null = null) => ({
  id,
  key: null,
  entity_id: "switch.relay_0_pulse",
  setpoint: "1",
  origin: "user",
  actor: "probe",
  state,
  reason,
  readback: null,
  duplicates: 0,
  created_at: "2026-11-29T10:00:00Z",
});

/** Answers a list of replies one after the other; the last one repeats. */
function sequence(...items: (() => Response)[]) {
  let i = 0;
  return () => nth(items, Math.min(i++, items.length - 1))();
}

function setup(routes: Parameters<typeof mockApi>[0]) {
  const api = mockApi({
    "GET /api/v1/devices": reply(200, { items: [] }),
    "GET /api/v1/entities": reply(200, { items: [] }),
    "GET /api/v1/states": reply(200, { items: [] }),
    "GET /api/v1/integrations": reply(200, { items: [] }),
    "GET /api/v1/outputs": reply(200, { control_active: true, items: [] }),
    ...routes,
  });
  setActivePinia(createPinia());
  useSession().token = "tok";
  return { api, commands: useCommands() };
}

const posts = (api: ReturnType<typeof mockApi>) => api.calls.filter((c) => c.key === "POST /api/v1/commands");
const gets = (api: ReturnType<typeof mockApi>, id: number) =>
  api.calls.filter((c) => c.key === `GET /api/v1/commands/${id}`);

beforeEach(() => vi.useFakeTimers());
afterEach(() => {
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

describe("sending a command", () => {
  it("sends once and polls until the end", async () => {
    const { api, commands } = setup({
      "POST /api/v1/commands": reply(202, { id: 7, state: "queued", duplicate_of: null, reason: null, retry_after: null }),
      "GET /api/v1/commands/7": sequence(
        () => reply(200, cmd(7, "sent")),
        () => reply(200, cmd(7, "pending_confirmation")),
        () => reply(200, cmd(7, "confirmed")),
      ),
    });
    await commands.send(OUT, PULSE, "1", true);
    expect(commands.latest(OUT)?.phase).toBe("open");
    expect(commands.locked(OUT)).toBe(true);
    await vi.advanceTimersByTimeAsync(POLL_MS * 3);
    expect(commands.latest(OUT)?.phase).toBe("confirmed");
    expect(commands.locked(OUT)).toBe(false);
    const polled = gets(api, 7).length;
    await vi.advanceTimersByTimeAsync(POLL_MS * 5);
    expect(gets(api, 7)).toHaveLength(polled);
    expect(posts(api)).toHaveLength(1);
    expect(nth(posts(api), 0).body).toEqual({ entity_id: "switch.relay_0_pulse", setpoint: "1" });
  });

  it("never sends again after an error", async () => {
    const { api, commands } = setup({
      "POST /api/v1/commands": reply(422, {
        error: { code: "too_soon", params: {}, message: "x" },
        command: { id: 8, state: "rejected", reason: "too_soon", retry_after: 4.2 },
      }),
    });
    await commands.send(OUT, PULSE, "1", true);
    const last = commands.latest(OUT);
    expect(last?.phase).toBe("failed");
    expect(last?.reason).toBe("too_soon");
    expect(last?.retryAfter).toBe(4.2);
    await vi.advanceTimersByTimeAsync(POLL_MS * 5);
    expect(posts(api)).toHaveLength(1);
  });

  it("a lost answer locks the output until acknowledged", async () => {
    const { api, commands } = setup({
      "POST /api/v1/commands": () => {
        throw new TypeError("network");
      },
    });
    await commands.send(OUT, PULSE, "1", true);
    expect(commands.latest(OUT)?.phase).toBe("lost");
    expect(commands.locked(OUT)).toBe(true);
    commands.acknowledge(OUT);
    expect(commands.locked(OUT)).toBe(false);
    await vi.advanceTimersByTimeAsync(POLL_MS * 3);
    expect(posts(api)).toHaveLength(1);
  });

  it("a 500 answer counts as lost, 503 commands_unavailable as failed", async () => {
    const first = setup({ "POST /api/v1/commands": reply(500, { error: { code: "internal", params: {}, message: "x" } }) });
    await first.commands.send(OUT, PULSE, "1", true);
    expect(first.commands.latest(OUT)?.phase).toBe("lost");

    const second = setup({
      "POST /api/v1/commands": reply(503, { error: { code: "commands_unavailable", params: {}, message: "x" } }),
    });
    await second.commands.send(OUT, PULSE, "1", true);
    expect(second.commands.latest(OUT)?.phase).toBe("failed");
    expect(second.commands.latest(OUT)?.reason).toBe("commands_unavailable");
  });

  it("a failing poll keeps the command open", async () => {
    const { commands } = setup({
      "POST /api/v1/commands": reply(202, { id: 7, state: "sent", duplicate_of: null, reason: null, retry_after: null }),
      "GET /api/v1/commands/7": sequence(
        () => {
          throw new TypeError("network");
        },
        () => {
          throw new TypeError("network");
        },
        () => reply(200, cmd(7, "confirmed")),
      ),
    });
    await commands.send(OUT, PULSE, "1", true);
    await vi.advanceTimersByTimeAsync(POLL_MS);
    expect(commands.latest(OUT)?.phase).toBe("open");
    await vi.advanceTimersByTimeAsync(POLL_MS);
    expect(commands.latest(OUT)?.phase).toBe("open");
    await vi.advanceTimersByTimeAsync(POLL_MS);
    expect(commands.latest(OUT)?.phase).toBe("confirmed");
  });

  it("follows the original of a duplicate", async () => {
    const { api, commands } = setup({
      "POST /api/v1/commands": reply(202, { id: 9, state: "queued", duplicate_of: 8, reason: null, retry_after: null }),
      "GET /api/v1/commands/8": reply(200, cmd(8, "confirmed")),
    });
    await commands.send(OUT, STOP, "1", true);
    await vi.advanceTimersByTimeAsync(POLL_MS);
    expect(gets(api, 8)).toHaveLength(1);
    expect(commands.latest(OUT)?.id).toBe(8);
    expect(commands.latest(OUT)?.phase).toBe("confirmed");
  });

  it("takes a final state from the answer without polling", async () => {
    const { api, commands } = setup({
      "POST /api/v1/commands": reply(202, { id: 5, state: "failed", duplicate_of: null, reason: "stopped", retry_after: null }),
    });
    await commands.send(OUT, UP, "1", true);
    expect(commands.latest(OUT)?.phase).toBe("failed");
    expect(commands.latest(OUT)?.reason).toBe("stopped");
    await vi.advanceTimersByTimeAsync(POLL_MS * 3);
    expect(api.calls.some((c) => c.key.startsWith("GET /api/v1/commands/"))).toBe(false);
  });

  it("a stop goes out while another command is open", async () => {
    let n = 0;
    const { api, commands } = setup({
      "POST /api/v1/commands": () => {
        n += 1;
        return reply(202, { id: 10 + n, state: "queued", duplicate_of: null, reason: null, retry_after: null });
      },
      "GET /api/v1/commands/11": reply(200, cmd(11, "pending_confirmation")),
      "GET /api/v1/commands/12": reply(200, cmd(12, "confirmed")),
    });
    await commands.send(OUT, UP, "1", true);
    expect(commands.locked(OUT)).toBe(true);
    await commands.send(OUT, STOP, "1", true);
    expect(posts(api)).toHaveLength(2);
    expect(commands.latest(OUT)?.action).toBe("stop");
  });

  it("reads the lists again when control was switched off meanwhile", async () => {
    const { api, commands } = setup({
      "POST /api/v1/commands": reply(202, { id: 7, state: "queued", duplicate_of: null, reason: null, retry_after: null }),
      "GET /api/v1/commands/7": reply(200, cmd(7, "failed", "control_off")),
    });
    await commands.send(OUT, PULSE, "1", true);
    await vi.advanceTimersByTimeAsync(POLL_MS);
    expect(commands.latest(OUT)?.phase).toBe("failed");
    expect(api.calls.some((c) => c.key === "GET /api/v1/outputs")).toBe(true);
  });

  it("stops polling on logout", async () => {
    const { api, commands } = setup({
      "POST /api/v1/commands": reply(202, { id: 7, state: "sent", duplicate_of: null, reason: null, retry_after: null }),
      "GET /api/v1/commands/7": reply(200, cmd(7, "sent")),
    });
    await commands.send(OUT, PULSE, "1", true);
    await vi.advanceTimersByTimeAsync(POLL_MS);
    const polled = gets(api, 7).length;
    useSession().token = null;
    await vi.advanceTimersByTimeAsync(POLL_MS * 5);
    expect(gets(api, 7)).toHaveLength(polled);
    expect(commands.locked(OUT)).toBe(false);
  });
});
