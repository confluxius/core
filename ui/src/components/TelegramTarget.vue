<script setup lang="ts">
import { computed, ref } from "vue";
import { ApiError } from "../api/client";
import type { NotificationsDoc, TelegramChat, TelegramChats } from "../api/types";
import { FIELD_HELP } from "../help/topics";
import { searchToken, type NotificationDraft } from "../stores/notificationDraft";
import { useNotifications } from "../stores/notifications";
import { t, translateError } from "../text";
import BusySpinner from "./BusySpinner.vue";
import HelpLink from "./HelpLink.vue";

/** Telegram as the way of the notifications: the steps to a bot, its token, and the chat. */
const props = defineProps<{ doc: NotificationsDoc; disabled: boolean; readOnly: boolean }>();
const draft = defineModel<NotificationDraft>({ required: true });

const store = useNotifications();
const searching = ref(false);
const found = ref<TelegramChats | null>(null);
const failure = ref("");

const tokenStored = computed(() => props.doc.telegram.token_set);
/** A viewer is not told the chat, only that there is one. */
const hidden = computed(() => props.doc.telegram.chat_id === null && props.doc.telegram.chat_set);
const chosen = computed(() => draft.value.chatId !== "" || hidden.value);
const chosenText = computed(() => {
  const name = draft.value.chatName || draft.value.chatId;
  return name ? t("notifications.telegram.chat", { name }) : t("notifications.telegram.chat_set");
});
const kind = (chat: TelegramChat): string => t(`notifications.telegram.kind.${chat.type}`);

async function search(): Promise<void> {
  searching.value = true;
  failure.value = "";
  found.value = null;
  try {
    const answer = await store.chats(searchToken(draft.value));
    if (answer instanceof ApiError) failure.value = translateError(answer);
    else found.value = answer;
  } finally {
    searching.value = false;
  }
}

/** A new token may be another bot's: the chat of the old one is not taken over. */
function forgetChat(): void {
  draft.value.chatId = "";
  draft.value.chatName = "";
}

function choose(chat: TelegramChat): void {
  draft.value.chatId = chat.id;
  draft.value.chatName = chat.name;
}
</script>

<template>
  <div data-test="telegram">
    <template v-if="!readOnly">
      <ol class="steps">
        <li>{{ t("notifications.telegram.step_bot") }}</li>
        <li>
          <div class="field">
            <label for="telegram-token">{{ t("notifications.telegram.token") }}</label>
            <input
              id="telegram-token"
              v-model="draft.telegramToken"
              type="password"
              autocomplete="new-password"
              spellcheck="false"
              :placeholder="tokenStored ? t('notifications.token_set') : ''"
              :disabled="disabled"
              @input="forgetChat"
            />
            <span class="help">{{ t("notifications.telegram.token_help") }} <HelpLink :topic="FIELD_HELP.telegram" /></span>
          </div>
        </li>
        <li>{{ t("notifications.telegram.step_start") }}</li>
      </ol>
      <button class="btn" type="button" data-test="chat-search" :disabled="searching" @click="search">
        <BusySpinner v-if="searching" small />{{ t("notifications.telegram.search") }}
      </button>
      <p v-if="failure" class="err" role="alert" data-test="chats-failure">{{ failure }}</p>
      <template v-if="found">
        <p class="help" data-test="bot">{{ t("notifications.telegram.bot", { name: found.bot.username }) }}</p>
        <div v-if="found.chats.length" class="chats" role="radiogroup" :aria-label="t('notifications.telegram.chats')">
          <label v-for="chat in found.chats" :key="chat.id" class="check">
            <input
              type="radio"
              name="telegram-chat"
              :checked="draft.chatId === chat.id"
              :disabled="disabled"
              :data-test="`chat-${chat.id}`"
              @change="choose(chat)"
            />
            {{ chat.name }} ({{ kind(chat) }})
          </label>
        </div>
        <p v-else class="note warn" data-test="chats-none">
          {{ t("notifications.telegram.none", { bot: found.bot.username }) }}
        </p>
      </template>
    </template>
    <p v-if="chosen" data-test="chat-chosen">{{ chosenText }}</p>
    <p v-else-if="draft.enabled" class="err" data-test="chat-missing">{{ t("notifications.telegram.chat_missing") }}</p>
    <p class="help">{{ t("notifications.telegram.privacy") }}</p>
  </div>
</template>

<style scoped>
.steps {
  padding-left: 1.2em;
}
.steps li {
  margin-bottom: 10px;
}
.chats {
  margin: 10px 0;
}
.check {
  display: flex;
  align-items: center;
  gap: 8px;
}
.check input {
  width: auto;
  flex: none;
}
</style>
