import { afterEach, describe, expect, it, vi } from "vitest";
import { FEEDBACK_ENDPOINT, FEEDBACK_MAX_BYTES, contactValid, sendReport } from "../feedbackPost";
import { nth } from "./helpers";

const INPUT = { kind: "profile" as const, subject: "Profilrückmeldung: growatt x – läuft", report: "Bericht", contact: "a@b.de" };

function reply(status: number, body: unknown): Response {
  return new Response(typeof body === "string" ? body : JSON.stringify(body), { status });
}

afterEach(() => {
  vi.useRealTimers();
});

describe("sendReport", () => {
  it("posts the report as plain text without credentials and returns the id", async () => {
    const fetcher = vi.fn<typeof fetch>().mockResolvedValue(reply(200, { ok: true, id: "20261214-120000-abcdef" }));
    const result = await sendReport(INPUT, fetcher);
    expect(result).toEqual({ ok: true, id: "20261214-120000-abcdef" });
    expect(fetcher).toHaveBeenCalledTimes(1);
    const [url, init = {}] = nth(fetcher.mock.calls, 0);
    expect(url).toBe(FEEDBACK_ENDPOINT);
    expect(FEEDBACK_ENDPOINT).toBe("https://www.confluxius.com/api/rueckmeldung.php");
    expect(init.method).toBe("POST");
    expect(init.credentials).toBe("omit");
    expect(new Headers(init.headers).get("Content-Type")).toBe("text/plain;charset=utf-8");
    expect(typeof init.body).toBe("string");
    expect(JSON.parse(String(init.body))).toEqual(INPUT);
  });

  it("names the refusal of the website", async () => {
    const fetcher = vi.fn().mockResolvedValue(reply(429, { ok: false, error: "rate" }));
    expect(await sendReport(INPUT, fetcher)).toEqual({ ok: false, reason: "rejected", code: "rate" });
  });

  it("counts an answer that is no JSON as refused", async () => {
    const fetcher = vi.fn().mockResolvedValue(reply(500, "<html>"));
    expect(await sendReport(INPUT, fetcher)).toEqual({ ok: false, reason: "rejected" });
  });

  it("is offline when the request cannot go out", async () => {
    const fetcher = vi.fn().mockRejectedValue(new TypeError("Failed to fetch"));
    expect(await sendReport(INPUT, fetcher)).toEqual({ ok: false, reason: "offline" });
  });

  it("gives up after ten seconds", async () => {
    vi.useFakeTimers();
    const fetcher = vi.fn<typeof fetch>(
      (_url, init) =>
        new Promise<Response>((_resolve, reject) => {
          init?.signal?.addEventListener("abort", () => reject(new DOMException("aborted", "AbortError")));
        }),
    );
    const pending = sendReport(INPUT, fetcher);
    await vi.advanceTimersByTimeAsync(10_000);
    expect(await pending).toEqual({ ok: false, reason: "timeout" });
  });

  it("does not send what is larger than the website takes", async () => {
    const fetcher = vi.fn();
    const report = "ä".repeat(FEEDBACK_MAX_BYTES / 2); // two bytes each in UTF-8, plus the rest of the JSON
    expect(await sendReport({ ...INPUT, report }, fetcher)).toEqual({ ok: false, reason: "too_big" });
    expect(fetcher).not.toHaveBeenCalled();
  });
});

describe("contactValid", () => {
  it.each([
    ["", true],
    ["a@b.de", true],
    ["vor.name@beispiel.example.org", true],
    ["a@b", false],
    ["a b@c.de", false],
    ["a@b.de\n", false],
    ["kein", false],
    [`${"a".repeat(250)}@b.de`, false],
    // as the website: ASCII only, no dot at the start, the end or twice, no hyphen at a label's edge
    ["a..b@c.de", false],
    [".a@b.de", false],
    ["a.@b.de", false],
    ["ä@b.de", false],
    ["a@b..de", false],
    ["a@-b.de", false],
    ["first.last+tag@sub.example.org", true],
  ])("%j is %s", (text, fine) => {
    expect(contactValid(text)).toBe(fine);
  });
});
