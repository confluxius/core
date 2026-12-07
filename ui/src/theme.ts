export type ThemeChoice = "auto" | "light" | "dark";

const KEY = "confluxius.theme";
const CHOICES: readonly string[] = ["auto", "light", "dark"];

export function loadChoice(): ThemeChoice {
  try {
    const stored = localStorage.getItem(KEY);
    if (stored !== null && CHOICES.includes(stored)) return stored as ThemeChoice;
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
  if (choice === "auto") root.removeAttribute("data-theme");
  else root.setAttribute("data-theme", choice);
}
