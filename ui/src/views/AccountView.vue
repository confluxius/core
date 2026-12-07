<script setup lang="ts">
import { onMounted } from "vue";
import PasswordChange from "../components/PasswordChange.vue";
import TokenAdmin from "../components/TokenAdmin.vue";
import UserAdmin from "../components/UserAdmin.vue";
import { useSession } from "../stores/session";
import { t } from "../text";

const session = useSession();

onMounted(async () => {
  if (session.name === null && session.role !== null) await session.loadRole();
});
</script>

<template>
  <div class="narrow">
    <h1>{{ t("account.title") }}</h1>
    <p class="lead">{{ t("account.lead") }}</p>
    <PasswordChange />
    <UserAdmin v-if="session.role === 'operator'" />
    <TokenAdmin v-if="session.role === 'operator'" />
  </div>
</template>

<style scoped>
.narrow {
  max-width: 780px;
}
</style>
