<script setup lang="ts">
import { computed, ref } from "vue";
import type { ProfileCheckEntry, ProfileInUse, RawValues } from "../api/types";
import { pickCompared, type CompareRow } from "../compareChoice";
import type { DayStat } from "../dayReport";
import type { ProfileReportInput, Verdict } from "../profileReport";
import { useSession } from "../stores/session";
import { t } from "../text";
import ProfileFeedback from "./ProfileFeedback.vue";
import ProfileQuestion from "./ProfileQuestion.vue";

/**
 * The feedback on a profile from the list of devices. For a device whose unverified profile is
 * not confirmed, it asks first whether the device shows the same values; "yes" confirms the
 * profile and stores the record at the device (it restarts briefly, as at every change).
 */
const props = defineProps<{
  plugin: string;
  instance: string | null;
  /** The profile the device reads with; null: nothing to confirm. */
  inUse: ProfileInUse | null;
  /** Ask the question: the profile is unverified and not (any more) confirmed here. */
  ask: boolean;
  /** The device stands in the configuration file: an answer could not be stored. */
  fromFile: boolean;
  rows: CompareRow[];
  input: Omit<ProfileReportInput, "verdict" | "note">;
  initialVerdict: Verdict;
  /** The profile is verified: the report is about this device, not about verifying the profile. */
  verified?: boolean;
  loadRaws: () => Promise<RawValues>;
  loadDay: () => Promise<DayStat[]>;
}>();
const emit = defineEmits<{ close: [] }>();

const session = useSession();
const answered = ref(false);
// yes or no was given, even when the confirmation could not be stored: the report may follow
const replied = ref(false);
const busy = ref(false);
const saved = ref(false);
const failed = ref(false);
const verdict = ref<Verdict>(props.initialVerdict);
// the values as the question showed them: the live values may change before the answer
const shown = props.rows.slice();
// asked also for a device in the configuration file: the answer then only sets the verdict
const asking = computed(() => props.ask && props.inUse !== null && !answered.value);

async function confirm(inUse: ProfileInUse, instance: string): Promise<void> {
  busy.value = true;
  failed.value = false;
  try {
    const reply = await session.api.send<{ profile_check: ProfileCheckEntry }>("POST", "/api/v1/setup/profile-check", {
      plugin: props.plugin,
      profile: inUse.profile,
      variant: inUse.variant,
      compared: pickCompared(shown).map((row) => row.point),
      model: inUse.model,
      firmware: inUse.firmware,
    });
    const path = `/api/v1/integrations/${encodeURIComponent(instance)}`;
    // a change is accepted only on the active revision
    const { revision } = await session.api.get<{ revision: number | null }>(path);
    await session.api.send("PATCH", path, {
      base_revision: revision,
      changes: { profile_check: reply.profile_check },
    });
    saved.value = true;
    answered.value = true;
    verdict.value = "works";
  } catch {
    failed.value = true; // the device stays unconfirmed; the question stays
  }
  busy.value = false;
}

async function answer(given: "yes" | "no" | "later"): Promise<void> {
  if (given === "later") {
    emit("close");
    return;
  }
  replied.value = true;
  verdict.value = given === "yes" ? "works" : "fails";
  if (given === "yes" && props.inUse && props.instance && !props.fromFile) {
    await confirm(props.inUse, props.instance);
  } else {
    answered.value = true; // "no", or nothing to store: the answer only sets the verdict
  }
}
</script>

<template>
  <div>
    <div v-if="asking" class="ask">
      <ProfileQuestion :rows="shown" :busy="busy" @answer="answer" />
    </div>
    <p v-if="ask && fromFile" class="note" data-test="check-from-file">{{ t("devices.check.from_file") }}</p>
    <p v-if="failed" class="note bad" role="alert" data-test="check-failed">{{ t("devices.check.failed") }}</p>
    <p v-if="saved" class="note ok" role="status" data-test="check-saved">{{ t("devices.check.saved") }}</p>
    <!-- the report follows the answer: before it, a preset verdict could go out unread -->
    <ProfileFeedback
      v-if="!asking || replied"
      :input="input"
      :initial-verdict="verdict"
      :verified="verified"
      :load-raws="loadRaws"
      :load-day="loadDay"
      @close="emit('close')"
    />
  </div>
</template>

<style scoped>
.ask {
  margin-bottom: 12px;
}
</style>
