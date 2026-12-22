import { mkdirSync, mkdtempSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join, resolve } from "node:path";
import { afterEach, beforeEach, describe, expect, it } from "vitest";
import { HelpBuildError, buildHelp, headingSlugs } from "./helpPages";

describe("headingSlugs", () => {
  it("slugs like GitHub", () => {
    expect(
      headingSlugs("## Kostal-Geräte\n### MPP Solar / Voltronic (PI30)\n## Modbus-Geräte schreiben (Profilblock `write:`)"),
    ).toEqual(["kostal-geräte", "mpp-solar--voltronic-pi30", "modbus-geräte-schreiben-profilblock-write"]);
  });
  it("numbers repeated headings", () => {
    expect(headingSlugs("#### Anlegen\n#### Anlegen")).toEqual(["anlegen", "anlegen-1"]);
  });
  it("ignores headings in code blocks", () => {
    expect(headingSlugs("## A\n```yaml\n# confluxius.yaml\n```")).toEqual(["a"]);
  });
});

describe("buildHelp", () => {
  let dir = "";
  beforeEach(() => {
    dir = mkdtempSync(join(tmpdir(), "help-"));
    writeFileSync(join(dir, "b.md"), "# Seite B\n\n## Ziel\n\ntext\n");
  });
  afterEach(() => rmSync(dir, { recursive: true, force: true }));

  const withA = (markdown: string) => {
    writeFileSync(join(dir, "a.md"), `# Seite A\n\n${markdown}\n`);
    return buildHelp(dir);
  };

  it("collects titles and anchors", () => {
    const { index, pages } = withA("text");
    expect(index.pages["b"]).toEqual({ title: "Seite B", anchors: ["seite-b", "ziel"] });
    expect(pages["b"]?.html).toContain('<h2 id="hilfe-ziel">Ziel</h2>');
    expect(pages["b"]?.html).not.toContain('id="ziel"');
  });
  it("turns a link to another page into panel navigation", () => {
    const html = withA("[x](b.md#ziel)").pages["a"]?.html;
    expect(html).toContain('<a href="#ziel" data-help-page="b" data-help-anchor="ziel">x</a>');
  });
  it("omits the anchor for a link to a page top", () => {
    const html = withA("[x](b.md)").pages["a"]?.html;
    expect(html).toContain('data-help-page="b"');
    expect(html).not.toContain("data-help-anchor");
  });
  it("links inside a page", () => {
    const html = withA("## Lokal\n\n[x](#lokal)").pages["a"]?.html;
    expect(html).toContain('data-help-page="a" data-help-anchor="lokal"');
  });
  it("fails on a dead anchor", () => {
    expect(() => withA("[x](b.md#fehlt)")).toThrow(HelpBuildError);
    expect(() => withA("[x](b.md#fehlt)")).toThrow(/a\.md.*b\.md#fehlt/);
  });
  it("fails on a link to a missing page", () => {
    expect(() => withA("[x](c.md)")).toThrow(HelpBuildError);
  });
  it("keeps only the label of a link outside the manual", () => {
    const html = withA("[Status-API](../api/x.md)").pages["a"]?.html ?? "";
    expect(html).toContain("Status-API");
    expect(html).not.toContain("<a");
  });
  it("opens web links in a new tab", () => {
    const html = withA("[x](https://example.org/p)").pages["a"]?.html;
    expect(html).toContain('<a href="https://example.org/p" target="_blank" rel="noopener noreferrer">x</a>');
  });
  it("refuses raw HTML", () => {
    expect(() => withA("<div>x</div>")).toThrow(HelpBuildError);
    expect(() => withA("text <b>x</b>")).toThrow(HelpBuildError);
  });
  it("refuses images, named with the file", () => {
    expect(() => withA("![x](https://example.org/p.png)")).toThrow(/a\.md.*image/);
    expect(() => withA("![x](bild.png)")).toThrow(HelpBuildError);
  });
  it("ignores non-markdown files", () => {
    mkdirSync(join(dir, "sub"));
    writeFileSync(join(dir, "notes.txt"), "x");
    expect(Object.keys(withA("text").pages).sort((a, b) => a.localeCompare(b))).toEqual(["a", "b"]);
  });
});

it("builds the real manual", () => {
  const { index } = buildHelp(resolve(__dirname, "../../docs/admin"));
  expect(index.pages["oberflaeche"]?.anchors).toContain("stammdaten");
});
