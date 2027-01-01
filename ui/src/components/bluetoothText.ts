/** Texts about Bluetooth devices that more than one step of the wizard shows. */
import { isOneOf } from "../guards";
import { t } from "../text";

const RADIO_PROBLEMS = ["bluetooth_missing", "bluetooth_service", "bluetooth_off", "bluetooth_denied"] as const;

/** What the person can do about a radio that cannot be used; "" for any other code. */
export function radioFix(code: string): string {
  return isOneOf(RADIO_PROBLEMS, code) ? t(`wizard.bluetooth.fix.${code}`) : "";
}

/** The end of a Bluetooth name tells batteries of one model apart; the whole name holds the
 * serial number. */
export function nameTail(name: string): string {
  return name.slice(-4);
}
