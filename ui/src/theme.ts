import { isOneOf } from "./guards";

const CHOICES = ["auto", "light", "dark"] as const;
export type ThemeChoice = (typeof CHOICES)[number];

const KEY = "confluxius.theme";

export function loadChoice(): ThemeChoice {
  try {
    const stored = localStorage.getItem(KEY);
    if (stored !== null && isOneOf(CHOICES, stored)) return stored;
  } catch {
    // storage not usable (private window, blocked site data)
  }
  return "auto";
}

export function saveChoice(choice: ThemeChoice): void {
  try {
    localStorage.setItem(KEY, choice);
  } catch {
    // the choice then only holds until the page is closed
  }
}

export function applyChoice(choice: ThemeChoice): void {
  const root = document.documentElement;
  if (choice === "auto") delete root.dataset.theme;
  else root.dataset.theme = choice;
}
