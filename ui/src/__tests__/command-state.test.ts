import { beforeEach, describe, expect, it } from "vitest";
import {
  actionLabel,
  FINAL,
  outcomeText,
  phaseOf,
  reasonText,
} from "../stores/commandState";
import type { CommandStateName } from "../api/types";
import { language } from "../text";

beforeEach(() => {
  language.value = "de";
});

describe("command state in plain words", () => {
  it.each<CommandStateName>(["requested", "validated", "queued", "sent", "pending_confirmation"])(
    "%s is open",
    (state) => {
      expect(phaseOf(state)).toBe("open");
      expect(FINAL.has(state)).toBe(false);
    },
  );

  it("unknown counts as unconfirmed and rejected as failed", () => {
    expect(phaseOf("unknown")).toBe("unconfirmed");
    expect(phaseOf("rejected")).toBe("failed");
    expect(phaseOf("confirmed")).toBe("confirmed");
    expect(phaseOf("unconfirmed")).toBe("unconfirmed");
    expect(phaseOf("failed")).toBe("failed");
    const finished: CommandStateName[] = ["confirmed", "unconfirmed", "failed", "rejected", "unknown"];
    for (const s of finished) {
      expect(FINAL.has(s)).toBe(true);
    }
  });

  it("too_soon names the wait in whole seconds", () => {
    expect(reasonText("too_soon", 4.2)).toContain("5 s");
  });

  it("an unknown reason shows its code and no reason shows nothing", () => {
    expect(reasonText("brand_new")).toBe("brand_new");
    expect(reasonText(null)).toBe("");
  });

  it("says what a stop, a deadline and a pulse on a running relay mean", () => {
    expect(reasonText("stopped")).toBe("Durch Stopp beendet");
    expect(reasonText("write_deadline")).toBe("Gerät war 10 s lang nicht frei, nichts gesendet");
    expect(reasonText("relay_on")).toBe("Relais ist schon eingeschaltet, Auslösen nicht möglich");
    expect(reasonText("state_unknown")).toBe("Zustand des Relais nicht lesbar, nichts gesendet");
  });

  it("a confirmed button says accepted, a confirmed value says nothing", () => {
    expect(outcomeText("confirmed", true, null, null)).toBe("vom Gerät angenommen");
    expect(outcomeText("confirmed", false, null, null)).toBe("");
  });

  it("never says done while a command is only open", () => {
    expect(outcomeText("open", false, null, null)).toBe("wird ausgeführt");
    expect(outcomeText("open", true, null, null)).toBe("wird ausgeführt");
  });

  it("unconfirmed, failed and lost have their own words", () => {
    expect(outcomeText("unconfirmed", false, null, null)).toBe("keine Bestätigung – bitte am Gerät prüfen");
    expect(outcomeText("failed", false, "control_off", null)).toBe("Steuerung ist ausgeschaltet");
    expect(outcomeText("lost", false, null, null)).toBe("unklar, ob gesendet – siehe Befehlsprotokoll");
  });

  it("labels every action", () => {
    expect(actionLabel("state", "1")).toBe("Ein");
    expect(actionLabel("state", "0")).toBe("Aus");
    expect(actionLabel("pulse", "1")).toBe("Auslösen");
    expect(actionLabel("up", "1")).toBe("Auf");
    expect(actionLabel("down", "1")).toBe("Ab");
    expect(actionLabel("stop", "1")).toBe("Stopp");
    expect(actionLabel("position", "40")).toBe("Position 40 %");
    expect(actionLabel("level", "70")).toBe("Helligkeit 70 %");
    expect(actionLabel(null, "17")).toBe("17");
  });
});
