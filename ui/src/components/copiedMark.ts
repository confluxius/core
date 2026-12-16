import { ref } from "vue";

const SHOWN_MS = 10_000;

/** The id copied last, over all lists: only that one says "copied", and not for ever. */
export const marked = ref<{ id: string; ok: boolean } | null>(null);
let timer: ReturnType<typeof setTimeout> | undefined;

export function mark(next: { id: string; ok: boolean } | null): void {
  clearTimeout(timer);
  marked.value = next;
  if (next) timer = setTimeout(() => (marked.value = null), SHOWN_MS);
}
