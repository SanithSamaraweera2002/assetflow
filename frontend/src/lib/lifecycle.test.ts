import { describe, expect, it } from "vitest";
import {
  ASSET_TRANSITIONS,
  TICKET_TRANSITIONS,
  ticketMoveLabel,
  ticketMoves,
} from "@/lib/lifecycle";
import { ticketStates } from "@/lib/schemas";

describe("ticket moves", () => {
  it("covers every state and closed is terminal", () => {
    expect(Object.keys(TICKET_TRANSITIONS).sort()).toEqual([...ticketStates].sort());
    expect(TICKET_TRANSITIONS.closed).toEqual([]);
  });

  it("gives staff every legal move", () => {
    expect(ticketMoves("new", "technician", false)).toEqual(["triaged", "closed"]);
    expect(ticketMoves("resolved", "admin", false)).toEqual(["in_progress", "closed"]);
  });

  it("limits requesters to their own tickets and their own moves", () => {
    expect(ticketMoves("new", "requester", true)).toEqual(["closed"]);
    expect(ticketMoves("waiting", "requester", true)).toEqual(["in_progress"]);
    expect(ticketMoves("in_progress", "requester", true)).toEqual([]);
    expect(ticketMoves("new", "requester", false)).toEqual([]);
  });

  it("offers auditors no moves", () => {
    expect(ticketMoves("new", "auditor", false)).toEqual([]);
  });

  it("labels moves by intent", () => {
    expect(ticketMoveLabel("waiting", "in_progress")).toBe("Resume work");
    expect(ticketMoveLabel("resolved", "in_progress")).toBe("Reopen");
    expect(ticketMoveLabel("resolved", "closed")).toBe("Accept and close");
  });
});

describe("asset moves", () => {
  it("never offers assigned as a plain transition target", () => {
    for (const targets of Object.values(ASSET_TRANSITIONS))
      expect(targets).not.toContain("assigned");
  });
});
