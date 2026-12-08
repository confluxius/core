import { describe, expect, it } from "vitest";
// The node types are not installed; vitest runs in node and has the module.
// @ts-expect-error no type declarations for node:fs
import { readFileSync } from "node:fs";

const read = (path: string): string => readFileSync(`src/${path}`, "utf-8") as string;

describe("shared layout rules", () => {
  it("base.css carries the spacing of stacks, button rows, tables and fieldsets", () => {
    const base = read("styles/base.css");
    expect(base).toMatch(/^\.form-stack\s*\{/m);
    expect(base).toMatch(/^\.btn-row\s*\{/m);
    expect(base).toMatch(/^\.table\s*\{/m);
    expect(base).toMatch(/^fieldset\.group > \* \+ \*\s*\{/m);
  });

  it("the spacing rule applies to groups only, not to every fieldset", () => {
    const base = read("styles/base.css");
    expect(base).not.toMatch(/^fieldset > \* \+ \*/m);
  });

  it("every framed group of the pages carries the class that gives it room", () => {
    const files = [
      "components/PasswordChange.vue",
      "components/UserAdmin.vue",
      "components/TokenAdmin.vue",
      "components/CommandLog.vue",
      "views/DevicesView.vue",
      "views/AutomationsView.vue",
      "views/ExportsView.vue",
      "views/ExportTargetView.vue",
      "views/ComputedEditorView.vue",
      "views/LogView.vue",
      "views/AutomationEditorView.vue",
    ];
    for (const file of files) {
      const source = read(file);
      const tags = source.match(/<fieldset\b[^\r\n]*>/g) ?? [];
      expect(tags.length, file).toBeGreaterThan(0);
      for (const tag of tags) expect(tag, `${file}: ${tag}`).toMatch(/class="[^"]*\bgroup\b/);
    }
  });

  it("the account components keep no copy of them", () => {
    for (const file of ["PasswordChange", "UserAdmin", "TokenAdmin"]) {
      const style = read(`components/${file}.vue`).split("<style scoped>")[1] ?? "";
      expect(style, file).not.toMatch(/^\.(form-stack|stack|table|btn-row)\b/m);
      expect(style, file).not.toMatch(/^fieldset(\.group)? > \* \+ \*/m);
    }
  });
});

describe("links", () => {
  it("take the theme's accent instead of the blue of the reboot stylesheet", () => {
    expect(read("styles/base.css")).toMatch(/^a\s*\{\s*color:\s*var\(--accent\);/m);
  });
});

describe("links styled as buttons", () => {
  it("have the text colour of a button", () => {
    expect(read("styles/base.css")).toMatch(/^a\.btn\s*\{\s*color:\s*var\(--fg\);/m);
  });
});

describe("links styled as buttons, underline", () => {
  it("are not underlined", () => {
    expect(read("styles/base.css")).toMatch(/^a\.btn\s*\{[^}]*text-decoration:\s*none;/m);
  });
});

describe("links, underline", () => {
  it("every link is underlined only under the pointer", () => {
    const base = read("styles/base.css");
    expect(base).toMatch(/^a\s*\{[^}]*text-decoration:\s*none;/m);
    expect(base).toMatch(/^a:hover\s*\{\s*text-decoration:\s*underline;/m);
  });
});
