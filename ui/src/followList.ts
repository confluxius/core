import { computed, nextTick, ref, watch, type ComputedRef, type Ref } from "vue";

export interface FollowList {
  /** How many new entries arrived below while the list was scrolled up. */
  pending: ComputedRef<number>;
  onScroll: () => void;
  /** Back to the end, following again. */
  jump: () => void;
}

/** A list with the newest entry at the bottom that follows new entries like a terminal: at the
 * bottom it scrolls down with them, scrolled up it stays and counts them. `keys` are the rising
 * numbers of the entries in their order; a change of `restart` (the list was replaced) starts over
 * at the end. */
export function useFollowList(
  list: Ref<HTMLElement | null>,
  keys: () => readonly number[],
  restart: () => unknown = () => 0,
): FollowList {
  const follow = ref(true);
  const seen = ref(0);

  const last = (): number => keys().at(-1) ?? seen.value;
  const pending = computed(() => (follow.value ? 0 : keys().filter((key) => key > seen.value).length));

  function scrollDown(): void {
    if (list.value) list.value.scrollTop = list.value.scrollHeight;
    void nextTick(() => {
      if (list.value) list.value.scrollTop = list.value.scrollHeight;
    });
  }

  function onScroll(): void {
    const el = list.value;
    if (!el) return;
    follow.value = el.scrollTop + el.clientHeight >= el.scrollHeight - 8;
    if (follow.value) seen.value = last();
  }

  function jump(): void {
    follow.value = true;
    seen.value = last();
    scrollDown();
  }

  watch(restart, jump, { flush: "post" });
  watch(
    keys,
    () => {
      if (!follow.value) return;
      seen.value = last();
      scrollDown();
    },
    { flush: "post" },
  );

  return { pending, onScroll, jump };
}
