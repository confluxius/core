import { describe, expect, it } from "vitest";
import { helpProblems } from "../tools/helpCheck.mjs";

// The text is the JSON as written to disk: quotes are \" and a newline is the two characters \n.
describe("help content check", () => {
  it.each([
    ["a > inside a quoted value, then style", String.raw`{"html":"<a href=\"x>y\" style=\"color:red\">t</a>"}`],
    ["a JSON newline before style", String.raw`{"html":"<a\nstyle=\"color:red\">t</a>"}`],
    ["a JSON tab before src", String.raw`{"html":"<a\tsrc=\"x\">t</a>"}`],
    ["srcset in a tag", String.raw`{"html":"<a srcset=\"x\">t</a>"}`],
    ["single quotes with a >", String.raw`{"html":"<a title='x>y' style='a'>t</a>"}`],
    ["img", String.raw`{"html":"<img alt=\"x\">"}`],
    ["svg", String.raw`{"html":"<svg></svg>"}`],
    ["form", String.raw`{"html":"<form></form>"}`],
    ["a JSON \\u000a before style", String.raw`{"html":"<a\u000astyle=a>t</a>"}`],
    ["a JSON \\u0020 before style", String.raw`{"html":"<a\u0020style=a>t</a>"}`],
    ["a form feed before style", String.raw`{"html":"<a\fstyle=a>t</a>"}`],
    ["a slash before style", String.raw`{"html":"<a/style=a>t</a>"}`],
    ["no space after a closing quote", String.raw`{"html":"<a href=\"x\"style=\"a\">t</a>"}`],
    ["an apostrophe in an unquoted value, then img", String.raw`{"html":"<a title=it's> <img src=x> 'z"}`],
    ["a quote inside an unquoted value, then img", String.raw`{"html":"<a title=x\"y> <img src=x> \"z"}`],
    ["an apostrophe as attribute name part, then style", String.raw`{"html":"<a it's style=a>"}`],
    ["a forbidden tag in a key", String.raw`{"<img src=x>":"t"}`],
    ["= inside an unquoted value, then a double quote", String.raw`{"html":"<a title=x=\" style=a> \""}`],
    ["= inside an unquoted value, then a single quote", String.raw`{"html":"<a title=x=' style=a> '"}`],
    ["a quote-looking unquoted value, then a real attribute", String.raw`{"html":"<a title=x=' a='>' style=a>"}`],
    ["a quote inside an unquoted value", String.raw`{"html":"<a title=x\"y style=a>"}`],
    ["style after a quoted value without space", String.raw`{"html":"<a href=\"x\"style=\"a\">"}`],
    ["background on a table", String.raw`{"html":"<table background=x></table>"}`],
    ["poster", String.raw`{"html":"<a poster=x>t</a>"}`],
    ["an event handler", String.raw`{"html":"<a onclick=x>t</a>"}`],
    ["an upper-case event handler", String.raw`{"html":"<p ONMOUSEOVER=x>t</p>"}`],
    ["an upper-case attribute name", String.raw`{"html":"<a STYLE=a>"}`],
  ])("flags %s", (_name, text) => {
    expect(helpProblems(text)).not.toEqual([]);
  });

  it("scans in linear time", () => {
    for (const html of ["<a " + String.raw`\"x`.repeat(5000), "<a ".repeat(20000)]) {
      const started = performance.now();
      helpProblems(JSON.stringify({ html }));
      expect(performance.now() - started).toBeLessThan(200);
    }
  });

  it("reports text that is not JSON", () => {
    expect(helpProblems("<a")).toEqual(["not valid JSON"]);
  });

  it.each([
    ["style= as plain text", String.raw`{"html":"<p>use style=a here</p>"}`],
    ["style= in an escaped code sample", String.raw`{"html":"<pre><code>&lt;div style=a&gt;</code></pre>"}`],
    ["an href with an external address", String.raw`{"html":"<a href=\"https://ntfy.sh\" target=\"_blank\">x</a>"}`],
    ["style= glued to an unquoted value (one value in HTML)", String.raw`{"html":"<a b=c/style=a>t</a>"}`],
    ["data-style as a name", String.raw`{"html":"<a data-style=a>t</a>"}`],
    ["a stray closing tag (the parser drops it)", String.raw`{"html":"</form>"}`],
    ["a tag cut off at the end (the parser drops it)", String.raw`{"html":"<a style=a"}`],
    ["data-on as a name", String.raw`{"html":"<a data-on=x>t</a>"}`],
    ["href and rel", String.raw`{"html":"<a href=\"x\" rel=\"noopener\">t</a>"}`],
    ["an address as text", String.raw`{"html":"<p>http://127.0.0.1:8470/api/v1/health</p>"}`],
  ])("passes %s", (_name, text) => {
    expect(helpProblems(text)).toEqual([]);
  });
});
