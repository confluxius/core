/** Slicing of a rendered manual page (flat sibling elements, see build/helpPages.ts) into sections. */
import { HEADING_ID_PREFIX } from "./ids";
import type { HelpTopic } from "./topics";

/** A link of the manual found inside shown content. */
export interface ManualLink {
  page: string;
  anchor?: string;
  label: string;
}

/** An entry of the contents list: a section of level 2. */
export interface ContentsEntry {
  anchor: string;
  label: string;
}

const HEADING = /^H([1-6])$/;

/** The page as a DOM fragment (nothing of it is attached to the document or runs). */
export function parseFragment(html: string): DocumentFragment {
  const template = document.createElement("template");
  template.innerHTML = html;
  return template.content;
}

/** 1..6 for a heading element, 0 for anything else. */
function levelOf(element: Element): number {
  const match = HEADING.exec(element.tagName);
  return match?.[1] === undefined ? 0 : Number(match[1]);
}

function anchorOf(element: Element): string {
  return element.id.startsWith(HEADING_ID_PREFIX) ? element.id.slice(HEADING_ID_PREFIX.length) : "";
}

/** The heading and everything after it up to the next heading of the same or a higher level; null if there is no such heading. */
export function sectionOf(root: ParentNode, anchor: string): Element[] | null {
  const all = [...root.children];
  const start = all.findIndex((element) => levelOf(element) > 0 && element.id === HEADING_ID_PREFIX + anchor);
  const heading = all[start];
  if (heading === undefined) return null;
  const level = levelOf(heading);
  const rest = all.slice(start + 1);
  const end = rest.findIndex((element) => {
    const other = levelOf(element);
    return other > 0 && other <= level;
  });
  return [heading, ...(end < 0 ? rest : rest.slice(0, end))];
}

/** What stands before the first h2 (without the h1: the panel shows the title itself). */
export function introOf(root: ParentNode): Element[] {
  const all = [...root.children];
  const first = all.findIndex((element) => levelOf(element) === 2);
  return (first < 0 ? all : all.slice(0, first)).filter((element) => levelOf(element) !== 1);
}

/** The h2 headings of the page in order. */
export function contentsOf(root: ParentNode): ContentsEntry[] {
  return [...root.children]
    .filter((element) => levelOf(element) === 2)
    .map((element) => ({ anchor: anchorOf(element), label: element.textContent ?? "" }));
}

/**
 * The distinct links of the manual in the nodes, in order. Links to a heading that is among the nodes (on
 * `page`, the page they come from) are left out: that is shown anyway.
 */
export function linksOf(nodes: readonly Element[], page = ""): ManualLink[] {
  const shown = new Set(nodes.filter((node) => levelOf(node) > 0).map(anchorOf));
  const seen = new Set<string>();
  const links: ManualLink[] = [];
  for (const link of nodes.flatMap((node) => [...node.querySelectorAll<HTMLElement>("[data-help-page]")])) {
    const target = link.dataset.helpPage;
    if (!target) continue;
    const anchor = link.dataset.helpAnchor || undefined;
    const key = `${target}#${anchor ?? ""}`;
    if (seen.has(key) || (target === page && anchor !== undefined && shown.has(anchor))) continue;
    seen.add(key);
    links.push(anchor === undefined ? { page: target, label: link.textContent ?? "" } : { page: target, anchor, label: link.textContent ?? "" });
  }
  return links;
}

/** The markup of the nodes. */
export function toHtml(nodes: readonly Element[]): string {
  return nodes.map((node) => node.outerHTML).join("");
}

/** At most this many links under „Siehe auch“. */
export const MAX_SEE_ALSO = 6;

/** What the panel shows of a page: the sections of a topic, the intro with the contents, or all of it. */
export interface PanelView {
  mode: "sections" | "intro" | "whole";
  html: string;
  /** „Siehe auch“ (sections only). */
  links: ManualLink[];
  /** The h2 headings (intro only). */
  contents: ContentsEntry[];
}

/** The sections named by the topic, the main one first; null when the main one is not on the page. */
function topicSections(root: ParentNode, topic: HelpTopic): Element[] | null {
  const main = topic.anchor === undefined ? null : sectionOf(root, topic.anchor);
  if (main === null) return null;
  const nodes = [...main];
  for (const anchor of topic.also ?? []) {
    const section = sectionOf(root, anchor);
    // a section whose heading is already shown (itself, or as a subsection) is not shown twice
    if (section?.[0] && !nodes.includes(section[0])) nodes.push(...section);
  }
  return nodes;
}

/** The view of a page (its HTML) for a topic; an anchor the page does not have gives the intro, never nothing. */
export function viewOf(html: string, topic: HelpTopic): PanelView {
  if (topic.whole) return { mode: "whole", html, links: [], contents: [] };
  const root = parseFragment(html);
  const nodes = topicSections(root, topic);
  if (nodes !== null) {
    return { mode: "sections", html: toHtml(nodes), links: linksOf(nodes, topic.page).slice(0, MAX_SEE_ALSO), contents: [] };
  }
  return { mode: "intro", html: toHtml(introOf(root)), links: [], contents: contentsOf(root) };
}
