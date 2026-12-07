

/** Reads and writes one value of this browser; a storage that fails is never an error. */
function read(storage: "local" | "session", key: string): string | null {
  try {
    return (storage === "local" ? localStorage : sessionStorage).getItem(key);
  } catch {
    return null;
  }
}

function write(storage: "local" | "session", key: string, value: string | null): void {
  try {
    const target = storage === "local" ? localStorage : sessionStorage;
    if (value === null) target.removeItem(key);
    else target.setItem(key, value);
  } catch {
    // blocked or full: the value then lives in memory only
  }
}

/** The one-time code of a restore under way, for this tab only. */
export const storedSetupCode = {
  read: (): string | null => read("session", "confluxius.setup-code"),
  write: (code: string | null): void => write("session", "confluxius.setup-code", code || null),
};

export const storedToken = {
  read: (): string | null => read("session", "confluxius.token") ?? read("local", "confluxius.token"),
  write(token: string, remember: boolean): void {
    this.clear();
    write(remember ? "local" : "session", "confluxius.token", token);
  },
  clear(): void {
    write("session", "confluxius.token", null);
    write("local", "confluxius.token", null);
  },
};
