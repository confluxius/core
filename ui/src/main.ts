import "bootstrap/dist/css/bootstrap-reboot.min.css";
import "@fontsource/instrument-sans/latin-400.css";
import "@fontsource/instrument-sans/latin-500.css";
import "@fontsource/instrument-sans/latin-600.css";
import "@fontsource/instrument-sans/latin-700.css";
import "@fontsource/jetbrains-mono/latin-400.css";
import "@fontsource/jetbrains-mono/latin-500.css";
import "./styles/tokens.css";
import "./styles/base.css";

import { createPinia } from "pinia";
import { createApp } from "vue";
import App from "./App.vue";
import { createAppRouter } from "./router";
import { reloadForUpdate } from "./staleBundle";
import { applyChoice, loadChoice } from "./theme";

applyChoice(loadChoice());
// Vite reports a part it could not preload; after an update that means: load the page anew
window.addEventListener("vite:preloadError", (event) => {
  if (reloadForUpdate(window.location.pathname + window.location.search)) event.preventDefault();
});
createApp(App).use(createPinia()).use(createAppRouter()).mount("#app");
