<script setup lang="ts">
import { computed } from "vue";
import SchemaForm from "../SchemaForm.vue";
import { useWizard } from "../../stores/wizard";

const props = defineProps<{ step: string }>();
const wizard = useWizard();

const declared = computed(() => wizard.formStep(props.step));
</script>

<template>
  <div v-if="declared">
    <h2>{{ declared.title }}</h2>
    <SchemaForm :fields="declared.fields" :model-value="wizard.settings" @update:model-value="wizard.settings = $event" />
  </div>
</template>
