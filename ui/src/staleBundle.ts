/**
 * After an update the files of the old interface are gone. A page that was open before still
 * runs the old code and asks for them when it opens another page; that fails ("error loading
 * dynamically imported module") and the page stayed broken. Loading the page anew fetches the
 * new interface. Only once in a while, so a file that is really missing cannot loop.
 */
const KEY = "confluxius.reloaded-for-update";
const QUIET_MS = 10_000;

/** How the page is loaded anew; replaced in tests. */
export const reloader = { go: (url: string): void => window.location.assign(url) };

/** Whether an error says a part of the interface could not be loaded. */
export function isStaleChunk(error: unknown): boolean {
  const text = error instanceof Error ? error.message : String(error);
  return /dynamically imported module|importing a module script failed|unable to preload css/i.test(text);
}

/** Load `url` anew to get the current interface; false if that was just done. */
export function reloadForUpdate(url: string, storage: Storage = sessionStorage, now: number = Date.now()): boolean {
  const last = Number(storage.getItem(KEY) ?? 0);
  if (now - last < QUIET_MS) return false;
  storage.setItem(KEY, String(now));
  reloader.go(url);
  return true;
}
