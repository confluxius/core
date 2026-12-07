<script setup lang="ts">
import ControlSwitch from "../components/ControlSwitch.vue";
import MasterEditor from "../components/MasterEditor.vue";
import { useControl } from "../stores/control";
import { t } from "../text";

const control = useControl();
</script>

<template>
  <div class="narrow">
    <h1>{{ t("master.title") }}</h1>
    <p class="lead">{{ t("master.lead") }}</p>
    <MasterEditor @saved="control.load()" />
    <ControlSwitch />
  </div>
</template>

<style scoped>
.narrow {
  max-width: 780px;
}
</style>
