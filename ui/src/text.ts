import { ref } from "vue";
import { createTranslator, type Language } from "./i18n";
import de from "./locales/de.json";
import en from "./locales/en.json";

/** The language of the UI; the session sets it from the platform and the user's choice. */
export const language = ref<Language>("de");

export const { t, translateError, translateIssue } = createTranslator({ de, en }, () => language.value);
