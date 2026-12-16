/** The text without `_` at its start and end; a loop instead of a regular expression that would
 * backtrack on a long run of `_`. */
export function trimUnderscores(text: string): string {
  let start = 0;
  let end = text.length;
  while (start < end && text[start] === "_") start += 1;
  while (end > start && text[end - 1] === "_") end -= 1;
  return text.slice(start, end);
}
