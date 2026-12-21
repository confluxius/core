// The tests assume a German browser; the language logic itself is tested with explicit tags.
Object.defineProperty(globalThis.navigator, "language", { value: "de-DE", configurable: true });
Object.defineProperty(globalThis.navigator, "languages", { value: ["de-DE", "de"], configurable: true });
