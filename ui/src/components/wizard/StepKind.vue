<script setup lang="ts">
import { computed } from "vue";
import { useRouter } from "vue-router";
import { useWizard } from "../../stores/wizard";
import { language, t } from "../../text";
import { kindSections, type KindCard } from "./kindSections";

const wizard = useWizard();
const router = useRouter();

interface Card extends KindCard {
  open: () => void;
}

/** A device that has a page of its own and not the steps of the wizard. */
const ownPage = (id: string, text: string, category: string, route: string): Card => ({
  id,
  name: t(`${text}.title`),
  description: t(`${text}.help`),
  category,
  search: "",
  open: () => void router.push({ name: route }),
});

/** Only plugins that declare how they are set up are offered. */
const cards = computed<Card[]>(() => [
  ...wizard.plugins
    .filter((plugin) => plugin.setup !== undefined)
    .map((plugin) => ({
      id: plugin.id,
      name: plugin.name,
      description: plugin.description ?? "",
      category: plugin.category ?? "",
      search: (plugin.profiles ?? []).map((p) => `${p.title ?? ""} ${p.manufacturer} ${p.model}`).join(" "),
      open: () => wizard.choosePlugin(plugin.id),
    })),
  // the values of an MQTT device are chosen from what arrives
  ownPage("mqtt", "mqtt.kind", "switch", "mqtt-new"),
  // a battery group is made of devices that are there already
  ownPage("battery-group", "battery.kind", "inverter", "battery-group-new"),
  // computed values need no connection
  ownPage("computed", "computed.kind", "service", "computed-new"),
]);

const sections = computed(() => kindSections(cards.value, wizard.kindQuery, language.value));
const open = (card: Card) => card.open();
</script>

<template>
  <div>
    <h2>{{ t("wizard.kind.title") }}</h2>
    <p class="help">{{ t("wizard.kind.lead") }}</p>
    <input
      v-model="wizard.kindQuery"
      class="search"
      type="search"
      autocomplete="off"
      :placeholder="t('wizard.kind.search')"
      :aria-label="t('wizard.kind.search')"
      data-test="wizard-search"
    />
    <section v-for="section in sections" :key="section.key">
      <h3>{{ t(`wizard.kind.section.${section.key}`) }}</h3>
      <div class="cards">
        <button
          v-for="card in section.cards"
          :key="card.id"
          class="card"
          type="button"
          :data-test="`kind-${card.id}`"
          @click="open(card)"
        >
          <b>{{ card.name }}</b>
          <span v-if="card.description">{{ card.description }}</span>
        </button>
      </div>
    </section>
    <p class="help nohit" role="status" data-test="wizard-no-hit">{{ sections.length === 0 ? t("wizard.kind.none") : "" }}</p>
    <!-- not among the offered ones: capture it and send it in, so that it can be added -->
    <div class="cards missing">
      <button class="card" type="button" data-test="kind-missing" @click="router.push({ name: 'missing-device' })">
        <b>{{ t("missing.card.title") }}</b>
        <span>{{ t("missing.card.help") }}</span>
      </button>
    </div>
  </div>
</template>

<style scoped>
.search {
  width: 100%;
  max-width: 26rem;
  margin-top: 14px;
}
h3 {
  margin: 20px 0 0;
  font-size: 14px;
  color: var(--fg-dim);
}
/* auto-fill: a section with one card keeps the width the others have */
.cards {
  display: grid;
  gap: 12px;
  grid-template-columns: repeat(auto-fill, minmax(220px, 1fr));
  margin-top: 10px;
}
.nohit:empty {
  margin: 0;
}
.missing {
  margin-top: 24px;
}
.card {
  display: flex;
  flex-direction: column;
  gap: 4px;
  text-align: left;
  border: 1px solid var(--line);
  background: var(--surface-2);
  border-radius: 10px;
  padding: 14px 16px;
  cursor: pointer;
  color: inherit;
}
.card:hover:not(:disabled) {
  border-color: var(--accent);
}
.card:disabled {
  opacity: 0.55;
  cursor: not-allowed;
}
.card span {
  font-size: 12.5px;
  color: var(--fg-dim);
}
/* it stands last and is easily overlooked: lightly tinted in the accent colour */
.missing .card {
  background: var(--accent-soft);
  border-color: var(--accent);
}
</style>
