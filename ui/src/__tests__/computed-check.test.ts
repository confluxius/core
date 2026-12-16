import { defined } from "./helpers";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { ApiError } from "../api/client";
import type { CheckReply, Finding, Preview } from "../api/types";
import { createChecker, emptyResult, mapReply, sendable, type CheckResult } from "../stores/computedCheck";
import type { ValueDraft } from "../stores/computedDraft";

const input = (name: string, source: string, replacement = "") => ({ name, source, replacement, rest: {} });
function value(key: string, patch: Partial<ValueDraft> = {}): ValueDraft {
  return {
    key, name: key.toUpperCase(), measurement_class: "other", unit: "", value_behavior: "measurement",
    formula: "a", inputs: [input("a", "u:a")], rest: {}, ...patch,
  };
}
const preview = (text: string): Preview => ({ value: text, incomplete: false, reason: null });
const finding = (patch: Partial<Finding>): Finding => ({
  severity: "error", code: "x", index: null, field: null, input: null, params: {}, message: "m", hint: "h", ...patch,
});
const answer = (previews: Record<string, Preview>, findings: Finding[] = []): CheckReply => ({
  revision: 1, uids: {}, findings, previews,
});

describe("what is sent to the check", () => {
  it("a half filled new card does not empty the other previews", () => {
    const sent = defined(sendable([value("done"), value("new", { formula: "" })], []));
    expect(sent.keys).toEqual(["done"]);
    expect(sent.settings.values.map((v) => v.key)).toEqual(["done"]);
  });

  it("an unfinished stored card goes as it is saved, and what is said about it is dropped", () => {
    const saved = value("old", { formula: "a * 2" });
    const sent = defined(sendable([value("old", { name: "" }), value("done")], [saved]));
    expect(sent.settings.values[0]).toMatchObject({ key: "old", name: "OLD", formula: "a * 2" });
    const result = mapReply(
      answer({ old: preview("2"), done: preview("1") }, [finding({ index: 0, field: "formula" })]),
      sent,
      emptyResult(),
    );
    expect(Object.keys(result.cards)).toEqual(["done"]);
    expect(result.global).toEqual([]);
  });

  it("nothing is checked while there is nothing to send", () => {
    expect(sendable([value("new", { name: "" })], [])).toBeNull();
    expect(sendable([], [])).toBeNull();
  });

  it("leaves out an unfinished input row and an unreadable replacement", () => {
    const sent = defined(sendable([value("v", { inputs: [input("x", ""), input("b", "u:b", "zwei")] })], []));
    expect(defined(sent.settings.values[0]).inputs).toEqual([{ name: "b", source: "u:b" }]);
    expect(sent.inputs).toEqual([[1]]);
  });

  it("another place of a row is another draft, even if the same is sent", () => {
    const before = defined(sendable([value("v", { inputs: [input("x", ""), input("a", "u:a")] })], []));
    const after = defined(sendable([value("v", { inputs: [input("a", "u:a")] })], []));
    expect(after.settings).toEqual(before.settings);
    expect(after.signature).not.toBe(before.signature);
  });

  it("findings follow the card and the input row", () => {
    const draft = [
      value("unfinished", { formula: "" }),
      value("v", { inputs: [input("x", ""), input("a", "u:a")] }),
    ];
    const sent = defined(sendable(draft, []));
    const result = mapReply(
      answer({ v: preview("1") }, [
        finding({ code: "source_missing", index: 0, field: "inputs", input: 0 }),
        finding({ code: "breaks_other", severity: "hint" }),
      ]),
      sent,
      emptyResult(),
    );
    expect(defined(result.cards.v).findings.map((f) => [f.code, f.inputRow])).toEqual([["source_missing", 1]]);
    expect(result.global.map((f) => f.code)).toEqual(["breaks_other"]);
  });

  it("a reply with schema findings keeps the last previews", () => {
    const sent = defined(sendable([value("v")], []));
    const before = mapReply(answer({ v: preview("7") }), sent, emptyResult());
    const after = mapReply(answer({}, [finding({ code: "too_long", index: 0, field: "name" })]), sent, before);
    expect(defined(after.cards.v).preview).toEqual(preview("7"));
    expect(defined(after.cards.v).findings.map((f) => f.code)).toEqual(["too_long"]);
  });
});

describe("the checker", () => {
  beforeEach(() => vi.useFakeTimers());
  afterEach(() => vi.useRealTimers());

  function rig() {
    let draft = [value("v")];
    const asked: { values: string[]; resolve: (r: CheckReply) => void; reject: (e: unknown) => void }[] = [];
    const results: CheckResult[] = [];
    const refused: string[] = [];
    const checker = createChecker({
      send: (settings) =>
        new Promise<CheckReply>((resolve, reject) =>
          asked.push({ values: settings.values.map((v) => String(v.formula)), resolve, reject }),
        ),
      current: () => sendable(draft, []),
      onResult: (result) => results.push(result),
      onRefused: (error) => refused.push(error.code),
    });
    const type = (formula: string) => {
      draft = [value("v", { formula })];
      checker.changed();
    };
    return { checker, asked, results, refused, type, set: (next: ValueDraft[]) => (draft = next) };
  }
  const wait = (ms: number) => vi.advanceTimersByTimeAsync(ms);

  it("waits for 600 ms of rest and asks once", async () => {
    const { asked, type } = rig();
    type("a");
    await wait(300);
    type("a +");
    await wait(300);
    type("a + 1");
    await wait(599);
    expect(asked).toHaveLength(0);
    await wait(1);
    expect(asked.map((a) => a.values)).toEqual([["a + 1"]]);
  });

  it("one request at a time, then the latest draft", async () => {
    const { asked, results, type } = rig();
    type("1");
    await wait(600);
    type("2");
    await wait(600);
    type("3");
    await wait(600);
    expect(asked).toHaveLength(1);
    defined(asked[0]).resolve(answer({ v: preview("1") }));
    await wait(0);
    expect(asked.map((a) => a.values)).toEqual([["1"], ["3"]]);
    expect(results).toHaveLength(0); // the first answer was about a draft that is gone
    defined(asked[1]).resolve(answer({ v: preview("3") }));
    await wait(5000);
    expect(results.map((r) => defined(defined(r.cards.v).preview).value)).toEqual(["3"]);
    expect(asked).toHaveLength(2);
  });

  it("an answer to an older draft is not shown, and the user may still be typing", async () => {
    const { asked, results, type } = rig();
    type("1");
    await wait(600);
    type("2"); // its pause has not passed when the answer arrives
    defined(asked[0]).resolve(answer({ v: preview("1") }, [finding({ index: 0 })]));
    await wait(0);
    expect(results).toHaveLength(0);
    expect(asked).toHaveLength(1);
    await wait(600);
    expect(asked.map((a) => a.values)).toEqual([["1"], ["2"]]);
  });

  it("asks at once when asked to", async () => {
    const { checker, asked } = rig();
    checker.now();
    await wait(0);
    expect(asked).toHaveLength(1);
  });

  it("a draft with nothing to check clears what was said", async () => {
    const { checker, asked, results, set } = rig();
    set([]);
    checker.now();
    await wait(0);
    expect(asked).toHaveLength(0);
    expect(results).toEqual([emptyResult()]);
  });

  it.each([0, 403, 503])("a failed check keeps the last result and says so (status %s)", async (status) => {
    const { asked, results, type } = rig();
    type("1");
    await wait(600);
    defined(asked[0]).resolve(answer({ v: preview("1") }));
    await wait(0);
    type("2");
    await wait(600);
    defined(asked[1]).reject(new ApiError(status, "x", {}, "x"));
    await wait(10_000);
    const last = defined(results[results.length - 1]);
    expect(defined(last.unavailable).status).toBe(status);
    expect(defined(defined(last.cards.v).preview).value).toBe("1");
    expect(asked).toHaveLength(2); // no retry on its own
  });

  it("forgets what was said about the rows of a card, also for the answers to come", async () => {
    const { checker, asked, results, type } = rig();
    type("1");
    await wait(600);
    defined(asked[0]).resolve(
      answer({ v: preview("1") }, [finding({ index: 0, field: "inputs", input: 0 }), finding({ index: 0, field: "formula" })]),
    );
    await wait(0);
    checker.forgetRows("v");
    expect(defined(defined(results[results.length - 1]).cards.v).findings.map((f) => f.field)).toEqual(["formula"]);
    type("2");
    await wait(600);
    defined(asked[1]).reject(new ApiError(503, "x", {}, "x"));
    await wait(0);
    expect(defined(defined(results[results.length - 1]).cards.v).findings.map((f) => f.field)).toEqual(["formula"]);
  });

  it.each(["from_yaml", "id_taken"])("hands %s to the page", async (code) => {
    const { asked, results, refused, type } = rig();
    type("1");
    await wait(600);
    defined(asked[0]).reject(new ApiError(409, code, {}, "x"));
    await wait(0);
    expect(refused).toEqual([code]);
    expect(results).toHaveLength(0);
  });

  it("nothing happens after dispose", async () => {
    const { checker, asked, results, type } = rig();
    type("1");
    await wait(600);
    type("2");
    checker.dispose();
    defined(asked[0]).resolve(answer({ v: preview("1") }));
    await wait(10_000);
    checker.changed();
    checker.now();
    await wait(10_000);
    expect(asked).toHaveLength(1);
    expect(results).toHaveLength(0);
  });
});
