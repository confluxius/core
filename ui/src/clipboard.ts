/** Puts a text into the clipboard; false: nothing was copied.
 *
 * The page also runs over plain HTTP, where the browser offers no clipboard interface; then the
 * older way is used: select the text in a field nobody sees and let the browser copy it. */
export async function copyText(text: string): Promise<boolean> {
  try {
    if (navigator.clipboard) {
      await navigator.clipboard.writeText(text);
      return true;
    }
  } catch {
    // refused: the older way may still work
  }
  return copyBySelection(text);
}

function copyBySelection(text: string): boolean {
  const active = document.activeElement;
  const before = active instanceof HTMLElement ? active : null;
  const area = document.createElement("textarea");
  area.value = text;
  area.className = "offscreen";
  area.readOnly = true;
  document.body.appendChild(area);
  try {
    area.focus();
    area.select();
    area.setSelectionRange(0, text.length); // iOS selects nothing in a read-only field without it
    return document.execCommand("copy") === true;
  } catch {
    return false;
  } finally {
    area.remove();
    before?.focus();
  }
}
