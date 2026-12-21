<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, ref, useTemplateRef, watch } from "vue";
import { HEADING_ID_PREFIX, HELP_PANEL_ID } from "../help/ids";
import { viewOf } from "../help/sections";
import type { HelpPage } from "../help/topics";
import { useHelp } from "../stores/help";
import { language, t } from "../text";

const help = useHelp();
const page = ref<HelpPage | null>(null);
const loading = ref(false);
const failed = ref(false);
const title = useTemplateRef<HTMLElement>("title");
const body = useTemplateRef<HTMLElement>("body");
const panel = useTemplateRef<HTMLElement>("panel");

/** The overlay layout of the CSS below (the same breakpoint): there the panel covers the page and is modal. */
const NARROW = "not (min-width: 901px)";
const narrow = ref(false);
let query: MediaQueryList | null = null;

function trackNarrow(): void {
  if (typeof window.matchMedia !== "function") return;
  query = window.matchMedia(NARROW);
  narrow.value = query.matches;
  query.addEventListener("change", onNarrowChange);
}

function onNarrowChange(event: MediaQueryListEvent): void {
  narrow.value = event.matches;
}

trackNarrow();

/** Focus goes to the title when the panel opens or the person is already in it, never when it only follows the page. */
async function takeFocus(opening: boolean): Promise<void> {
  const inside = panel.value?.contains(document.activeElement) ?? false;
  if (!opening && !inside) return;
  await nextTick();
  title.value?.focus({ preventScroll: true });
}

/** What of the loaded page the topic shows. */
const view = computed(() => (page.value && help.topic ? viewOf(page.value.html, help.topic) : null));

/** Scrolls the panel (never the page) so that the heading of the anchor is at its top. */
function scrollToAnchor(anchor: string | undefined): void {
  const box = panel.value;
  if (!box) return;
  const target = anchor ? [...(body.value?.querySelectorAll("[id]") ?? [])].find((el) => el.id === HEADING_ID_PREFIX + anchor) : undefined;
  box.scrollTop = target ? target.getBoundingClientRect().top - box.getBoundingClientRect().top + box.scrollTop : 0;
}

async function show(): Promise<void> {
  const topic = help.topic;
  if (topic === null) return;
  const loaded = await help.load(topic.page);
  if (help.topic !== topic) return;
  page.value = loaded;
  failed.value = loaded === null;
  loading.value = false;
  await nextTick();
  // only the whole page has a place to scroll to; sections and the intro start at the top
  scrollToAnchor(topic.whole ? topic.anchor : undefined);
}

watch(
  () => help.topic,
  (now, before) => {
    if (now === null) return;
    // asked before the load: the follow-up of a link inside the panel replaces the focused element
    const focusing = takeFocus(before == null);
    // nothing of the previous page stays while the next one loads
    page.value = null;
    failed.value = false;
    loading.value = true;
    void focusing.then(show);
  },
  { immediate: true },
);

/** A link of the manual to another page or section opens in the panel, not in the browser. */
function follow(event: MouseEvent): void {
  const target = event.target;
  if (!(target instanceof Element)) return;
  const link = target.closest("[data-help-page]");
  if (!(link instanceof HTMLElement) || !link.dataset.helpPage) return;
  event.preventDefault();
  help.open({ page: link.dataset.helpPage, anchor: link.dataset.helpAnchor });
}

function wholePage(): void {
  const topic = help.topic;
  if (topic) help.open({ ...topic, whole: true });
}

/** Back from the whole page: to the section(s) of the topic, or the contents when it had no anchor. */
function backToSections(): void {
  const topic = help.topic;
  if (topic) help.open({ page: topic.page, anchor: topic.anchor, also: topic.also });
}

const DIALOGS = '[role="dialog"], [role="alertdialog"], [role="menu"], [role="listbox"], dialog, [aria-modal="true"]';

/** Esc closes the panel from anywhere, unless another dialog or menu is the one being left. */
function onEscape(event: KeyboardEvent): void {
  if (event.key !== "Escape" || event.defaultPrevented || help.topic === null) return;
  const target = event.target;
  const other = target instanceof Element ? target.closest(DIALOGS) : null;
  if (other && other !== panel.value) return;
  help.close();
}

const FOCUSABLE = 'a[href], button:not([disabled]), input:not([disabled]), select:not([disabled]), textarea:not([disabled]), [tabindex]:not([tabindex="-1"])';

/** Modal (narrow): Tab and Shift+Tab run around inside the panel. */
function trapTab(event: KeyboardEvent): void {
  if (!narrow.value || event.key !== "Tab" || !panel.value) return;
  const items = [...panel.value.querySelectorAll<HTMLElement>(FOCUSABLE)];
  const first = items[0];
  const last = items.at(-1);
  if (!first || !last) return;
  const active = document.activeElement;
  const known = active instanceof HTMLElement && items.includes(active);
  if (event.shiftKey && (active === first || !known)) {
    event.preventDefault();
    last.focus();
  } else if (!event.shiftKey && (active === last || !known)) {
    event.preventDefault();
    first.focus();
  }
}

/** Modal (narrow): focus that lands behind the panel is brought back into it. */
function keepFocusInside(event: FocusEvent): void {
  const target = event.target;
  if (!narrow.value || !panel.value || !(target instanceof Node) || panel.value.contains(target)) return;
  title.value?.focus({ preventScroll: true });
}

function addListeners(): void {
  document.addEventListener("keydown", onEscape);
  document.addEventListener("focusin", keepFocusInside);
}

function removeListeners(): void {
  document.removeEventListener("keydown", onEscape);
  document.removeEventListener("focusin", keepFocusInside);
}

watch(
  () => help.topic !== null,
  (open) => {
    if (open) addListeners();
    else removeListeners();
  },
  { immediate: true },
);

onBeforeUnmount(() => {
  removeListeners();
  query?.removeEventListener("change", onNarrowChange);
});
</script>

<template>
  <aside
    v-if="help.topic !== null"
    :id="HELP_PANEL_ID"
    ref="panel"
    class="help-panel"
    :role="narrow ? 'dialog' : undefined"
    :aria-modal="narrow ? 'true' : undefined"
    aria-labelledby="help-title"
    data-test="help-panel"
    @keydown="trapTab"
  >
    <header class="head">
      <h2 id="help-title" ref="title" :class="{ crumb: view?.mode === 'sections' }" lang="de" tabindex="-1">{{ page?.title ?? t("help.button") }}</h2>
      <button class="btn small" type="button" data-test="help-close" @click="help.close()">{{ t("help.close") }}</button>
    </header>
    <p v-if="language !== 'de'" class="note" data-test="help-german-only">{{ t("help.german_only") }}</p>
    <p v-if="loading" class="note" data-test="help-loading" role="status">{{ t("help.loading") }}</p>
    <p v-else-if="failed" class="note" data-test="help-unavailable" role="status">{{ t("help.unavailable") }}</p>
    <div v-else-if="view && help.topic" @click="follow">
      <p v-if="view.mode === 'whole'" class="bar">
        <button v-if="help.topic.anchor" class="linklike" type="button" data-test="help-section-only" @click="backToSections">{{ t("help.section_only") }}</button>
        <button v-else class="linklike" type="button" data-test="help-to-contents" @click="backToSections">{{ t("help.contents") }}</button>
      </p>
      <!-- eslint-disable-next-line vue/no-v-html -- HTML built from our own docs at build time; the converter refuses raw HTML in them -->
      <div ref="body" class="content" lang="de" data-test="help-content" v-html="view.html" />
      <nav v-if="view.contents.length" class="more" :aria-label="t('help.contents')" data-test="help-contents">
        <h3>{{ t("help.contents") }}</h3>
        <ul>
          <li v-for="entry in view.contents" :key="entry.anchor">
            <a :href="'#' + entry.anchor" lang="de" :data-help-page="help.topic.page" :data-help-anchor="entry.anchor">{{ entry.label }}</a>
          </li>
        </ul>
      </nav>
      <nav v-if="view.links.length" class="more" :aria-label="t('help.see_also')" data-test="help-see-also">
        <h3>{{ t("help.see_also") }}</h3>
        <ul>
          <li v-for="link in view.links" :key="link.page + '#' + (link.anchor ?? '')">
            <a :href="'#' + (link.anchor ?? '')" lang="de" :data-help-page="link.page" :data-help-anchor="link.anchor">{{ link.label }}</a>
          </li>
        </ul>
      </nav>
      <p v-if="view.mode !== 'whole' && page" class="bar">
        <button class="linklike" type="button" data-test="help-whole" @click="wholePage">{{ t("help.whole_page", { title: page.title }) }}</button>
      </p>
    </div>
  </aside>
</template>

<style scoped>
.help-panel {
  position: fixed;
  inset: 0;
  z-index: 50;
  overflow-y: auto;
  padding: 16px 20px 28px;
  background: var(--surface);
  border-left: 1px solid var(--line);
}
.head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
}
.head h2 {
  margin: 0;
  font-size: 18px;
}
.head h2.crumb {
  font-size: 13px;
  font-weight: 500;
  color: var(--fg-dim);
}
.head h2:focus {
  outline: none;
}
.bar {
  margin: 10px 0;
}
.linklike {
  border: 0;
  background: none;
  padding: 0;
  font: inherit;
  color: var(--accent);
  text-decoration: underline;
  cursor: pointer;
}
.more h3 {
  font-size: 14px;
  margin: 16px 0 4px;
}
.more ul {
  margin: 0;
  padding-left: 20px;
}
.content :deep(img),
.content :deep(table),
.content :deep(pre) {
  max-width: 100%;
  overflow-x: auto;
}
@media (min-width: 901px) {
  .help-panel {
    position: sticky;
    inset: auto;
    top: 0;
    align-self: start;
    width: 420px;
    max-height: 100vh;
    z-index: auto;
    flex: none;
  }
}
</style>
