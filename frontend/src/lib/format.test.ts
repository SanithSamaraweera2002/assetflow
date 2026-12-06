import { describe, expect, it } from "vitest";
import { formatDuration, formatMoney, formatPercent, humanize, initials } from "@/lib/format";

describe("format", () => {
  it("humanizes enum values", () => expect(humanize("in_progress")).toBe("In progress"));
  it("formats durations at the right granularity", () => {
    expect(formatDuration(45)).toBe("45s");
    expect(formatDuration(3725)).toBe("1h 2m");
    expect(formatDuration(90000)).toBe("1d 1h");
    expect(formatDuration(-5)).toBe("0s");
  });
  it("formats money and percentages", () => {
    expect(formatMoney(1234.5)).toBe("$1,234.50");
    expect(formatPercent(0.3333)).toBe("33.3%");
  });
  it("builds initials", () => expect(initials("ada lovelace byron")).toBe("AL"));
});
