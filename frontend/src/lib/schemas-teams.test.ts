import { describe, expect, it } from "vitest";
import { maintenanceRecord, seats, team } from "@/lib/schemas";

describe("teams, maintenance and seats responses", () => {
  it("parses a team with its members", () => {
    const t = team.parse({
      id: "t1",
      name: "Service desk",
      description: "",
      version: 2,
      member_ids: ["u1", "u2"],
      created_at: "2026-12-06T10:00:00Z",
      updated_at: "2026-12-06T10:00:00Z",
    });
    expect(t.member_ids).toHaveLength(2);
  });

  it("reads a decimal cost sent as a string and allows an open record", () => {
    const base = {
      id: "m1",
      asset_id: "a1",
      kind: "repair",
      description: "Cracked screen",
      outcome: null,
      opened_by: "u1",
      opened_at: "2026-12-06T10:00:00Z",
      closed_by: null,
      closed_at: null,
    };
    expect(maintenanceRecord.parse({ ...base, cost: "35.50" }).cost).toBe(35.5);
    expect(maintenanceRecord.parse({ ...base, cost: null }).cost).toBeNull();
  });

  it("rejects an unknown maintenance kind", () => {
    expect(() =>
      maintenanceRecord.parse({
        id: "m1",
        asset_id: "a1",
        kind: "demolition",
        description: "x",
        outcome: null,
        cost: null,
        opened_by: "u1",
        opened_at: "2026-12-06T10:00:00Z",
        closed_by: null,
        closed_at: null,
      }),
    ).toThrow();
  });

  it("parses seat usage", () => {
    const s = seats.parse({
      asset_id: "a1",
      total: 3,
      used: 1,
      holders: [
        { id: "s1", user_id: "u1", assigned_by: "u2", assigned_at: "2026-12-06T10:00:00Z" },
      ],
    });
    expect(s.total - s.used).toBe(2);
  });
});
