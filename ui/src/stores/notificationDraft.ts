/** What is typed on the page "notifications", and what has to be sent for it. */
import type {
  NotificationChannel,
  NotificationDevice,
  NotificationsDoc,
  NotificationTarget,
  TelegramSettings,
} from "../api/types";

export interface NotificationDraft {
  enabled: boolean;
  after: string;
  /** Also tell when a backup fails. */
  backup: boolean;
  channel: NotificationChannel;
  server: string;
  topic: string;
  /** Typed anew; the stored one is never shown. */
  token: string;
  removeToken: boolean;
  /** Typed anew; the stored one is never shown. */
  telegramToken: string;
  chatId: string;
  chatName: string;
  devices: string[];
  /** The answers given here to "silent at night?"; without one the stored answer holds. */
  night: Record<string, boolean>;
}

export interface NightChange {
  id: string;
  availability: Record<string, boolean | number>;
}

const LETTERS = "abcdefghijklmnopqrstuvwxyz0123456789";
const RANDOM_LENGTH = 20;
/** An hour before sunset and after sunrise: an inverter sleeps in while there is still some light. */
const NIGHT_MINUTES = { after_sunset_minutes: -60, before_sunrise_minutes: -60 };

/** A topic nobody guesses. A byte above the last full round is thrown away, so every letter is as
 * likely as any other. */
export function newTopic(): string {
  const limit = 256 - (256 % LETTERS.length);
  let found = "";
  while (found.length < RANDOM_LENGTH) {
    for (const byte of crypto.getRandomValues(new Uint8Array(RANDOM_LENGTH))) {
      if (byte < limit && found.length < RANDOM_LENGTH) found += LETTERS.charAt(byte % LETTERS.length);
    }
  }
  return `confluxius-${found}`;
}

export function draftOf(doc: NotificationsDoc): NotificationDraft {
  return {
    enabled: doc.enabled,
    after: String(doc.after_minutes),
    backup: doc.backup ?? true,
    channel: doc.channel,
    server: doc.ntfy.server,
    topic: doc.ntfy.topic ?? "",
    token: "",
    removeToken: false,
    telegramToken: "",
    chatId: doc.telegram.chat_id ?? "",
    chatName: doc.telegram.chat_name,
    devices: doc.devices.filter((d) => d.watched).map((d) => d.id),
    night: {},
  };
}

/** What a change from elsewhere would have to touch to be a conflict with this page. */
export function settingsKey(doc: NotificationsDoc): string {
  const watched = doc.devices.filter((d) => d.watched).map((d) => d.id);
  return JSON.stringify([doc.enabled, doc.after_minutes, doc.backup, doc.channel, doc.ntfy, doc.telegram, watched]);
}

export const sameServer = (doc: NotificationsDoc, draft: NotificationDraft): boolean =>
  draft.server.trim() === doc.ntfy.server;

/** The target as typed; topic and token only where they differ from what is stored. */
export function targetOf(doc: NotificationsDoc, draft: NotificationDraft): NotificationTarget {
  const target: NotificationTarget = { server: draft.server.trim() };
  const topic = draft.topic.trim();
  const token = draft.token.trim();
  if (topic !== doc.ntfy.topic) target.topic = topic;
  if (draft.removeToken) target.token = null;
  else if (token) target.token = token;
  return target;
}

/** The Telegram target as typed; the token only if one was typed. */
export function telegramOf(draft: NotificationDraft): TelegramSettings {
  const token = draft.telegramToken.trim();
  const chat = { chat_id: draft.chatId, chat_name: draft.chatName };
  return token ? { token, ...chat } : chat;
}

/** The token a search for chats uses: the typed one, else null for the stored one. */
export const searchToken = (draft: NotificationDraft): string | null => draft.telegramToken.trim() || null;

/** Whether the chosen way has what it needs once notifications are on. */
export const chatComplete = (draft: NotificationDraft): boolean =>
  !draft.enabled || draft.channel !== "telegram" || draft.chatId !== "";

export function settingsOf(doc: NotificationsDoc, draft: NotificationDraft) {
  const after = draft.after.trim();
  return {
    enabled: draft.enabled,
    after_minutes: /^\d+$/.test(after) ? Number(after) : after, // a wrong one is refused by name
    backup: draft.backup,
    devices: doc.devices.filter((d) => draft.devices.includes(d.id)).map((d) => d.id),
    channel: draft.channel,
    ntfy: targetOf(doc, draft),
    telegram: telegramOf(draft),
  };
}

/** What a trial message is sent to: the chosen way as typed. */
export function trialOf(doc: NotificationsDoc, draft: NotificationDraft) {
  return draft.channel === "telegram"
    ? { channel: draft.channel, telegram: telegramOf(draft) }
    : { channel: draft.channel, ntfy: targetOf(doc, draft) };
}

export const nightOf = (device: NotificationDevice, draft: NotificationDraft): boolean | null =>
  draft.night[device.id] ?? device.night.answer;

/** Watched devices that may be silent at night and whose answer can be given here. */
const askedHere = (doc: NotificationsDoc, draft: NotificationDraft): NotificationDevice[] =>
  doc.devices.filter((d) => draft.devices.includes(d.id) && d.night.asked && d.night.editable);

/** Whether the answers allow saving: each is given, and the location is there for a "yes". */
export function nightComplete(doc: NotificationsDoc, draft: NotificationDraft): boolean {
  return askedHere(doc, draft).every((device) => {
    const answer = nightOf(device, draft);
    return answer !== null && (doc.location_set || !answer);
  });
}

export function nightChanges(doc: NotificationsDoc, draft: NotificationDraft): NightChange[] {
  return askedHere(doc, draft).flatMap((device) => {
    const answer = nightOf(device, draft);
    if (answer === null || answer === device.night.answer) return [];
    const times = answer && !device.night.own_times ? NIGHT_MINUTES : {};
    return [{ id: device.id, availability: { offline_at_night: answer, ...times } }];
  });
}
