/** What a form field says in an event, without trusting the target to be one. */
type Field = HTMLInputElement | HTMLSelectElement | HTMLTextAreaElement;

function fieldOf(event: Event): Field | null {
  const target = event.target;
  const isField =
    target instanceof HTMLInputElement || target instanceof HTMLSelectElement || target instanceof HTMLTextAreaElement;
  return isField ? target : null;
}

/** The text of the field; empty when the event did not come from one. */
export function fieldValue(event: Event): string {
  return fieldOf(event)?.value ?? "";
}

/** Whether the box of the event is ticked; false when it did not come from a checkbox. */
export function checkedOf(event: Event): boolean {
  const target = event.target;
  return target instanceof HTMLInputElement && target.checked;
}

/** Sets the text of the field of the event back. */
export function setValueOf(event: Event, value: string): void {
  const field = fieldOf(event);
  if (field) field.value = value;
}

/** Whether the details element of a toggle event is open now. */
export function openOf(event: Event): boolean {
  const target = event.target;
  return target instanceof HTMLDetailsElement && target.open;
}

/** Enter in a text field does not send the form around it. */
export function stayInField(event: Event): void {
  if (event.target instanceof HTMLInputElement) event.preventDefault();
}
