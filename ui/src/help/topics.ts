/** Where in the manual (`docs/admin`) a page of the UI is explained. */
export type { HelpPage } from "./types";

export interface HelpTopic {
  /** The page of the manual, without `.md`. */
  page: string;
  /** The heading id on that page; none opens the top. */
  anchor?: string;
  /** Further headings of the same page, shown after the one of `anchor` in this order. */
  also?: readonly string[];
  /** Show the whole page (scrolled to `anchor`) instead of the sections. */
  whole?: boolean;
}

const MASTER: HelpTopic = { page: "oberflaeche", anchor: "stammdaten", also: ["hell-dunkel-sprache"] };
const connect: HelpTopic = { page: "geraet-einrichten" };
const missing: HelpTopic = { page: "geraet-einrichten", anchor: "ein-fehlendes-gerät-einreichen" };
const mqtt: HelpTopic = { page: "geraet-einrichten", anchor: "mqtt-gerät" };
const computed: HelpTopic = { page: "plugins-und-integrationen", anchor: "berechnete-werte" };
const exportsTopic: HelpTopic = { page: "oberflaeche", anchor: "exporte" };
const automation: HelpTopic = { page: "automationen", anchor: "editor-in-der-oberfläche" };

/** The help of a page, by route name (not by path). `login` and `setup` lie outside the shell and have none. */
const group: HelpTopic = {
  page: "batteriegruppe",
  anchor: "gruppe-einrichten",
  also: ["schaltung", "meldung-bei-abweichung"],
};

export const ROUTE_HELP: Readonly<Record<string, HelpTopic>> = {
  overview: { page: "oberflaeche", anchor: "übersicht" },
  energy: { page: "oberflaeche", anchor: "auswertung", also: ["messwerte"] },
  devices: { page: "oberflaeche", anchor: "geräte" },
  "add-device": connect,
  "missing-device": missing,
  "computed-new": computed,
  "computed-edit": computed,
  "mqtt-new": mqtt,
  "mqtt-edit": mqtt,
  "battery-group": { page: "batteriegruppe", anchor: "was-die-ansicht-zeigt", also: ["leistung-und-energiebilanz", "wenn-der-vergleich-pausiert"] },
  "battery-group-new": group,
  "battery-group-edit": group,
  notifications: { page: "benachrichtigungen", anchor: "einrichten" },
  exports: exportsTopic,
  "export-new": exportsTopic,
  "export-target": exportsTopic,
  automations: automation,
  "automation-new": automation,
  "automation-edit": automation,
  master: MASTER,
  account: { page: "oberflaeche", anchor: "konto", also: ["sicherheit"] },
  backup: { page: "sicherung", anchor: "sichern" },
  logs: { page: "oberflaeche", anchor: "protokoll" },
};

/** The help of a route; none for a route without one or a name that is not text. */
export function topicOfRoute(name: unknown): HelpTopic | undefined {
  return typeof name === "string" ? ROUTE_HELP[name] : undefined;
}

/** The section behind the help of a single field („Mehr dazu“ next to the field help). */
export const FIELD_HELP = {
  master: MASTER,
  notificationsTarget: { page: "benachrichtigungen", anchor: "einrichten" },
  telegram: { page: "benachrichtigungen", anchor: "telegram" },
  backup: { page: "sicherung", anchor: "sichern" },
  backupFingerprint: { page: "sicherung", anchor: "zusätzlich-auf-einen-anderen-server-kopieren-sftp" },
} as const satisfies Readonly<Record<string, HelpTopic>>;

const DEVICE = "geraet-einrichten";
const SERVICES = "exporte-und-dienste";
const device = (anchor: string): HelpTopic => ({ page: DEVICE, anchor });
const service = (anchor: string): HelpTopic => ({ page: SERVICES, anchor });

/** The section of the manual for a bundled plugin, by plugin id (the folder under `integrations/`). */
export const PLUGIN_HELP: Readonly<Record<string, HelpTopic>> = {
  bluetooth_battery: { page: "bluetooth", anchor: "akku-einrichten", also: ["meldungen-und-abhilfe"] },
  battery_group: group,
  daly_bms: device("daly-smart-bms-akku-management"),
  fronius: device("fronius-anlagen"),
  goodwe: device("goodwe-wechselrichter"),
  growatt: device("growatt-wechselrichter"),
  huawei: device("huawei-wechselrichter-sun2000"),
  kostal: device("kostal-geräte"),
  mppsolar: device("mpp-solar--voltronic-pi30"),
  schueco_inverter: device("schüco-wechselrichter"),
  sma: device("sma-wechselrichter"),
  solaredge: device("solaredge-wechselrichter"),
  sungrow: device("sungrow-hybridwechselrichter"),
  victron: device("victron-gx"),
  meter: device("stromzähler"),
  carlo_gavazzi: device("carlo-gavazzi-zähler-em24-ethernet"),
  eastron: device("eastron-sdm-zähler"),
  emlog: device("emlog-datenlogger"),
  peacefair: device("peacefair-module-pzem"),
  sma_energy_meter: device("sma-energy-meter-und-sunny-home-manager"),
  mqtt_device: device("mqtt-gerät"),
  shelly: device("shelly"),
  tasmota: device("tasmota"),
  awattar: service("awattar-strompreise"),
  forecast_solar: service("forecastsolar-pv-prognose"),
  openweathermap: service("openweathermap-wettervorhersage"),
  mqtt_export: service("mqtt-export"),
  homeassistant_mqtt: service("home-assistant-mqtt"),
  influxdb_export: { page: "daten-und-auswertung", anchor: "export-nach-influxdb" },
  computed,
};

/** Bundled plugins with no section of their own: the protocol adapters (a device plugin uses them, nobody
 * picks them). */
export const NO_PLUGIN_HELP: ReadonlySet<string> = new Set([
  "ble_bms",
  "daly",
  "http",
  "modbus",
  "mqtt",
  "pi30",
  "schueco",
]);
