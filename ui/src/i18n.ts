export type Language = "de" | "en";
export type Messages = Record<string, string>;
export type Catalogs = Record<Language, Messages>;

/** The body of an error answer of the API (`error` object). */
export interface ApiErrorBody {
  code: string;
  params: Record<string, unknown>;
  message: string;
}

function fill(text: string, params?: Record<string, unknown>): string {
  if (!params) return text;
  return text.replaceAll(/\{(\w+)\}/g, (whole, name: string) =>
    name in params ? String(params[name]) : whole,
  );
}

/** Translations: the chosen language, then English, then the key itself. */
export function createTranslator(catalogs: Catalogs, language: () => Language) {
  function lookup(key: string): string | undefined {
    return catalogs[language()][key] ?? catalogs.en[key];
  }
  function t(key: string, params?: Record<string, unknown>): string {
    return fill(lookup(key) ?? key, params);
  }
  /** An error of the API in the chosen language; the English text of the API is the fallback. */
  function translateError(error: ApiErrorBody): string {
    const text = lookup(`error.${error.code}`);
    return text === undefined ? error.message : fill(text, error.params);
  }
  /** A configuration issue (a check of what was entered) in the chosen language: its text and its
   * hint by the code, the English text of the API where the code has none here. */
  function translateIssue(issue: { code: string; params: Record<string, unknown>; message: string; hint?: string }): {
    message: string;
    hint: string;
  } {
    const message = lookup(`issue.${issue.code}`);
    const hint = lookup(`issue_hint.${issue.code}`);
    return {
      message: message === undefined ? issue.message || issue.code : fill(message, issue.params),
      hint: hint === undefined ? (issue.hint ?? "") : fill(hint, issue.params),
    };
  }
  return { t, translateError, translateIssue };
}

/** The first language of the browser we have (`de-AT` is `de`), otherwise English. */
export function browserLanguage(tags: readonly string[] = globalThis.navigator?.languages ?? []): Language {
  for (const tag of tags) {
    const base = tag.toLowerCase().split("-")[0];
    if (base === "de" || base === "en") return base;
  }
  return "en";
}

/**
 * The language of the page at the start: the platform's when somebody set it (an older server
 * does not say, which counts as set), otherwise the browser's.
 */
export function startLanguage(
  start: { language: Language; language_explicit?: boolean },
  tags?: readonly string[],
): Language {
  return start.language_explicit === false ? browserLanguage(tags) : start.language;
}
