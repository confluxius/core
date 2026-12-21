import { describe, expect, it } from "vitest";
import { contentsOf, introOf, linksOf, parseFragment, sectionOf, toHtml, viewOf } from "../help/sections";

const HTML = [
  '<h1 id="hilfe-seite">Seite</h1>',
  "<p>Einleitung</p>",
  '<h2 id="hilfe-eins">Eins</h2>',
  "<p>erstens</p>",
  '<h3 id="hilfe-eins-a">Eins A</h3>',
  '<p>a <a href="#zwei" data-help-page="p" data-help-anchor="zwei">zu Zwei</a></p>',
  '<h4 id="hilfe-tief">Tief</h4>',
  "<p>tief</p>",
  '<h2 id="hilfe-zwei">Zwei</h2>',
  '<p>zweitens <a href="#x" data-help-page="q">Seite Q</a></p>',
  '<h3 id="hilfe-zwei-a">Zwei A</h3>',
  "<p>zwei a</p>",
  '<h2 id="hilfe-drei">Drei</h2>',
  "<p>drittens</p>",
].join("\n");

function texts(nodes: readonly Element[]): string[] {
  return nodes.map((node) => node.textContent ?? "");
}

describe("sectionOf", () => {
  const root = parseFragment(HTML);

  it("takes the heading and all siblings up to the next heading of the same level", () => {
    expect(texts(sectionOf(root, "eins") ?? [])).toEqual(["Eins", "erstens", "Eins A", "a zu Zwei", "Tief", "tief"]);
  });

  it("includes subsections, and stops a subsection at the next of its own level or higher", () => {
    expect(texts(sectionOf(root, "eins-a") ?? [])).toEqual(["Eins A", "a zu Zwei", "Tief", "tief"]);
    expect(texts(sectionOf(root, "tief") ?? [])).toEqual(["Tief", "tief"]);
  });

  it("runs to the end of the page for the last section", () => {
    expect(texts(sectionOf(root, "drei") ?? [])).toEqual(["Drei", "drittens"]);
  });

  it("a level 1 heading holds the whole page", () => {
    expect(sectionOf(root, "seite")?.length).toBe(14);
  });

  it("is null for an anchor that is missing, or an id that is not a heading", () => {
    expect(sectionOf(root, "gibts-nicht")).toBeNull();
    const odd = parseFragment('<h2 id="hilfe-a">A</h2><p id="hilfe-b">B</p>');
    expect(sectionOf(odd, "b")).toBeNull();
  });
});

describe("introOf and contentsOf", () => {
  const root = parseFragment(HTML);

  it("the intro is what stands before the first h2, without the h1", () => {
    expect(texts(introOf(root))).toEqual(["Einleitung"]);
  });

  it("a page without an h2 is all intro", () => {
    const flat = parseFragment('<h1 id="hilfe-t">T</h1><p>a</p><h3 id="hilfe-u">U</h3><p>b</p>');
    expect(texts(introOf(flat))).toEqual(["a", "U", "b"]);
    expect(contentsOf(flat)).toEqual([]);
  });

  it("the contents are the h2 headings, in order, with the anchor without the prefix", () => {
    expect(contentsOf(root)).toEqual([
      { anchor: "eins", label: "Eins" },
      { anchor: "zwei", label: "Zwei" },
      { anchor: "drei", label: "Drei" },
    ]);
  });
});

describe("linksOf", () => {
  const root = parseFragment(HTML);

  it("lists the manual links of the nodes, deduplicated by target", () => {
    const twice = parseFragment(
      '<p><a data-help-page="p" data-help-anchor="x">X</a> <a data-help-page="p" data-help-anchor="x">X noch</a> <a data-help-page="p">Top</a></p>',
    );
    expect(linksOf([...twice.children])).toEqual([
      { page: "p", anchor: "x", label: "X" },
      { page: "p", label: "Top" },
    ]);
  });

  it("leaves out links to a section that is shown itself (a heading of the nodes on the same page)", () => {
    const nodes = sectionOf(root, "eins") ?? [];
    expect(linksOf(nodes, "p")).toEqual([{ page: "p", anchor: "zwei", label: "zu Zwei" }]);
    expect(linksOf(nodes, "other")).toEqual([{ page: "p", anchor: "zwei", label: "zu Zwei" }]);
  });

  it("a link to an own subsection on the same page is dropped", () => {
    const own = parseFragment(
      '<h2 id="hilfe-a">A</h2><h3 id="hilfe-b">B</h3><p><a data-help-page="p" data-help-anchor="b">B</a><a data-help-page="p" data-help-anchor="c">C</a></p>',
    );
    expect(linksOf([...own.children], "p")).toEqual([{ page: "p", anchor: "c", label: "C" }]);
  });
});

describe("toHtml", () => {
  it("serialises nodes", () => {
    expect(toHtml([...parseFragment("<p>a</p><p>b</p>").children])).toBe("<p>a</p><p>b</p>");
  });
});

describe("viewOf", () => {
  it("shows an `also` section once when it is a subsection of one already shown", () => {
    const view = viewOf(HTML, { page: "p", anchor: "eins", also: ["eins-a", "drei", "tief", "drei"] });
    expect(view.html.match(/id="hilfe-eins-a"/g)).toHaveLength(1);
    expect(view.html.match(/id="hilfe-tief"/g)).toHaveLength(1);
    expect(view.html.match(/id="hilfe-drei"/g)).toHaveLength(1);
    expect(view.html.indexOf("hilfe-drei")).toBeGreaterThan(view.html.indexOf("hilfe-tief"));
  });
});
