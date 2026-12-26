import type { CommandStateName, OutputAction } from "../api/types";
import { t } from "../text";

/** How far a command has come, for the one line the user reads. */
export type Phase = "open" | "confirmed" | "unconfirmed" | "failed";

/** The states after which nothing changes any more. */
export const FINAL: ReadonlySet<CommandStateName> = new Set<CommandStateName>([
  "confirmed",
  "unconfirmed",
  "failed",
  "rejected",
  "unknown",
]);

export function phaseOf(state: CommandStateName): Phase {
  switch (state) {
    case "confirmed":
      return "confirmed";
    case "unconfirmed":
    case "unknown":
      return "unconfirmed";
    case "failed":
    case "rejected":
      return "failed";
    default:
      return "open";
  }
}

/** Every reason the platform and the plugins name today; each has a text in both languages. */
export const KNOWN_REASONS: readonly string[] = [
  "unknown_entity",
  "control_off",
  "point_not_writable",
  "output_not_released",
  "role_forbidden",
  "invalid_setpoint",
  "out_of_range",
  "bad_step",
  "bad_value",
  "on_not_allowed",
  "conflict",
  "queue_full",
  "too_soon",
  "commands_unavailable",
  "stopped",
  "cancelled",
  "restart",
  "no_executor",
  "device_unavailable",
  "write_refused",
  "write_target_mismatch",
  "timeout",
  "executor_error",
  "internal_error",
  "no_readback",
  "unchanged",
  "superseded",
  "not_checkable",
  "reconciled_match",
  "reconciled_differs",
  "auth_failed",
  "auth_required",
  "device_changed",
  "device_rejected",
  "device_rejected_function",
  "device_rejected_address",
  "device_rejected_value",
  "device_unhealthy",
  "value_not_representable",
  "device_unknown",
  "point_unknown",
  "rate_limited",
  "value_invalid",
  "relay_on",
  "state_unknown",
  "write_deadline",
  "entity_gone",
  "confirmation_required",
];

/** The reason in words; an unknown code is shown as it is, no reason as nothing. */
export function reasonText(reason: string | null, retryAfter?: number | null): string {
  if (reason === null || reason === "") return "";
  if (!KNOWN_REASONS.includes(reason)) return reason;
  const seconds = Math.max(1, Math.ceil(retryAfter ?? 1));
  return t(`command.reason.${reason}`, { seconds });
}

/** The one line under an output: never "done" before the device has said so. */
export function outcomeText(
  phase: Phase | "lost",
  button: boolean,
  reason: string | null,
  retryAfter: number | null,
): string {
  switch (phase) {
    case "open":
      return t("command.outcome.open");
    case "confirmed":
      if (reason !== null && reason !== "") return reasonText(reason, retryAfter);
      return button ? t("command.outcome.accepted") : "";
    case "unconfirmed":
      return t("command.outcome.unconfirmed");
    case "failed":
      return reasonText(reason, retryAfter);
    case "lost":
      return t("command.outcome.lost");
  }
}

/** What a button or a sent value is called ("Ein", "Auslösen", "Position 40 %"). */
export function actionLabel(action: OutputAction | null, setpoint: string): string {
  switch (action) {
    case "state":
      return t(setpoint === "1" ? "command.action.state_on" : "command.action.state_off");
    case "pulse":
    case "up":
    case "down":
    case "stop":
      return t(`command.action.${action}`);
    case "level":
    case "position":
      return t(`command.action.${action}`, { value: setpoint });
    default:
      return setpoint;
  }
}

/** The state of a command in words, for the log. */
export function stateText(state: CommandStateName): string {
  return t(`command.state.${state}`);
}
