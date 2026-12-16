/** Checking a draft while it is typed: what is sent, when, and what an answer means for the
 * cards. The platform answers by position in what was sent; the cards go by their keys, because
 * they can be removed while a check is under way. */
import { ApiError } from "../api/client";
import type { CheckReply, Finding, Preview } from "../api/types";
import { gaps, INPUT_NAME, toSettings, type ValueDraft } from "./computedDraft";

export interface Sent {
  settings: { values: Record<string, unknown>[] };
  /** The key of each value sent. */
  keys: string[];
  /** For each value sent: the row in the draft of each input sent. */
  inputs: number[][];
  /** Keys sent as they are saved: what is said about them is not about the draft. */
  ignored: Set<string>;
  signature: string;
}

export interface CardResult {
  preview: Preview | null;
  findings: (Finding & { inputRow: number | null })[];
}

export interface CheckResult {
  cards: Record<string, CardResult>;
  /** What belongs to no card of the draft. */
  global: Finding[];
  /** Why there is no new answer; what is shown is then the last one. */
  unavailable: ApiError | null;
}

export function emptyResult(): CheckResult {
  return { cards: {}, global: [], unavailable: null };
}

/** The draft as far as it can be checked: one card that is not filled in yet must not take the
 * previews of the others away. A saved card in that state goes as it is saved, else the platform
 * would take it for removed. null: there is nothing to check. */
export function sendable(values: ValueDraft[], stored: ValueDraft[]): Sent | null {
  const settings: Record<string, unknown>[] = [];
  const keys: string[] = [];
  const inputs: number[][] = [];
  const ignored = new Set<string>();
  for (const value of values) {
    const unfinished = gaps(value).some((gap) => gap.field !== "inputs");
    const used = unfinished ? stored.find((s) => s.key === value.key) : value;
    if (!used) continue;
    if (unfinished) ignored.add(value.key);
    const rows = used.inputs.flatMap((input, row) =>
      INPUT_NAME.test(input.name) && input.source !== "" ? [row] : [],
    );
    const [setting] = toSettings([{ ...used, inputs: rows.flatMap((row) => used.inputs[row] ?? []) }]);
    if (!setting) continue;
    settings.push(setting);
    keys.push(value.key);
    inputs.push(rows);
  }
  if (settings.length === 0) return null;
  // with the rows: a removed unfinished row sends the same, but an answer would land elsewhere
  const signature = JSON.stringify([settings, inputs]);
  return { settings: { values: settings }, keys, inputs, ignored, signature };
}

export function mapReply(reply: CheckReply, sent: Sent, previous: CheckResult): CheckResult {
  // findings of the schema come without any preview: the last ones stay
  const none = Object.keys(reply.previews).length === 0;
  const cards: Record<string, CardResult> = {};
  for (const key of sent.keys) {
    if (sent.ignored.has(key)) continue;
    const preview = none ? (previous.cards[key]?.preview ?? null) : (reply.previews[key] ?? null);
    cards[key] = { preview, findings: [] };
  }
  const global: Finding[] = [];
  for (const finding of reply.findings) {
    if (finding.index === null) {
      global.push(finding);
      continue;
    }
    const key = sent.keys[finding.index];
    const card = key === undefined ? undefined : cards[key];
    const inputRow = finding.input === null ? null : (sent.inputs[finding.index]?.[finding.input] ?? null);
    card?.findings.push({ ...finding, inputRow });
  }
  return { cards, global, unavailable: null };
}

/** Refusals that no change of the draft can undo. */
const FINAL = new Set(["from_yaml", "id_taken"]);

export function createChecker(options: {
  send: (settings: Sent["settings"]) => Promise<CheckReply>;
  current: () => Sent | null;
  onResult: (result: CheckResult) => void;
  onRefused: (error: ApiError) => void;
  delay?: number;
}) {
  const delay = options.delay ?? 600;
  let timer: ReturnType<typeof setTimeout> | undefined;
  let waiting = false; // a timer runs: the user may still be typing
  let asking = false;
  let wanted = false; // a check came due while one was under way
  let disposed = false;
  let last = emptyResult();

  function show(result: CheckResult): void {
    last = result;
    options.onResult(result);
  }

  async function run(): Promise<void> {
    if (disposed) return;
    if (asking) {
      wanted = true;
      return;
    }
    const sent = options.current();
    if (!sent) {
      show(emptyResult());
      return;
    }
    asking = true;
    wanted = false;
    let reply: CheckReply | null = null;
    let failure: ApiError | null = null;
    try {
      reply = await options.send(sent.settings);
    } catch (error) {
      if (!(error instanceof ApiError)) throw error;
      failure = error;
    } finally {
      asking = false;
    }
    if (disposed) return;
    if (failure && FINAL.has(failure.code)) {
      options.onRefused(failure);
      return;
    }
    if (options.current()?.signature !== sent.signature) {
      // an answer about a draft that is gone; unless the user still types, ask about this one
      if (wanted || !waiting) void run();
      return;
    }
    show(reply ? mapReply(reply, sent, last) : { ...last, unavailable: failure });
  }

  function stopTimer(): void {
    clearTimeout(timer);
    waiting = false;
  }

  return {
    /** The rows of a card moved: what was said about single rows would stand at others. */
    forgetRows(key: string): void {
      const card = last.cards[key];
      if (!card || disposed) return;
      const findings = card.findings.filter((f) => f.inputRow === null);
      show({ ...last, cards: { ...last.cards, [key]: { ...card, findings } } });
    },
    changed(): void {
      if (disposed) return;
      stopTimer();
      waiting = true;
      timer = setTimeout(() => {
        waiting = false;
        void run();
      }, delay);
    },
    now(): void {
      stopTimer();
      void run();
    },
    dispose(): void {
      disposed = true;
      stopTimer();
    },
  };
}
