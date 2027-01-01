import { onBeforeUnmount, onMounted } from "vue";

/** A colour of the page as the drawing library needs it. */
export const token = (name: string): string => getComputedStyle(document.documentElement).getPropertyValue(name).trim();

/** A value between two gaps has no line to be seen in: it gets a dot. */
export function lonelyDots(values: (number | null)[]): number[] {
  return values.map((value, i) => (value !== null && (values[i - 1] ?? null) === null && (values[i + 1] ?? null) === null ? 2 : 0));
}

export function tooltipColours() {
  return {
    backgroundColor: token("--surface"),
    titleColor: token("--fg"),
    bodyColor: token("--fg"),
    borderColor: token("--line"),
    borderWidth: 1,
    boxPadding: 4,
  };
}

/** Draws when the page is there and again when its colours change. */
export function useRedraw(draw: () => void): void {
  const scheme = window.matchMedia?.("(prefers-color-scheme: dark)");
  const themed = new MutationObserver(draw);
  onMounted(() => {
    draw();
    themed.observe(document.documentElement, { attributes: true, attributeFilter: ["data-theme"] });
    scheme?.addEventListener("change", draw);
  });
  onBeforeUnmount(() => {
    themed.disconnect();
    scheme?.removeEventListener("change", draw);
  });
}
