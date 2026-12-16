export interface StreamEvent {
  event: string;
  data: unknown;
}

export interface StreamOptions {
  token: () => string | null;
  onEvent: (event: StreamEvent) => void;
  onState: (state: "connected" | "lost") => void;
  /** The server refused the token: the stream stops and is not retried. */
  onUnauthorized: () => void;
  signal: AbortSignal;
  fetch?: typeof fetch;
  /** Pause before a new attempt; the server's `retry:` line overrides it. */
  retryMs?: number;
}

const DEFAULT_RETRY_MS = 5000;

function parseBlock(block: string): { event: StreamEvent | null; retry: number | null } {
  let name = "message";
  let retry: number | null = null;
  const data: string[] = [];
  for (const line of block.split("\n")) {
    if (line === "" || line.startsWith(":")) continue;
    const colon = line.indexOf(":");
    const field = colon === -1 ? line : line.slice(0, colon);
    const value = colon === -1 ? "" : line.slice(colon + 1).replace(/^ /, "");
    if (field === "event") name = value;
    else if (field === "data") data.push(value);
    else if (field === "retry" && /^\d+$/.test(value)) retry = Number(value);
  }
  if (data.length === 0) return { event: null, retry };
  try {
    return { event: { event: name, data: JSON.parse(data.join("\n")) }, retry };
  } catch {
    return { event: null, retry };
  }
}

function pause(ms: number, signal: AbortSignal): Promise<void> {
  return new Promise((resolve) => {
    const timer = setTimeout(resolve, ms);
    signal.addEventListener(
      "abort",
      () => {
        clearTimeout(timer);
        resolve();
      },
      { once: true },
    );
  });
}

/** Reads the body until it ends and hands on every complete block. */
async function readBlocks(
  reader: ReadableStreamDefaultReader<Uint8Array>,
  decoder: TextDecoder,
  onBlock: (block: string) => void,
): Promise<void> {
  let buffer = "";
  for (;;) {
    const { done, value } = await reader.read();
    if (done) return;
    buffer += decoder.decode(value, { stream: true }).replaceAll("\r\n", "\n");
    let end = buffer.indexOf("\n\n");
    while (end !== -1) {
      onBlock(buffer.slice(0, end));
      buffer = buffer.slice(end + 2);
      end = buffer.indexOf("\n\n");
    }
  }
}

/**
 * Reads the server's event stream with `fetch`, because the browser's `EventSource` cannot send
 * the Authorization header. Reconnects after every end or failure until `signal` is aborted.
 */
export async function openEventStream(options: StreamOptions): Promise<void> {
  const call = options.fetch ?? ((...args: Parameters<typeof fetch>) => globalThis.fetch(...args));
  let retryMs = options.retryMs ?? DEFAULT_RETRY_MS;
  const decoder = new TextDecoder();

  while (!options.signal.aborted) {
    try {
      const headers = new Headers({ Accept: "text/event-stream" });
      const token = options.token();
      if (token) headers.set("Authorization", `Bearer ${token}`);
      const response = await call("/api/v1/events", { headers, signal: options.signal });
      if (response.status === 401) {
        options.onUnauthorized();
        return;
      }
      if (!response.ok || !response.body) throw new Error(`status ${response.status}`);
      options.onState("connected");
      const reader = response.body.getReader();
      options.signal.addEventListener("abort", () => void reader.cancel().catch(() => undefined), {
        once: true,
      });
      await readBlocks(reader, decoder, (block) => {
        const parsed = parseBlock(block);
        if (parsed.retry !== null && options.retryMs === undefined) retryMs = parsed.retry;
        if (parsed.event) options.onEvent(parsed.event);
      });
    } catch {
      // aborted, refused or interrupted: handled below
    }
    if (options.signal.aborted) return;
    options.onState("lost");
    await pause(retryMs, options.signal);
  }
}
