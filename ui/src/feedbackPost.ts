/** Sends a feedback report to the website, which mails it to the maintainers. The one request of
 * the UI to an address outside, made only when the person clicks "send". */
import { isRecord } from "./guards";

export const FEEDBACK_ENDPOINT = "https://www.confluxius.com/api/rueckmeldung.php";
export const FEEDBACK_MAX_BYTES = 2 * 1024 * 1024;
const TIMEOUT_MS = 10_000;
const MAX_CONTACT = 254;

export type FeedbackKind = "profile" | "meter" | "device";

export interface FeedbackPost {
  kind: FeedbackKind;
  subject: string;
  report: string;
  /** A mail address for questions, or empty; it is not part of the report text. */
  contact: string;
}

export type SendResult =
  | { ok: true; id: string }
  | { ok: false; reason: "too_big" | "offline" | "timeout" | "rejected"; code?: string };

// What the website takes (PHP FILTER_VALIDATE_EMAIL): ASCII, dots only between parts, a domain of
// at least two labels with no hyphen at their edges.
const ATOM = "[A-Za-z0-9!#$%&'*+/=?^_`{|}~-]+";
const LABEL = "[A-Za-z0-9](?:[A-Za-z0-9-]*[A-Za-z0-9])?";
const ADDRESS = new RegExp(String.raw`^${ATOM}(?:\.${ATOM})*@${LABEL}(?:\.${LABEL})+$`);

/** Empty, or an address the website takes. */
export function contactValid(text: string): boolean {
  if (text === "") return true;
  return text.length <= MAX_CONTACT && ADDRESS.test(text);
}

/** Whether the website refused the address: then the field says so, not "no connection". */
export function contactRefused(result: SendResult): boolean {
  return !result.ok && result.reason === "rejected" && result.code === "contact";
}

async function refusal(response: Response): Promise<SendResult> {
  try {
    const parsed: unknown = await response.json();
    const answer = isRecord(parsed) ? parsed : {};
    if (response.ok && answer.ok === true && typeof answer.id === "string") return { ok: true, id: answer.id };
    if (typeof answer.error === "string") return { ok: false, reason: "rejected", code: answer.error };
  } catch {
    // an answer that is no JSON: a page of the hoster, a proxy
  }
  return { ok: false, reason: "rejected" };
}

/** A simple CORS request (POST, text/plain), so the browser sends it without asking first. */
export async function sendReport(post: FeedbackPost, fetcher: typeof fetch = fetch): Promise<SendResult> {
  const body = JSON.stringify(post);
  if (new TextEncoder().encode(body).length > FEEDBACK_MAX_BYTES) return { ok: false, reason: "too_big" };
  const stop = new AbortController();
  const timer = setTimeout(() => stop.abort(), TIMEOUT_MS);
  try {
    const response = await fetcher(FEEDBACK_ENDPOINT, {
      method: "POST",
      credentials: "omit",
      headers: { "Content-Type": "text/plain;charset=utf-8" },
      body,
      signal: stop.signal,
    });
    return await refusal(response);
  } catch {
    return { ok: false, reason: stop.signal.aborted ? "timeout" : "offline" };
  } finally {
    clearTimeout(timer);
  }
}
