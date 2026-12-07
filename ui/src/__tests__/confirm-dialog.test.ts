import { mount } from "@vue/test-utils";
import { nextTick } from "vue";
import { afterEach, beforeEach, describe, expect, it } from "vitest";
import ConfirmDialog from "../components/ConfirmDialog.vue";
import { language } from "../text";

let wrapper: ReturnType<typeof open> | null = null;

function open() {
  return mount(ConfirmDialog, {
    props: { text: "Garagentor: Auslösen?", confirmLabel: "Auslösen" },
    attachTo: document.body,
  });
}

beforeEach(() => {
  language.value = "de";
});
afterEach(() => {
  wrapper?.unmount();
  wrapper = null;
});

describe("confirm dialog", () => {
  it("focuses cancel when it opens", async () => {
    wrapper = open();
    await nextTick();
    const cancel = wrapper.get("[data-test=confirm-cancel]").element;
    expect(document.activeElement).toBe(cancel);
    expect(cancel.textContent?.trim()).toBe("Abbrechen");
  });

  it("the focused button is cancel, so enter cancels and does not confirm", async () => {
    wrapper = open();
    await nextTick();
    // a browser clicks the focused button on enter
    (document.activeElement as HTMLElement).click();
    expect(wrapper.emitted("cancel")).toHaveLength(1);
    expect(wrapper.emitted("confirm")).toBeUndefined();
  });

  it("escape cancels", async () => {
    wrapper = open();
    await wrapper.get("[role=alertdialog]").trigger("keydown.esc");
    expect(wrapper.emitted("cancel")).toHaveLength(1);
    expect(wrapper.emitted("confirm")).toBeUndefined();
  });

  it("the action button confirms", async () => {
    wrapper = open();
    const confirm = wrapper.get("[data-test=confirm-ok]");
    expect(confirm.text()).toBe("Auslösen");
    await confirm.trigger("click");
    expect(wrapper.emitted("confirm")).toHaveLength(1);
    expect(wrapper.emitted("cancel")).toBeUndefined();
  });

  it("names the question for assistive technology", () => {
    wrapper = open();
    const dialog = wrapper.get("[role=alertdialog]");
    expect(dialog.attributes("aria-label")).toBe("Garagentor: Auslösen?");
    expect(dialog.text()).toContain("Garagentor: Auslösen?");
  });
});
