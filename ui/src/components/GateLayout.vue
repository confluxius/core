<script setup lang="ts">
defineProps<{ heading: string; text: string }>();
</script>

<template>
  <div class="gate">
    <aside class="side">
      <div class="brand">
        <svg class="mark" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" aria-hidden="true">
          <path d="M3 7h9a4 4 0 0 1 4 4v1M3 17h9a4 4 0 0 0 4-4v-1M16 12h5" />
        </svg>
        confluxius
      </div>
      <div class="pitch">
        <h2>{{ heading }}</h2>
        <p>{{ text }}</p>
      </div>
      <svg class="flow" viewBox="0 0 340 90" fill="none" stroke="currentColor" stroke-width="1.5" aria-hidden="true">
        <path d="M0 20h90c20 0 20 25 40 25h60M0 70h90c20 0 20-25 40-25M190 45h50c20 0 20-25 40-25h60M190 45h50c20 0 20 25 40 25h60" />
        <circle cx="190" cy="45" r="5" class="node" stroke="none" />
      </svg>
    </aside>
    <main class="form-area">
      <div class="form"><slot /></div>
    </main>
  </div>
</template>

<style scoped>
.gate {
  min-height: 100vh;
  display: grid;
  grid-template-columns: minmax(0, 1fr) minmax(0, 1.05fr);
  background: var(--surface);
}
.side {
  background: var(--rail);
  color: var(--rail-fg);
  padding: 36px;
  display: flex;
  flex-direction: column;
  justify-content: space-between;
  gap: 30px;
  overflow: hidden;
  padding-top: max(36px, env(safe-area-inset-top, 0px));
}
.brand {
  display: flex;
  align-items: center;
  gap: 10px;
  font-weight: 700;
  font-size: 17px;
  letter-spacing: 0.02em;
}
.mark {
  width: 22px;
  height: 22px;
  color: var(--accent);
}
.pitch h2 {
  font-size: 30px;
  line-height: 1.15;
  margin: 0;
  letter-spacing: -0.02em;
  max-width: 14ch;
}
.pitch p {
  color: var(--rail-dim);
  max-width: 34ch;
  margin: 12px 0 0;
}
.flow {
  width: 100%;
  max-width: 340px;
  height: auto;
  color: var(--rail-dim);
}
.node {
  fill: var(--accent);
}
.form-area {
  display: flex;
  align-items: center;
  padding: 24px;
}
.form {
  width: 100%;
  max-width: 460px;
  margin: 0 auto;
  display: flex;
  flex-direction: column;
  gap: 16px;
}
@media (max-width: 760px) {
  .gate {
    grid-template-columns: minmax(0, 1fr);
    min-height: 0;
  }
  .side {
    padding: 20px 16px;
    gap: 12px;
  }
  .pitch h2 {
    font-size: 22px;
    max-width: none;
  }
  .flow {
    display: none;
  }
  .form-area {
    padding: 24px 16px 32px;
  }
}
</style>
