/** The world the tests of the export pages live in: two devices that count, one removed. */
import type { Delivery, ExportTarget } from "../api/types";
import { masterDoc, reply, START } from "./helpers";

const device = (key: string, name: string, extra: Record<string, unknown> = {}) => ({
  uid: `m:${key}`, integration: "meter", device_key: key, name, manufacturer: "", model: "",
  instance: `zaehler_${key}`, orphaned: false, display: null, ...extra,
});
export const EXPORT_DEVICES = {
  items: [device("a", "Stromzähler"), device("b", "Wechselrichter"), device("c", "Entfernt", { orphaned: true })],
};
const entity = (dev: string, point: string, label: string, extra: Record<string, unknown> = {}) => ({
  uid: `m:${dev}:${point}`, entity_id: `sensor.${dev}_${point}`, device_uid: `m:${dev}`, point, name_text: label,
  unit: "W", measurement_class: "power", role: "none", orphaned: false, ...extra,
});
export const EXPORT_ENTITIES = {
  items: [
    entity("a", "p", "Leistung"), entity("a", "e", "Energie"), entity("a", "u", "Spannung"),
    entity("a", "alt", "Alt", { orphaned: true }), entity("b", "p", "Leistung"),
  ],
};

const setting = (name: string, kind: string, value: unknown, extra: Record<string, unknown> = {}) => ({
  name, kind, required: false, default: value, minimum: null, maximum: null, choices: [], label: name, help: "",
  secret: false, visible_when: null, ...extra,
});
const exporter = (id: string, name: string, topic: string) => ({
  id, name, kind: "export", description: `${name} für die Tests`, suggested_roles: {},
  setup: {
    attachment: {
      kinds: ["broker"], adapter: "mqtt", defaults: {}, shared: false, default_port: 1883, tls: "off",
      auth: true, presets: [],
    },
    steps: ["connection", "test", "name"],
  },
  form: [
    { key: "target", title: "Ziel", fields: [setting("base_topic", "string", topic, { label: "Basisthema" })] },
    {
      key: "advanced", title: "Erweitert",
      fields: [
        setting("retain", "boolean", true, { label: "Halten" }),
        setting("qos", "integer", 0, { label: "QoS", minimum: 0, maximum: 1 }),
      ],
    },
  ],
});
/** InfluxDB as `GET /setup/plugins?kind=export` shows it. Not part of `EXPORT_PLUGINS`: the
 * tests of the broker targets stay as they are. */
const serverField = (name: string, extra: Record<string, unknown> = {}) =>
  setting(name, "string", null, extra);
const v1 = { visible_when: { version: 1 } };
const v2 = { visible_when: { version: 2 }, required: true };
export const SERVER_PLUGIN = {
  id: "influxdb_export", name: "InfluxDB-Export", kind: "export", description: "InfluxDB für die Tests",
  suggested_roles: {},
  setup: {
    attachment: {
      kinds: ["server"], adapter: "http", defaults: {}, shared: false, default_port: 8086, tls: "off",
      auth: false, presets: [],
    },
    steps: ["connection", "test", "name"],
  },
  form: [
    {
      key: "target", title: "InfluxDB",
      fields: [
        setting("version", "integer", null, {
          required: true, minimum: 1, maximum: 2, label: "InfluxDB-Version",
          choice_labels: { "1": "1: Datenbank", "2": "2: Bucket" },
        }),
        serverField("database", { ...v1, required: true }),
        serverField("username", { ...v1, default: "" }),
        serverField("password", { ...v1, default: "", secret: true }),
        serverField("org", v2),
        serverField("bucket", v2),
        serverField("token", { ...v2, secret: true }),
      ],
    },
    { key: "advanced", title: "Erweitert", fields: [serverField("retention_policy", { ...v1, default: "" })] },
  ],
};

export const EXPORT_PLUGINS = {
  items: [
    exporter("mqtt_export", "MQTT-Export", "confluxius"),
    exporter("homeassistant_mqtt", "Home Assistant", "confluxius/ha"),
  ],
};

export function exportTarget(extra: Partial<ExportTarget> = {}): ExportTarget {
  return {
    id: "keller", plugin: "mqtt_export", title: "", editable: true, selection: { new_devices: true },
    file_filter: false, state: "running", counters: {},
    connection: { peer: "192.168.1.10", connected: true }, delivery: null, ...extra,
  };
}

/** What the platform tells about a target that sends from the history. */
export function delivery(extra: Partial<Delivery> = {}): Delivery {
  return {
    state: "ok", cause: "", last_success: null, backlog_age_seconds: null, gap: null,
    peer: "192.168.1.20:8086", never_recorded: [], never_recorded_total: 0, ...extra,
  };
}

/** The routes every export page needs; a test replaces what it is about. */
export function exportWorld(items: ExportTarget[] = [exportTarget()], revision = 7) {
  return {
    "GET /api/v1/ui/start": reply(200, { ...START, restart_available: true }),
    "GET /api/v1/devices": reply(200, EXPORT_DEVICES),
    "GET /api/v1/entities": reply(200, EXPORT_ENTITIES),
    "GET /api/v1/states": reply(200, { items: [] }),
    "GET /api/v1/integrations": reply(200, {
      items: ["a", "b"].map((k) => ({ id: `zaehler_${k}`, plugin: "meter", state: "running", editable: true })),
    }),
    "GET /api/v1/config/master": reply(200, masterDoc()),
    "GET /api/v1/setup/plugins?kind=export": reply(200, EXPORT_PLUGINS),
    "GET /api/v1/exports": reply(200, { revision, items }),
  } as Record<string, Response>;
}
