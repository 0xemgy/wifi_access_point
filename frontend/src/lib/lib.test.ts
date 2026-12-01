import { describe, expect, it } from "vitest";

import type { ApplyStatus } from "../api/types";
import { applyStateLabel, bandLabel, formatBytes, formatDuration, signalBars } from "./format";
import { passphraseProblem, ssidProblem } from "./validation";

const status = (over: Partial<ApplyStatus>): ApplyStatus => ({
  phase: "idle", last_result: "none", message: "", revision_id: null, started_at: null, finished_at: null,
  issues: [], ...over,
});

describe("format", () => {
  it("formats durations", () => {
    expect(formatDuration(5)).toBe("5 s");
    expect(formatDuration(125)).toBe("2 min");
    expect(formatDuration(3 * 3600 + 120)).toBe("3 h 2 min");
    expect(formatDuration(2 * 86400 + 3600)).toBe("2 d 1 h");
    expect(formatDuration(-4)).toBe("0 s");
  });

  it("formats bytes", () => {
    expect(formatBytes(500)).toBe("500 B");
    expect(formatBytes(1536)).toBe("1.5 KB");
    expect(formatBytes(50 * 1024 * 1024)).toBe("50 MB");
  });

  it("maps signal strength to bars", () => {
    expect(signalBars(-40)).toBe(4);
    expect(signalBars(-60)).toBe(3);
    expect(signalBars(-70)).toBe(2);
    expect(signalBars(-80)).toBe(1);
    expect(signalBars(-92)).toBe(0);
    expect(signalBars(null)).toBe(0);
  });

  it("labels bands", () => {
    expect(bandLabel("2g")).toBe("2.4 GHz");
    expect(bandLabel("5g")).toBe("5 GHz");
  });

  it("maps the apply workflow to the states required by the specification", () => {
    expect(applyStateLabel(status({ phase: "validating" }))?.label).toBe("Configuration being validated");
    expect(applyStateLabel(status({ phase: "applying" }))?.label).toBe("Configuration being applied");
    expect(applyStateLabel(status({ last_result: "rolled_back" }))).toEqual({ label: "Rollback performed", tone: "warning" });
    expect(applyStateLabel(status({ last_result: "rollback_failed" }))?.label).toBe("Error applying configuration");
    expect(applyStateLabel(status({ last_result: "failed" }))?.tone).toBe("danger");
    expect(applyStateLabel(status({}))).toBeNull();
  });
});

describe("validation", () => {
  it("checks SSIDs like the backend", () => {
    expect(ssidProblem("Home")).toBeNull();
    expect(ssidProblem("")).not.toBeNull();
    expect(ssidProblem("x".repeat(32))).toBeNull();
    expect(ssidProblem("x".repeat(33))).not.toBeNull();
    expect(ssidProblem("ä".repeat(17))).not.toBeNull(); // 34 bytes
    expect(ssidProblem("a\nb")).not.toBeNull();
  });

  it("checks WPA passphrases like the backend", () => {
    expect(passphraseProblem("12345678")).toBeNull();
    expect(passphraseProblem("1234567")).not.toBeNull();
    expect(passphraseProblem("x".repeat(64))).not.toBeNull();
    expect(passphraseProblem("passwörter")).not.toBeNull();
    expect(passphraseProblem("with space and #!")).toBeNull();
  });
});
