// Lint rules for the UI. They enforce what the TypeScript rules of the project ask for:
// no `any`, no type assertions, no non-null assertions; tests may assert (they know their data).
// The rules of the second part are those SonarQube checks the UI with, so that they show here first.
import js from "@eslint/js";
import pluginVue from "eslint-plugin-vue";
import unicorn from "eslint-plugin-unicorn";
import globals from "globals";
import tseslint from "typescript-eslint";

export default tseslint.config(
  { ignores: ["node_modules/", "dist/", "../src/confluxius/web/ui_dist/"] },
  js.configs.recommended,
  ...tseslint.configs.strict,
  ...pluginVue.configs["flat/essential"],
  {
    files: ["**/*.vue"],
    languageOptions: { parserOptions: { parser: tseslint.parser } },
  },
  {
    languageOptions: { globals: { ...globals.browser } },
    rules: {
      "@typescript-eslint/no-explicit-any": "error",
      "@typescript-eslint/consistent-type-assertions": ["error", { assertionStyle: "never" }],
      "@typescript-eslint/no-non-null-assertion": "error",
      complexity: ["error", 15],
      // records of the stores are edited in place, deleting a key is how an entry goes
      "@typescript-eslint/no-dynamic-delete": "off",
      "@typescript-eslint/no-unused-vars": [
        "error",
        { argsIgnorePattern: "^_", varsIgnorePattern: "^_", ignoreRestSiblings: true },
      ],
    },
  },
  {
    files: ["src/**/*.ts", "src/**/*.vue"],
    ignores: ["src/__tests__/**"],
    plugins: { unicorn },
    languageOptions: {
      parserOptions: { projectService: true, extraFileExtensions: [".vue"], tsconfigRootDir: import.meta.dirname },
    },
    rules: {
      "no-nested-ternary": "error",
      "@typescript-eslint/no-base-to-string": "error",
      "@typescript-eslint/prefer-optional-chain": "error",
      "logical-assignment-operators": ["error", "always", { enforceForIfStatements: true }],
      "unicorn/catch-error-name": "error",
      "unicorn/consistent-function-scoping": ["error", { checkArrowFunctions: false }],
      "unicorn/dom-node-dataset": "error",
      "unicorn/prefer-array-some": "error",
      "unicorn/prefer-code-point": "error",
      "unicorn/prefer-native-coercion-functions": "error",
      "unicorn/prefer-number-properties": "error",
      "unicorn/prefer-set-has": "error",
      "unicorn/prefer-single-call": "error",
      "unicorn/prefer-string-raw": "error",
      "unicorn/prefer-string-replace-all": "error",
      "unicorn/prefer-structured-clone": "error",
    },
  },
  {
    files: ["tools/**", "*.config.*"],
    languageOptions: { globals: { ...globals.node } },
  },
);
