// Build-time conversion of the manual (docs/admin/*.md) into help pages for the UI panel.
// The conversion is also the link checker: a link to a missing page or heading fails the build.
import { readdirSync, readFileSync } from "node:fs";
import { join, resolve, sep } from "node:path";
import GithubSlugger from "github-slugger";
import { Marked, type Token, type Tokens } from "marked";
import type { Plugin } from "vite";
import { HEADING_ID_PREFIX } from "../src/help/ids.ts";
import type { HelpIndex, HelpPage } from "../src/help/types.ts";

export type { HelpIndex, HelpPage };

export class HelpBuildError extends Error {}

interface Heading {
  depth: number;
  text: string;
  slug: string;
}

const PAGE_LINK = /^([\w-]+)\.md(?:#(.*))?$/;
const WEB_LINK = /^https?:\/\//i;

function escapeHtml(text: string): string {
  return text
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;");
}

function plainText(tokens: Token[] | undefined): string {
  return (tokens ?? [])
    .map((token) => {
      if ("tokens" in token && token.tokens) return plainText(token.tokens);
      return "text" in token && typeof token.text === "string" ? token.text : "";
    })
    .join("");
}

function collectHeadings(markdown: string): Heading[] {
  const slugger = new GithubSlugger();
  const headings: Heading[] = [];
  const marked = new Marked({ gfm: true });
  marked.walkTokens(marked.lexer(markdown), (token) => {
    if (token.type !== "heading") return;
    const text = plainText(token.tokens);
    headings.push({ depth: token.depth, text, slug: slugger.slug(text) });
  });
  return headings;
}

/** GitHub ids of all headings outside code blocks, in document order. */
export function headingSlugs(markdown: string): string[] {
  return collectHeadings(markdown).map((heading) => heading.slug);
}

function decodeAnchor(anchor: string): string {
  try {
    return decodeURIComponent(anchor);
  } catch {
    return anchor;
  }
}

function renderPage(file: string, markdown: string, anchors: Record<string, string[]>, self: string): string {
  const slugger = new GithubSlugger();
  const marked = new Marked({ gfm: true });

  const fail = (message: string): never => {
    throw new HelpBuildError(`${file}: ${message}`);
  };

  const pageLink = (page: string, anchor: string | undefined, label: string): string => {
    const known = anchors[page];
    const target = anchor === undefined ? undefined : decodeAnchor(anchor);
    if (known === undefined) return fail(`link to missing page "${page}.md"`);
    if (target !== undefined && target !== "" && !known.includes(target)) {
      return fail(`dead link ${page}.md#${target}`);
    }
    const anchorAttr = target ? ` data-help-anchor="${escapeHtml(target)}"` : "";
    return `<a href="#${escapeHtml(target ?? "")}" data-help-page="${page}"${anchorAttr}>${label}</a>`;
  };

  marked.use({
    renderer: {
      heading({ tokens, depth }: Tokens.Heading): string {
        const id = slugger.slug(plainText(tokens));
        return `<h${depth} id="${escapeHtml(HEADING_ID_PREFIX + id)}">${this.parser.parseInline(tokens)}</h${depth}>\n`;
      },
      link({ href, tokens }: Tokens.Link): string {
        const label = this.parser.parseInline(tokens);
        if (WEB_LINK.test(href)) {
          return `<a href="${escapeHtml(href)}" target="_blank" rel="noopener noreferrer">${label}</a>`;
        }
        if (href.startsWith("#")) return pageLink(self, href.slice(1), label);
        const match = PAGE_LINK.exec(href);
        return match?.[1] === undefined ? label : pageLink(match[1], match[2], label);
      },
      image({ href }: Tokens.Image): string {
        return fail(`images are not allowed (the help loads nothing): ${href}`);
      },
      html({ text }: Tokens.HTML | Tokens.Tag): string {
        // author notes (<!-- ... -->) are dropped; they are not content
        if (/^\s*<!--[\s\S]*-->\s*$/.test(text)) return "";
        return fail(`raw HTML is not allowed: ${text.trim().slice(0, 40)}`);
      },
    },
  });
  return marked.parse(markdown, { async: false });
}

/** Converts every `*.md` page of the manual; page name = file name without `.md`. */
export function buildHelp(docsDir: string): { index: HelpIndex; pages: Record<string, HelpPage> } {
  const sources: Record<string, string> = {};
  for (const file of readdirSync(docsDir).filter((name) => name.endsWith(".md")).sort()) {
    sources[file.slice(0, -3)] = readFileSync(join(docsDir, file), "utf8");
  }

  const index: HelpIndex = { pages: {} };
  const anchors: Record<string, string[]> = {};
  for (const [page, markdown] of Object.entries(sources)) {
    const headings = collectHeadings(markdown);
    const title = headings.find((heading) => heading.depth === 1)?.text;
    if (title === undefined) throw new HelpBuildError(`${page}.md: no "#" heading for the title`);
    anchors[page] = headings.map((heading) => heading.slug);
    index.pages[page] = { title, anchors: anchors[page] };
  }

  const pages: Record<string, HelpPage> = {};
  for (const [page, markdown] of Object.entries(sources)) {
    pages[page] = {
      title: index.pages[page]?.title ?? page,
      html: renderPage(`${page}.md`, markdown, anchors, page),
    };
  }
  return { index, pages };
}

function helpFiles(docsDir: string): Record<string, string> {
  const { index, pages } = buildHelp(docsDir);
  const files: Record<string, string> = { "hilfe/de/index.json": JSON.stringify(index) };
  for (const [page, content] of Object.entries(pages)) {
    files[`hilfe/de/${page}.json`] = JSON.stringify(content);
  }
  return files;
}

/** Emits the help JSON files into the bundle and serves them in the dev server. */
export function helpPlugin(docsDir: string): Plugin {
  return {
    name: "confluxius-help",
    generateBundle() {
      for (const [fileName, source] of Object.entries(helpFiles(docsDir))) {
        this.emitFile({ type: "asset", fileName, source });
      }
    },
    configureServer(server) {
      let cache: Record<string, string> | undefined;
      const invalidate = (file: string): void => {
        if (resolve(file).startsWith(resolve(docsDir) + sep)) cache = undefined;
      };
      server.watcher.add(docsDir);
      server.watcher.on("change", invalidate);
      server.watcher.on("add", invalidate);
      server.watcher.on("unlink", invalidate);
      server.middlewares.use((req, res, next) => {
        const path = (req.url ?? "").split("?")[0]?.replace(/^\//, "") ?? "";
        if (!path.startsWith("hilfe/de/")) {
          next();
          return;
        }
        try {
          cache ??= helpFiles(docsDir);
          const body = cache[path];
          if (body === undefined) {
            next();
            return;
          }
          res.setHeader("Content-Type", "application/json; charset=utf-8");
          res.end(body);
        } catch (error) {
          res.statusCode = 500;
          res.end(error instanceof Error ? error.message : String(error));
        }
      });
    },
  };
}
