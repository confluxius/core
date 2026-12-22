import { flushPromises, mount } from "@vue/test-utils";
import { createPinia, setActivePinia } from "pinia";
import { resolve } from "node:path";
import { beforeEach, describe, expect, it } from "vitest";
import { createMemoryHistory } from "vue-router";
import { buildHelp } from "../../build/helpPages";
import type { BackupRemote } from "../api/types";
import BackupCopy from "../components/BackupCopy.vue";
import MasterEditor from "../components/MasterEditor.vue";
import StepAddress from "../components/wizard/StepAddress.vue";
import StepTcp from "../components/wizard/StepTcp.vue";
import { FIELD_HELP } from "../help/topics";
import { createAppRouter } from "../router";
import { useHelp } from "../stores/help";
import { useSession } from "../stores/session";
import { useWizard } from "../stores/wizard";
import NotificationsView from "../views/NotificationsView.vue";
import { masterDoc, mockApi, reply, SETUP_SHELLY, START, ZONES } from "./helpers";

const LINK = "[data-test=help-more]";

beforeEach(() => {
  sessionStorage.clear();
  localStorage.clear();
});

function pinia() {
  const p = createPinia();
  setActivePinia(p);
  useSession().token = "tok";
  return p;
}

describe("field help links to the manual", () => {
  it("every topic used exists in the manual", () => {
    const { index } = buildHelp(resolve(__dirname, "../../../docs/admin"));
    const dead = Object.entries(FIELD_HELP).flatMap(([name, { page, anchor }]) => {
      const found = index.pages[page];
      if (!found) return [`${name}: ${page}`];
      return anchor && !found.anchors.includes(anchor) ? [`${name}: ${page}#${anchor}`] : [];
    });
    expect(dead).toEqual([]);
  });

  it("the location help of the master data opens the master data section", async () => {
    mockApi({ "GET /api/v1/config/master": reply(200, masterDoc()), "GET /api/v1/config/timezones": reply(200, ZONES) });
    const p = pinia();
    const wrapper = mount(MasterEditor, { global: { plugins: [p] } });
    await flushPromises();
    const link = wrapper.get(`.field.wide .help ${LINK}`);
    await link.trigger("click");
    expect(useHelp().topic).toEqual(FIELD_HELP.master);
  });

  it("the notification target help and the Telegram token help open their sections", async () => {
    const doc = {
      revision: 4, from_yaml: false, enabled: true, after_minutes: 15, location_set: true, channel: "ntfy",
      ntfy: { server: "https://ntfy.sh", topic: "t", topic_set: true, token_set: false },
      telegram: { token_set: false, chat_id: "", chat_set: false, chat_name: "" },
      devices: [], outages: [],
      delivery: { waiting: 0, dropped: 0, last_delivered: null, problem: null },
    };
    mockApi({ "GET /api/v1/notifications": () => reply(200, doc) });
    const p = pinia();
    useSession().role = "operator";
    useSession().start = { ...START, language: "de", restart_available: false };
    const router = createAppRouter(createMemoryHistory());
    const wrapper = mount(NotificationsView, { global: { plugins: [p, router] } });
    await flushPromises();
    await wrapper.get(`p.help ${LINK}`).trigger("click");
    expect(useHelp().topic).toEqual(FIELD_HELP.notificationsTarget);
    await wrapper.get("[data-test=channel-telegram]").setValue(true);
    await flushPromises();
    await wrapper.get(`#telegram-token ~ .help ${LINK}`).trigger("click");
    expect(useHelp().topic).toEqual(FIELD_HELP.telegram);
    wrapper.unmount();
  });

  it("the key help of the backup copy opens the backup section", async () => {
    mockApi({});
    const p = pinia();
    const remote: BackupRemote = {
      available: true,
      settings: { enabled: false, host: "", port: 22, user: "", folder: "", host_key: "", auth: "key" },
      fingerprint: null,
      public_key: "ssh-ed25519 AAAA x",
      password_set: false,
      device_folder: "x",
      active: false,
      running: false,
      last_copy: null,
      last_error: null,
    };
    const wrapper = mount(BackupCopy, { props: { remote, canEdit: true, readOnly: false }, global: { plugins: [p] } });
    await wrapper.get("[data-test=copy-auth-key]").setValue(true);
    await wrapper.get(`[data-test=copy-key] ~ .help ${LINK}`).trigger("click");
    expect(useHelp().topic).toEqual(FIELD_HELP.backup);
  });

  it("the fingerprint help links the SFTP section", async () => {
    mockApi({ "POST /api/v1/backups/remote/scan": reply(200, { host_key: "ssh-ed25519 AAAA", fingerprint: "SHA256:abc" }) });
    const p = pinia();
    const remote: BackupRemote = {
      available: true,
      settings: { enabled: false, host: "nas", port: 22, user: "u", folder: "", host_key: "", auth: "key" },
      fingerprint: null,
      public_key: "ssh-ed25519 AAAA x",
      password_set: false,
      device_folder: "x",
      active: false,
      running: false,
      last_copy: null,
      last_error: null,
    };
    const wrapper = mount(BackupCopy, { props: { remote, canEdit: true, readOnly: false }, global: { plugins: [p] } });
    await wrapper.get("[data-test=copy-test]").trigger("click");
    await flushPromises();
    await wrapper.get(`[data-test=copy-scanned] ${LINK}`).trigger("click");
    expect(useHelp().topic).toEqual(FIELD_HELP.backupFingerprint);
  });

  describe("wizard steps", () => {
    async function chosen(id: string) {
      const items = [{ id, name: id, form: [], suggested_roles: {}, setup: SETUP_SHELLY }];
      mockApi({ "GET /api/v1/setup/plugins": () => reply(200, { items }) });
      const p = pinia();
      const wizard = useWizard();
      await wizard.loadPlugins();
      wizard.choosePlugin(id);
      return p;
    }

    it("the address step links the section of the chosen device", async () => {
      const wrapper = mount(StepAddress, { global: { plugins: [await chosen("growatt")] } });
      await wrapper.get(`span.help ${LINK}`).trigger("click");
      expect(useHelp().topic).toEqual({ page: "geraet-einrichten", anchor: "growatt-wechselrichter" });
    });

    it("the address step on a tcp device links the section as well", async () => {
      const p = await chosen("growatt");
      useWizard().attachmentKind = "tcp";
      const wrapper = mount(StepAddress, { global: { plugins: [p] } });
      expect(wrapper.find("[data-test=address-input]").exists()).toBe(true);
      expect(wrapper.find("[data-test=bus-warning]").exists()).toBe(false);
      await wrapper.get(`span.help ${LINK}`).trigger("click");
      expect(useHelp().topic).toEqual({ page: "geraet-einrichten", anchor: "growatt-wechselrichter" });
    });

    it("the address step shows no link for a device without a section", async () => {
      const wrapper = mount(StepAddress, { global: { plugins: [await chosen("unmapped")] } });
      expect(wrapper.find(LINK).exists()).toBe(false);
    });

    it("the tcp step links the section of the chosen device, or nothing", async () => {
      const wrapper = mount(StepTcp, { global: { plugins: [await chosen("growatt")] } });
      await wrapper.get(`p.help ${LINK}`).trigger("click");
      expect(useHelp().topic).toEqual({ page: "geraet-einrichten", anchor: "growatt-wechselrichter" });
      const none = mount(StepTcp, { global: { plugins: [await chosen("unmapped")] } });
      expect(none.find(LINK).exists()).toBe(false);
    });
  });
});
