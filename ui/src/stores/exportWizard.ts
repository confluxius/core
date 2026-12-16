/** Adding an export target: its kind, its broker or server and what it gets. Passwords and
 * tokens live here and nowhere else, and are dropped with the wizard. */
import { issuesOf } from "../guards";
import { defineStore } from "pinia";
import { computed, ref, watch } from "vue";
import { ApiError } from "../api/client";
import type { BrokerTestReply, Choice, ExportsReply, Issue, SetupField } from "../api/types";
import { valueOf, visibleFields } from "../components/fieldVisibility";
import { t, translateIssue } from "../text";
import { useDevices } from "./devices";
import { exportError } from "./exportErrors";
import { sameChoice } from "./exportSelection";
import { exportDevices, useExports } from "./exports";
import { useSession } from "./session";
import { freeIdOf, slug } from "./wizard";

export const EXPORT_STEPS = ["kind", "connection", "send"];
/** Refusals of the platform about the address of the broker: they belong to its field. */
const ADDRESS_CODES = ["address_not_allowed", "unsupported_host", "own_port", "unreachable"];
/** A server target may share a connection, so one that cannot be shared is in the way. */
const SERVER_ADDRESS_CODES = [...ADDRESS_CODES, "resource_busy"];

/** No answer, or one that is not of the platform (a proxy between them). */
const lost = (error: ApiError) => error.status === 0 || error.code.startsWith("http_5");

export const useExportWizard = defineStore("exportWizard", () => {
  const session = useSession();
  const exports = useExports();
  const step = ref(0);
  const pluginId = ref("");
  const name = ref("");
  const host = ref("");
  const port = ref("");
  const username = ref("");
  const password = ref("");
  const settings = ref<Record<string, unknown>>({});
  const newDevices = ref(true);
  const picks = ref<Record<string, Choice>>({});
  const testResult = ref<BrokerTestReply | null>(null);
  const testing = ref(false);
  const busy = ref(false);
  /** By the name of a setting, and "host" for the address. */
  const fieldErrors = ref<Record<string, string>>({});
  const failure = ref<string[]>([]);
  /** Ids the platform called taken although no list shows them. */
  let refusedIds = new Set<string>();
  /** The id of a try whose answer was lost: it may still arrive, so no other one is used. */
  let pendingId = "";
  /** The devices as read for the step that shows them. */
  const devicesState = ref<"loading" | "ready" | "failed">("loading");
  let deviceReads = 0;

  const plugin = computed(() => exports.plugins.find((p) => p.id === pluginId.value) ?? null);
  const fieldsOf = (key: string): SetupField[] => plugin.value?.form.find((s) => s.key === key)?.fields ?? [];
  const allFields = () => [...fieldsOf("target"), ...fieldsOf("advanced")];
  /** An HTTP server: the access is part of the settings, and the test needs them. */
  const server = computed(() => plugin.value?.setup?.attachment.kinds.join() === "server");
  /** The fields that count: of a server only those that show for what was chosen. */
  const applying = computed(() => (server.value ? visibleFields(allFields(), settings.value) : allFields()));
  const given = (name: string): boolean => {
    const value = valueOf(allFields(), settings.value, name);
    return value !== undefined && value !== "";
  };
  const applies = (name: string) => applying.value.some((f) => f.name === name);
  const settingsComplete = computed(
    () => !server.value || applying.value.every((f) => !f.required || given(f.name)),
  );
  const hasAdvanced = computed(() => !server.value || fieldsOf("advanced").some((f) => applies(f.name)));
  const addressCodes = () => (server.value ? SERVER_ADDRESS_CODES : ADDRESS_CODES);
  const defaultPort = computed(() => plugin.value?.setup?.attachment.default_port ?? null);
  const portNumber = computed<number | null>(() => {
    const typed = port.value.trim();
    if (typed === "") return defaultPort.value;
    const parsed = Number(typed);
    return Number.isInteger(parsed) && parsed >= 1 && parsed <= 65535 ? parsed : null;
  });
  // of a server it would not be sent at all, and nobody would notice
  const passwordWithoutUser = computed(() =>
    server.value
      ? applies("password") && given("password") && !given("username")
      : password.value !== "" && username.value === "",
  );
  const reachable = computed(
    () => host.value.trim() !== "" && portNumber.value !== null && !passwordWithoutUser.value,
  );
  const testable = computed(() => reachable.value && settingsComplete.value);
  const connectionComplete = computed(() => name.value.trim() !== "" && testable.value);

  function without(...keys: string[]): void {
    fieldErrors.value = Object.fromEntries(Object.entries(fieldErrors.value).filter(([k]) => !keys.includes(k)));
  }

  // A test result belongs to the connection it was made with.
  watch(
    [host, port, username, password],
    () => {
      testResult.value = null;
    },
    { flush: "sync" },
  );
  // another broker: what was said about the address, and about a taken topic, is old
  watch([host, port], () => without("host", "base_topic"), { flush: "sync" });

  function setSettings(next: Record<string, unknown>): void {
    const names = new Set([...Object.keys(settings.value), ...Object.keys(next)]);
    const changed = [...names].filter((key) => settings.value[key] !== next[key]);
    without(...changed);
    settings.value = next;
    if (!server.value || changed.length === 0) return;
    // the test of a server was made with these settings
    testResult.value = null;
    // what no longer shows takes its finding along
    without(...allFields().map((f) => f.name).filter((name) => !applies(name)));
  }

  function reset(): void {
    step.value = 0;
    pluginId.value = "";
    name.value = "";
    host.value = "";
    port.value = "";
    username.value = "";
    password.value = "";
    settings.value = {};
    newDevices.value = true;
    picks.value = {};
    testResult.value = null;
    testing.value = false;
    busy.value = false;
    fieldErrors.value = {};
    failure.value = [];
    refusedIds = new Set();
    pendingId = "";
    devicesState.value = "loading";
    deviceReads += 1;
  }

  /** A target gets every device it is not told otherwise about: it is saved only once the page
   * has shown the devices of now, not an older list and not none. */
  async function readDevices(): Promise<void> {
    deviceReads += 1;
    const mine = deviceReads;
    devicesState.value = "loading";
    try {
      await useDevices().loadAll();
      if (mine === deviceReads) devicesState.value = "ready";
    } catch (error) {
      if (!(error instanceof ApiError)) throw error;
      if (mine === deviceReads) devicesState.value = "failed";
    }
  }

  /** The kind comes first; another one starts over. */
  function choosePlugin(id: string): void {
    reset();
    pluginId.value = id;
    const defaults: Record<string, unknown> = {};
    for (const field of [...fieldsOf("target"), ...fieldsOf("advanced")]) {
      if (field.default !== null && field.default !== undefined) defaults[field.name] = field.default;
    }
    settings.value = defaults;
    step.value = 1;
  }

  /** The base topic always, so that it stays what the status topic was made of; the rest only
   * if it was changed. */
  function sentSettings(): Record<string, unknown> {
    const wanted: Record<string, unknown> = {};
    for (const field of applying.value) {
      const value = settings.value[field.name];
      if (value === undefined || value === "") continue;
      if (field.name === "base_topic" || value !== field.default) wanted[field.name] = value;
    }
    return wanted;
  }

  function access(): Record<string, unknown> {
    const resource: Record<string, unknown> = { kind: server.value ? "http" : "mqtt", host: host.value.trim() };
    if (portNumber.value !== null) resource.port = portNumber.value;
    if (server.value) return resource; // its access is in the settings
    if (username.value !== "") resource.username = username.value;
    if (password.value !== "") resource.password = password.value;
    return resource;
  }

  const testBody = (): Record<string, unknown> => ({
    plugin: pluginId.value,
    resource: access(),
    ...(server.value ? { settings: sentSettings() } : {}),
  });

  /** The findings by the setting of the page they are at, and the texts of the others. */
  function sortIssues(issues: Issue[]): { placed: Record<string, string>; others: string[] } {
    const shown = new Set(applying.value.map((f) => f.name));
    const placed: Record<string, string> = {};
    const others: string[] = [];
    for (const issue of issues) {
      const at = Array.isArray(issue.path) ? issue.path.indexOf("settings") : -1;
      const field = at >= 0 ? String(issue.path[at + 1]) : "";
      const shownIssue = translateIssue(issue);
      const text = [shownIssue.message, shownIssue.hint].filter(Boolean).join(" ");
      if (shown.has(field)) placed[field] = text;
      else others.push(text);
    }
    return { placed, others };
  }

  function takeTestReply(reply: BrokerTestReply): void {
    if (reply.problem !== "invalid_settings") {
      testResult.value = reply;
      return;
    }
    // no result of a test: nothing was sent, and there is no way around the findings
    const { placed, others } = sortIssues(reply.issues ?? []);
    fieldErrors.value = placed;
    failure.value = others.length > 0 || Object.keys(placed).length > 0 ? others : [t("exports.error.test_failed")];
  }

  function testRefused(error: ApiError): void {
    if (addressCodes().includes(error.code)) {
      fieldErrors.value = { ...fieldErrors.value, host: exportError(error, server.value).join(" ") };
    } else {
      failure.value = exportError(error, server.value);
    }
  }

  async function runTest(): Promise<void> {
    if (testing.value || !testable.value) return;
    testing.value = true;
    testResult.value = null;
    failure.value = [];
    if (server.value) fieldErrors.value = {};
    else without("host");
    const body = testBody();
    const asked = JSON.stringify(body);
    const current = () => JSON.stringify(testBody()) === asked;
    try {
      const reply = await session.api.send<BrokerTestReply>("POST", "/api/v1/setup/test", body);
      if (current()) takeTestReply(reply);
    } catch (error) {
      if (!(error instanceof ApiError)) throw error;
      if (current()) testRefused(error);
    } finally {
      testing.value = false;
    }
  }

  const choiceOf = (uid: string): Choice => picks.value[uid] ?? (newDevices.value ? "all" : "none");

  /** Only the picks that differ from the switch, and none of a device that is gone. */
  function selection(): { new_devices: boolean; devices: Record<string, Choice> } {
    const known = new Set(exportDevices().map((d) => d.uid));
    const start: Choice = newDevices.value ? "all" : "none";
    return {
      new_devices: newDevices.value,
      devices: Object.fromEntries(
        Object.entries(picks.value).filter(([uid, pick]) => known.has(uid) && !sameChoice(pick, start)),
      ),
    };
  }

  async function takenIds(targets: ExportsReply): Promise<Set<string>> {
    const configured = await session.api.get<{ items: { id: string }[] }>("/api/v1/integrations");
    return new Set([...configured.items, ...targets.items].map((x) => x.id).concat([...refusedIds]));
  }

  async function isThere(id: string, plugin: string): Promise<boolean> {
    try {
      const reply = await session.api.get<ExportsReply>("/api/v1/exports");
      return reply.items.some((x) => x.id === id && x.plugin === plugin);
    } catch (error) {
      if (!(error instanceof ApiError)) throw error;
      return false;
    }
  }

  function refused(caught: ApiError): void {
    const issues = caught.code === "invalid" ? issuesOf(caught.body) : [];
    const { placed, others } = sortIssues(issues);
    if (addressCodes().includes(caught.code)) placed.host = exportError(caught, server.value).join(" ");
    if (Object.keys(placed).length > 0) {
      // what the platform refuses has not passed: of a server every field was part of the
      // test, of a broker the address (a taken topic is no matter of the connection)
      if (server.value || placed.host !== undefined) testResult.value = null;
      fieldErrors.value = placed;
      failure.value = others;
      step.value = 1;
      return;
    }
    failure.value = others.length > 0 ? others : exportError(caught, server.value);
    if (caught.code === "invalid_parameter") void useDevices().loadAll().catch(() => undefined);
  }

  /** The id to add under: the one of an earlier try, else a free one made from the name. */
  async function idFor(targets: ExportsReply, kind: string): Promise<string> {
    if (pendingId !== "") return pendingId;
    const taken = await takenIds(targets);
    return freeIdOf(slug(name.value) || kind, taken);
  }

  /** A refused or lost try: the id when the target is there all the same, else null and why. */
  async function createRefused(caught: ApiError, id: string, kind: string): Promise<string | null> {
    if (id !== "" && (lost(caught) || caught.code === "id_taken" || pendingId !== "")) {
      // an earlier or this very try may have arrived: a second target must not come of it
      if (await isThere(id, kind)) return id;
      if (caught.code === "id_taken") {
        refusedIds.add(id);
        pendingId = "";
        failure.value = [t("exports.add.id_taken")];
        return null;
      }
      if (lost(caught)) {
        pendingId = id;
        failure.value = exportError(caught, server.value);
        return null;
      }
    }
    refused(caught);
    return null;
  }

  /** The id of the new target; null: it was not added, and the page says why. */
  async function create(): Promise<string | null> {
    if (busy.value || devicesState.value !== "ready") return null;
    busy.value = true;
    failure.value = [];
    fieldErrors.value = {};
    const kind = pluginId.value;
    let id = "";
    try {
      const targets = await session.api.get<ExportsReply>("/api/v1/exports");
      if (pendingId !== "" && targets.items.some((x) => x.id === pendingId && x.plugin === kind)) return pendingId;
      id = await idFor(targets, kind);
      const resource = `${id}_${server.value ? "server" : "broker"}`;
      await session.api.send("POST", "/api/v1/integrations", {
        base_revision: targets.revision,
        integration: {
          id,
          plugin: kind,
          title: name.value.trim(),
          connection: { resource },
          settings: sentSettings(),
          export_selection: selection(),
        },
        resource: { id: resource, ...access() },
      });
      return id;
    } catch (error) {
      if (!(error instanceof ApiError)) throw error;
      return await createRefused(error, id, kind);
    } finally {
      busy.value = false;
    }
  }

  return {
    step, pluginId, plugin, name, host, port, username, password, settings, newDevices, picks, testResult,
    testing, busy, fieldErrors, failure, fieldsOf, defaultPort, portNumber, passwordWithoutUser, reachable,
    connectionComplete, devicesState, readDevices, choosePlugin, setSettings, runTest, choiceOf, create, reset,
    server, settingsComplete, testable, hasAdvanced,
  };
});
