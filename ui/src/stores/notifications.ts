import { defineStore } from "pinia";
import { ref } from "vue";
import { ApiError } from "../api/client";
import type { NotificationsDoc, TelegramChats } from "../api/types";
import { nightChanges, settingsOf, trialOf, type NotificationDraft } from "./notificationDraft";
import { useSession } from "./session";

const REFRESH_MS = 5000;
const PATH = "/api/v1/notifications";

export const useNotifications = defineStore("notifications", () => {
  const session = useSession();
  const doc = ref<NotificationsDoc | null>(null);
  /** The last read failed: what is shown is from before. */
  const failed = ref(false);
  let timer: ReturnType<typeof setInterval> | null = null;
  let asked = 0;

  async function load(): Promise<void> {
    asked += 1;
    const mine = asked;
    try {
      const found = await session.api.get<NotificationsDoc>(PATH);
      if (mine !== asked) return; // a later request knows better
      doc.value = found;
      failed.value = false;
    } catch (error) {
      if (!(error instanceof ApiError)) throw error;
      if (mine === asked) failed.value = true;
    }
  }

  function start(): void {
    if (timer !== null) return;
    void load();
    timer = setInterval(() => void load(), REFRESH_MS);
  }

  function stop(): void {
    if (timer !== null) clearInterval(timer);
    timer = null;
  }

  /** Save the answers about the night, one device after the other, then the settings; each change
   * builds on the revision of the one before. The first refusal ends it. null: all is saved. */
  async function save(shown: NotificationsDoc, draft: NotificationDraft, base: number | null): Promise<ApiError | null> {
    let revision = base;
    try {
      for (const { id, availability } of nightChanges(shown, draft)) {
        const answer = await session.api.send<{ revision: number | null }>(
          "PATCH",
          `/api/v1/integrations/${encodeURIComponent(id)}`,
          { base_revision: revision, changes: { availability } },
        );
        revision = answer.revision;
      }
      await session.api.send("PUT", PATH, { base_revision: revision, settings: settingsOf(shown, draft) });
      return null;
    } catch (error) {
      if (!(error instanceof ApiError)) throw error;
      return error;
    }
  }

  /** Send a trial message over the chosen way; null: it was taken. */
  async function test(body: ReturnType<typeof trialOf>): Promise<ApiError | null> {
    try {
      await session.api.send("POST", `${PATH}/test`, body);
      return null;
    } catch (error) {
      if (!(error instanceof ApiError)) throw error;
      return error;
    }
  }

  /** The chats that wrote to the bot of the token (null: the stored one), or why not. */
  async function chats(token: string | null): Promise<TelegramChats | ApiError> {
    try {
      return await session.api.send<TelegramChats>("POST", `${PATH}/telegram/chats`, token === null ? {} : { token });
    } catch (error) {
      if (!(error instanceof ApiError)) throw error;
      return error;
    }
  }

  return { doc, failed, load, start, stop, save, test, chats };
});
