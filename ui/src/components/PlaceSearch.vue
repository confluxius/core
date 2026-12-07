<script setup lang="ts">
import { ref } from "vue";
import { ApiError } from "../api/client";
import { useSession } from "../stores/session";
import { language, t, translateError } from "../text";

interface Place {
  name: string;
  latitude: number;
  longitude: number;
}

const props = defineProps<{ disabled: boolean }>();
const emit = defineEmits<{ pick: [place: { latitude: number; longitude: number }] }>();

const session = useSession();
const query = ref("");
const hits = ref<Place[]>([]);
const error = ref("");
const busy = ref(false);

async function search(): Promise<void> {
  const text = query.value.trim();
  if (busy.value || text === "") return;
  busy.value = true;
  error.value = "";
  hits.value = [];
  try {
    const answer = await session.api.send<{ items: Place[] }>("POST", "/api/v1/system/geocode", {
      query: text,
      language: language.value,
    });
    hits.value = answer.items;
  } catch (caught) {
    if (!(caught instanceof ApiError)) throw caught;
    error.value = translateError(caught);
  } finally {
    busy.value = false;
  }
}

function pick(place: Place): void {
  if (props.disabled) return;
  emit("pick", { latitude: place.latitude, longitude: place.longitude });
  hits.value = [];
}
</script>

<template>
  <div class="place">
    <label for="place-query">{{ t("master.place.label") }}</label>
    <div class="line">
      <input
        id="place-query"
        v-model="query"
        maxlength="100"
        :disabled="disabled"
        data-test="place-query"
        @keydown.enter.prevent="search"
      />
      <button
        class="btn small"
        type="button"
        :disabled="disabled || busy"
        data-test="place-search"
        @click="search"
      >
        {{ t("master.place.button") }}
      </button>
    </div>
    <span class="help" data-test="place-hint">{{ t("master.place.hint") }}</span>
    <span v-if="busy" class="help" role="status" data-test="place-busy">{{ t("master.place.busy") }}</span>
    <span v-if="error" class="err" role="alert" data-test="place-error">{{ error }}</span>
    <template v-if="hits.length && !disabled">
      <ul class="hits">
        <li v-for="(place, index) in hits" :key="index">
          <button class="btn small" type="button" :data-test="`place-hit-${index}`" @click="pick(place)">
            {{ place.name }}
          </button>
        </li>
      </ul>
      <span class="help" data-test="place-credit">{{ t("master.place.credit") }}</span>
    </template>
  </div>
</template>

<style scoped>
.place {
  grid-column: 1 / -1;
  display: flex;
  flex-direction: column;
  gap: 5px;
  min-width: 0;
}
.line {
  display: flex;
  gap: 8px;
}
.line input {
  flex: 1 1 auto;
  min-width: 0;
}
.line .btn {
  flex: none;
  white-space: nowrap;
}
.hits {
  list-style: none;
  margin: 0;
  padding: 0;
  display: flex;
  flex-direction: column;
  gap: 4px;
}
.hits .btn {
  width: 100%;
  text-align: left;
}
</style>
