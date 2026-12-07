import { describe, expect, it } from "vitest";
import page from "../../index.html?raw";
import icon from "../../public/favicon.svg?raw";

describe("the icon of the page", () => {
  it("is named by the page and comes from the own server", () => {
    expect(page).toContain('<link rel="icon" type="image/svg+xml" href="/favicon.svg" />');
    expect(icon).toContain("<svg");
    // the content security policy allows no inline style and no other server
    expect(icon).not.toMatch(/<script|style=|href=/);
  });
});
