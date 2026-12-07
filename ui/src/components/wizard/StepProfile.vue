<script setup lang="ts">
import { computed } from "vue";
import type { SetupProfile } from "../../api/types";
import { useWizard } from "../../stores/wizard";
import { t } from "../../text";

const wizard = useWizard();

/** The profiles in groups, each group where its first profile stands. The profiles without a
 * group are one group without a heading, where the first of them stands. */
const groups = computed(() => {
  const found: { name: string; profiles: SetupProfile[] }[] = [];
  for (const profile of wizard.plugin?.profiles ?? []) {
    const name = profile.group ?? "";
    const group = found.find((g) => g.name === name);
    if (group) group.profiles.push(profile);
    else found.push({ name, profiles: [profile] });
  }
  return found;
});

function title(profile: SetupProfile): string {
  return profile.title || [profile.manufacturer, profile.model].filter(Boolean).join(" ");
}
</script>

<template>
  <div>
    <h2 id="profile-title">{{ t("wizard.profile.title") }}</h2>
    <p>{{ t("wizard.profile.lead") }}</p>
    <div role="radiogroup" aria-labelledby="profile-title">
    <fieldset v-for="group in groups" :key="group.name" class="group" data-test="profile-group">
      <legend v-if="group.name">{{ group.name }}</legend>
      <label
        v-for="profile in group.profiles"
        :key="profile.key"
        class="choice"
        :data-test="`profile-row-${profile.key}`"
      >
        <input
          type="radio"
          name="profile"
          :value="profile.key"
          :checked="wizard.profile === profile.key"
          :data-test="`profile-${profile.key}`"
          @change="wizard.chooseProfile(profile.key)"
        />
        <span class="text">
          <b>{{ title(profile) }}</b>
          <span
            v-if="profile.verification === 'unverified'"
            class="tag"
            :data-test="`profile-unverified-${profile.key}`"
            >{{ t("wizard.profile.unverified") }}</span
          >
          <span v-if="profile.hint" class="hint">{{ profile.hint }}</span>
        </span>
      </label>
    </fieldset>
    </div>
  </div>
</template>

<style scoped>
.group {
  margin: 0 0 14px;
  border: 1px solid var(--line);
  border-radius: 8px;
  padding: 8px 12px 10px;
}
legend {
  padding: 0 6px;
  color: var(--fg-dim);
  font-size: 13px;
}
.choice {
  display: flex;
  gap: 10px;
  align-items: flex-start;
  padding: 6px 0;
  cursor: pointer;
}
.choice input {
  width: auto;
  margin-top: 3px;
  flex: none;
}
.text {
  display: grid;
  gap: 2px;
}
.hint {
  color: var(--fg-dim);
  font-size: 13px;
}
.tag {
  justify-self: start;
  font-size: 12px;
  color: var(--warn);
}
</style>
