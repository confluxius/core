import { defineStore } from "pinia";
import { ref } from "vue";
import type { HelpPage, HelpTopic } from "../help/topics";
import { isRecord } from "../guards";

function pageOf(value: unknown): HelpPage | null {
  if (!isRecord(value)) return null;
  const { title, html } = value;
  return typeof title === "string" && typeof html === "string" ? { title, html } : null;
}

/** The manual in the side panel: which section is open and the pages fetched so far. */
export const useHelp = defineStore("help", () => {
  /** The open section; the panel is open while it is set. */
  const topic = ref<HelpTopic | null>(null);
  /** A section the current view names itself (e.g. a wizard step); wins over the one of the route. */
  const context = ref<HelpTopic | null>(null);
  const pages = new Map<string, HelpPage>();

  function open(next: HelpTopic): void {
    topic.value = next;
  }

  function close(): void {
    topic.value = null;
  }

  function setContext(next: HelpTopic | null): void {
    context.value = next;
    // a device chosen while the manual is open: show its section (clearing the context leaves the panel)
    if (next && topic.value) topic.value = next;
  }

  /** A page of the manual; null when it cannot be had (old build, platform restarting, odd answer). */
  async function load(page: string): Promise<HelpPage | null> {
    const known = pages.get(page);
    if (known) return known;
    try {
      const response = await fetch(`/hilfe/de/${encodeURIComponent(page)}.json`);
      if (!response.ok) return null;
      const found = pageOf(await response.json());
      if (found) pages.set(page, found);
      return found;
    } catch {
      return null;
    }
  }

  return { topic, context, open, close, setContext, load };
});
