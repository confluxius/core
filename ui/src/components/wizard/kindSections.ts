/** The cards of the first step of the wizard in their sections, narrowed by a search. */

export interface KindCard {
  id: string;
  name: string;
  description: string;
  /** The section the plugin names in its manifest; empty or unknown: "other". */
  category: string;
  /** What the search looks into besides name and description: the models of the profiles. */
  search: string;
}

export const SECTIONS = ["inverter", "meter", "switch", "service", "other"];

export interface KindSection<C extends KindCard = KindCard> {
  key: string;
  cards: C[];
}

const sectionOf = (card: KindCard): string => (SECTIONS.includes(card.category) ? card.category : "other");

function matches(card: KindCard, words: string[]): boolean {
  const text = `${card.name} ${card.description} ${card.search}`.toLowerCase();
  return words.every((word) => text.includes(word));
}

/** Every word of the query must occur; empty sections are left out. */
export function kindSections<C extends KindCard>(cards: C[], query: string, language: string): KindSection<C>[] {
  const words = query.toLowerCase().split(/\s+/).filter(Boolean);
  const found = cards.filter((card) => matches(card, words));
  return SECTIONS.map((key) => ({
    key,
    cards: found.filter((card) => sectionOf(card) === key).sort((a, b) => a.name.localeCompare(b.name, language)),
  })).filter((section) => section.cards.length > 0);
}
