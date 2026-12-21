import { describe, expect, it } from "vitest";
import { browserLanguage, createTranslator, startLanguage } from "../i18n";

const catalogs = {
  de: { "app.name": "confluxius", "greeting": "Hallo {name}", "error.stale_revision": "Geändert (Version {active})" },
  en: { "app.name": "confluxius", "greeting": "Hello {name}", "only.english": "English only", "error.stale_revision": "Changed (version {active})" },
};

describe("translator", () => {
  it("falls back to english then key", () => {
    const { t } = createTranslator(catalogs, () => "de");
    expect(t("only.english")).toBe("English only");
    expect(t("no.such.key")).toBe("no.such.key");
  });

  it("fills in parameters", () => {
    const { t } = createTranslator(catalogs, () => "de");
    expect(t("greeting", { name: "Welt" })).toBe("Hallo Welt");
    expect(t("greeting")).toBe("Hallo {name}");
  });

  it("follows the language getter", () => {
    let language: "de" | "en" = "de";
    const { t } = createTranslator(catalogs, () => language);
    expect(t("greeting", { name: "x" })).toBe("Hallo x");
    language = "en";
    expect(t("greeting", { name: "x" })).toBe("Hello x");
  });

  it("translates api error codes with params", () => {
    const { translateError } = createTranslator(catalogs, () => "de");
    expect(
      translateError({ code: "stale_revision", params: { active: 5 }, message: "fallback" }),
    ).toBe("Geändert (Version 5)");
  });

  it("uses the english text of the api for a code it does not know", () => {
    const { translateError } = createTranslator(catalogs, () => "de");
    expect(translateError({ code: "brand_new", params: {}, message: "Brand new problem" })).toBe(
      "Brand new problem",
    );
  });
});

describe("translating a configuration issue", () => {
  const issueCatalogs = {
    de: { "issue.required": "Pflichtfeld: {name}", "issue_hint.required": "Tragen Sie {name} ein." },
    en: { "issue.required": "Required: {name}", "issue_hint.required": "Enter {name}." },
  };

  it("uses the text and the hint of the chosen language", () => {
    const { translateIssue } = createTranslator(issueCatalogs, () => "de");
    const issue = { code: "required", params: { name: "host" }, message: "Required: host", hint: "Enter host." };
    expect(translateIssue(issue)).toEqual({ message: "Pflichtfeld: host", hint: "Tragen Sie host ein." });
  });

  it("falls back to the English text of the API for a code it does not know", () => {
    const { translateIssue } = createTranslator(issueCatalogs, () => "de");
    const issue = { code: "brand_new", params: {}, message: "Brand new", hint: "Do this" };
    expect(translateIssue(issue)).toEqual({ message: "Brand new", hint: "Do this" });
  });

  it("falls back to the code when the API gave no message, and has no hint where there is none", () => {
    const { translateIssue } = createTranslator(issueCatalogs, () => "en");
    expect(translateIssue({ code: "x", params: {}, message: "" })).toEqual({ message: "x", hint: "" });
  });
});

describe("the language of the page", () => {
  it("takes the first browser language we have, by its primary subtag", () => {
    expect(browserLanguage(["fr-FR", "de-AT", "en"])).toBe("de");
    expect(browserLanguage(["en-GB", "de"])).toBe("en");
    expect(browserLanguage(["DE"])).toBe("de");
  });

  it("falls back to English when the browser offers neither", () => {
    expect(browserLanguage(["fr", "es-ES"])).toBe("en");
    expect(browserLanguage([])).toBe("en");
  });

  it("follows the browser while the platform language was never set", () => {
    expect(startLanguage({ language: "en", language_explicit: false }, ["de-DE"])).toBe("de");
    expect(startLanguage({ language: "de", language_explicit: false }, ["fr"])).toBe("en");
  });

  it("follows the platform when its language was set, whatever the browser says", () => {
    expect(startLanguage({ language: "en", language_explicit: true }, ["de-DE"])).toBe("en");
  });

  it("follows the platform when an older server does not say", () => {
    expect(startLanguage({ language: "en" }, ["de-DE"])).toBe("en");
  });
});
