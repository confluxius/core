// The check of the help files (ui_dist/hilfe/*.json): only markup is looked at, not text. The
// files are JSON; every string (values and keys) is parsed as an HTML fragment by jsdom (parse5,
// the WHATWG parser), so the check sees the elements and attributes a browser would create.
// Text that merely looks like a tag (&lt;img&gt;) is text there and passes.
import { JSDOM } from "jsdom";

const FORBIDDEN_TAGS = new Set([
  "img", "script", "iframe", "object", "embed", "link", "svg", "video", "audio", "source",
  "picture", "form", "base", "meta", "style",
]);
const FORBIDDEN_ATTRIBUTES = new Set(["style", "src", "srcset", "background", "poster"]);

/** style/src/srcset/background/poster load or style something; on... are event handlers. */
function forbiddenAttribute(name) {
  const lower = name.toLowerCase();
  return FORBIDDEN_ATTRIBUTES.has(lower) || lower.startsWith("on");
}

function* elements(root) {
  for (const element of root.querySelectorAll("*")) {
    yield element;
    if (element.localName === "template") yield* elements(element.content);
  }
}

function elementProblems(element) {
  const name = element.localName.toLowerCase();
  const problems = FORBIDDEN_TAGS.has(name) ? [`not allowed in help content: <${name}`] : [];
  for (const attribute of element.attributes) {
    if (forbiddenAttribute(attribute.name)) {
      problems.push(`not allowed in help content: ${attribute.name}= in <${name}`);
    }
  }
  return problems;
}

function* strings(value) {
  if (typeof value === "string") yield value;
  else if (Array.isArray(value)) for (const item of value) yield* strings(item);
  else if (value && typeof value === "object") {
    for (const [key, item] of Object.entries(value)) {
      yield key;
      yield* strings(item);
    }
  }
}

/** Problems found in the text of one help JSON file (empty: fine). */
export function helpProblems(text) {
  let parsed;
  try {
    parsed = JSON.parse(text);
  } catch {
    return ["not valid JSON"];
  }
  const { window } = new JSDOM("");
  const template = window.document.createElement("template");
  const problems = [];
  for (const value of strings(parsed)) {
    template.innerHTML = value;
    for (const element of elements(template.content)) problems.push(...elementProblems(element));
  }
  window.close();
  return problems;
}
