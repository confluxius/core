import { flushPromises, mount } from "@vue/test-utils";
import { createPinia, setActivePinia } from "pinia";
import { beforeEach, describe, expect, it } from "vitest";
import HelpLink from "../components/HelpLink.vue";
import { useHelp } from "../stores/help";

const A = { page: "geraet-einrichten", anchor: "shelly" };
const B = { page: "geraet-einrichten", anchor: "tasmota" };

beforeEach(() => setActivePinia(createPinia()));

describe("the help store context", () => {
  it("re-opens an open panel on a new context", () => {
    const help = useHelp();
    help.open({ page: "oberflaeche" });
    help.setContext(A);
    expect(help.topic).toEqual(A);
  });

  it("leaves a closed panel closed", () => {
    const help = useHelp();
    help.setContext(A);
    expect(help.topic).toBeNull();
    expect(help.context).toEqual(A);
  });

  it("does not touch an open panel when the context is cleared", () => {
    const help = useHelp();
    help.setContext(A);
    help.open(B);
    help.setContext(null);
    expect(help.topic).toEqual(B);
    expect(help.context).toBeNull();
  });
});

describe("HelpLink", () => {
  it("opens its topic", async () => {
    const help = useHelp();
    const wrapper = mount(HelpLink, { props: { topic: A } });
    await wrapper.get("[data-test=help-more]").trigger("click");
    await flushPromises();
    expect(help.topic).toEqual(A);
  });
});
