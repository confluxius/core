import { readdirSync, existsSync } from "node:fs";
import { resolve } from "node:path";
import { describe, expect, it } from "vitest";
import { createMemoryHistory } from "vue-router";
import { buildHelp, type HelpIndex } from "../../build/helpPages";
import { FIELD_HELP, NO_PLUGIN_HELP, PLUGIN_HELP, ROUTE_HELP, topicOfRoute, type HelpTopic } from "../help/topics";
import { createAppRouter } from "../router";

/** Routes outside the shell have no help button. */
const OUTSIDE_SHELL = new Set(["login", "setup"]);

/** Topics whose page, anchor or one of the `also` anchors is not in the manual. */
function deadTopics(index: HelpIndex, topics: [string, HelpTopic][]): string[] {
  return topics.flatMap(([name, { page, anchor, also }]) => {
    const found = index.pages[page];
    if (!found) return [`${name}: ${page}`];
    return [anchor, ...(also ?? [])].flatMap((a) => (a && !found.anchors.includes(a) ? [`${name}: ${page}#${a}`] : []));
  });
}

describe("the help map", () => {
  it("every route inside the shell has a topic", () => {
    const names = createAppRouter(createMemoryHistory())
      .getRoutes()
      .map((r) => r.name)
      .filter((n): n is string => typeof n === "string" && !OUTSIDE_SHELL.has(n));
    expect(names.length).toBeGreaterThan(10);
    expect(names.filter((n) => !(n in ROUTE_HELP))).toEqual([]);
  });

  it("every topic exists in the manual", () => {
    const { index } = buildHelp(resolve(__dirname, "../../../docs/admin"));
    expect(deadTopics(index, Object.entries(ROUTE_HELP))).toEqual([]);
  });

  it("every route opens at a section, except the page-level ones listed here", () => {
    // add-device: the wizard is described in the intro of its page (the sections are device lists), so it opens the intro and contents
    const PAGE_LEVEL = ["add-device"];
    const without = Object.entries(ROUTE_HELP).filter(([, topic]) => !topic.anchor).map(([name]) => name);
    expect(without).toEqual(PAGE_LEVEL);
  });

  it("the account help also shows the security section", () => {
    expect(ROUTE_HELP["account"]?.also).toEqual(["sicherheit"]);
  });

  it("every topic of a single field exists in the manual", () => {
    const { index } = buildHelp(resolve(__dirname, "../../../docs/admin"));
    expect(deadTopics(index, Object.entries(FIELD_HELP))).toEqual([]);
  });

  it("the help of the master data also shows the section on theme and language", () => {
    expect(ROUTE_HELP["master"]?.also).toEqual(["hell-dunkel-sprache"]);
    expect(FIELD_HELP.master).toEqual(ROUTE_HELP["master"]);
  });

  const INTEGRATIONS = resolve(__dirname, "../../../src/confluxius/integrations");
  const bundled = readdirSync(INTEGRATIONS).filter((d) => existsSync(resolve(INTEGRATIONS, d, "manifest.yaml")));

  it("every bundled plugin is mapped or listed as without help", () => {
    expect(bundled.length).toBeGreaterThan(30);
    expect(bundled.filter((id) => !(id in PLUGIN_HELP) && !NO_PLUGIN_HELP.has(id))).toEqual([]);
    expect(Object.keys(PLUGIN_HELP).filter((id) => NO_PLUGIN_HELP.has(id))).toEqual([]);
    expect([...Object.keys(PLUGIN_HELP), ...NO_PLUGIN_HELP].filter((id) => !bundled.includes(id))).toEqual([]);
  });

  it("every plugin topic exists in the manual", () => {
    const { index } = buildHelp(resolve(__dirname, "../../../docs/admin"));
    expect(deadTopics(index, Object.entries(PLUGIN_HELP))).toEqual([]);
  });

  it("finds the topic of a route name, and none for a missing or odd name", () => {
    expect(topicOfRoute("backup")).toEqual(ROUTE_HELP["backup"]);
    expect(topicOfRoute("nirgendwo")).toBeUndefined();
    expect(topicOfRoute(undefined)).toBeUndefined();
    expect(topicOfRoute(Symbol("x"))).toBeUndefined();
  });
});
