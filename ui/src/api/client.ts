import { language } from "../text";

export class ApiError extends Error {
  constructor(
    public status: number,
    public code: string,
    public params: Record<string, unknown>,
    message: string,
    /** The whole answer, for what goes beyond the error (the issues of a refused change). */
    public body: Record<string, unknown> = {},
  ) {
    super(message);
    this.name = "ApiError";
  }
}

export interface ClientOptions {
  token: () => string | null;
  /** Called when a request that carried a token is refused with 401. */
  onUnauthorized: () => void;
  /** After every request that may have changed something, successful or not. */
  onWritten?: () => void;
  fetch?: typeof fetch;
}

type Method = "GET" | "POST" | "PUT" | "PATCH" | "DELETE";

export class ApiClient {
  constructor(private readonly opts: ClientOptions) {}

  get<T>(path: string, extra?: Record<string, string>): Promise<T> {
    return this.request<T>("GET", path, undefined, extra);
  }

  /** A Blob (a file) goes out as it is; everything else as JSON. */
  send<T>(method: Exclude<Method, "GET">, path: string, body?: unknown, extra?: Record<string, string>): Promise<T> {
    return this.request<T>(method, path, body, extra);
  }

  /** The same headers a request gets; the event stream is read with them. */
  headers(): Headers {
    const headers = new Headers({ Accept: "application/json" });
    const token = this.opts.token();
    if (token) headers.set("Authorization", `Bearer ${token}`);
    // the texts of the catalogs (plugins, forms) come in the language of the page
    headers.set("X-UI-Language", language.value);
    return headers;
  }

  private async request<T>(method: Method, path: string, body?: unknown, extra?: Record<string, string>): Promise<T> {
    const headers = this.headers();
    for (const [name, value] of Object.entries(extra ?? {})) headers.set(name, value);
    const sentToken = headers.has("Authorization");
    const init: RequestInit = { method, headers };
    if (body instanceof Blob) {
      headers.set("Content-Type", "application/octet-stream");
      init.body = body;
    } else if (body !== undefined) {
      headers.set("Content-Type", "application/json");
      init.body = JSON.stringify(body);
    }
    const call = this.opts.fetch ?? ((...args: Parameters<typeof fetch>) => globalThis.fetch(...args));
    let response: Response;
    try {
      response = await call(path, init);
    } catch {
      throw new ApiError(0, "network", {}, "The platform cannot be reached.");
    }
    if (method !== "GET") this.opts.onWritten?.();
    if (response.ok) {
      // the border to the platform: the caller names the type of the reply, the API documents it;
      // checking each reply would need a schema of every endpoint
      // eslint-disable-next-line @typescript-eslint/consistent-type-assertions
      return (response.status === 204 ? undefined : await response.json()) as T;
    }
    const error = await this.errorOf(response);
    if (response.status === 401 && sentToken) this.opts.onUnauthorized();
    throw error;
  }

  private async errorOf(response: Response): Promise<ApiError> {
    try {
      const body = await response.json();
      const found = body?.error;
      if (found && typeof found.code === "string") {
        return new ApiError(
          response.status,
          found.code,
          found.params ?? {},
          String(found.message ?? ""),
          body,
        );
      }
    } catch {
      // not a json answer (a proxy page, for instance)
    }
    return new ApiError(response.status, `http_${response.status}`, {}, response.statusText);
  }
}
