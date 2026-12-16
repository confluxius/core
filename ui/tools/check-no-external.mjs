// Fails when the built UI could load anything from outside: an absolute web address, an inline
// script, or a static style attribute (the content security policy blocks both inline forms).
import { readdirSync, readFileSync, statSync } from "node:fs";
import { join, extname } from "node:path";
import { fileURLToPath } from "node:url";

const dist = fileURLToPath(new URL("../../src/confluxius/web/ui_dist", import.meta.url));
const TEXT = new Set([".html", ".js", ".css", ".mjs", ".json", ".svg"]);
// Names that are text, never a request: XML namespaces and the link in a Vue error message.
// The one request outside: a feedback report, sent to the website only on the person's click
// (src/feedbackPost.ts; the content security policy allows this address and no other).
const ALLOWED = [
  "http://www.w3.org/",
  "https://vuejs.org/error-reference/",
  "https://www.confluxius.com/api/rueckmeldung.php",
];

function* files(dir) {
  for (const name of readdirSync(dir)) {
    const path = join(dir, name);
    if (statSync(path).isDirectory()) yield* files(path);
    else yield path;
  }
}

const problems = [];
let count = 0;
for (const path of files(dist)) {
  count += 1;
  if (!TEXT.has(extname(path))) continue;
  let text = readFileSync(path, "utf8");
  if (extname(path) === ".css") text = text.replace(/\/\*[\s\S]*?\*\//g, ""); // licence comments
  for (const match of text.matchAll(/https?:\/\/[^\s"'`)<>]+/g)) {
    if (!ALLOWED.some((prefix) => match[0].startsWith(prefix))) {
      problems.push(`${path}: external address ${match[0]}`);
    }
  }
  if (extname(path) === ".html") {
    for (const tag of text.matchAll(/<script\b([^>]*)>/gi)) {
      if (!/\bsrc=/.test(tag[1])) problems.push(`${path}: inline script`);
    }
    if (/\sstyle\s*=/i.test(text)) problems.push(`${path}: style attribute`);
  }
}
if (count === 0) problems.push(`${dist}: nothing built`);
if (problems.length) {
  console.error(problems.join("\n"));
  process.exit(1);
}
console.log(`ok: ${count} files without external references`);
