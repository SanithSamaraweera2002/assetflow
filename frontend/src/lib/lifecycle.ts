import type { AssetState, Role, TicketState } from "@/lib/schemas";

/** Mirrors the server tables for UX only; the API is the authority and re-checks every move. */
export const TICKET_TRANSITIONS: Record<TicketState, TicketState[]> = {
  new: ["triaged", "closed"],
  triaged: ["in_progress", "closed"],
  in_progress: ["waiting", "resolved"],
  waiting: ["in_progress"],
  resolved: ["in_progress", "closed"],
  closed: [],
};

const REQUESTER_MOVES = new Set([
  "waiting>in_progress",
  "resolved>in_progress",
  "resolved>closed",
  "new>closed",
  "triaged>closed",
]);

export function ticketMoves(from: TicketState, role: Role, isOwner: boolean): TicketState[] {
  if (role === "admin" || role === "technician") return TICKET_TRANSITIONS[from];
  if (role === "requester" && isOwner) {
    return TICKET_TRANSITIONS[from].filter((to) => REQUESTER_MOVES.has(`${from}>${to}`));
  }
  return [];
}

export function ticketMoveLabel(from: TicketState, to: TicketState): string {
  if (to === "triaged") return "Triage";
  if (to === "in_progress")
    return from === "waiting" ? "Resume work" : from === "resolved" ? "Reopen" : "Start work";
  if (to === "waiting") return "Wait for requester";
  if (to === "resolved") return "Mark resolved";
  return from === "resolved" ? "Accept and close" : "Close";
}

/** Moves available as plain transitions; entering or leaving `assigned` uses assign/return. */
export const ASSET_TRANSITIONS: Record<AssetState, AssetState[]> = {
  procured: ["in_stock", "retired"],
  in_stock: ["in_repair", "retired"],
  assigned: [],
  in_repair: ["in_stock", "retired"],
  retired: ["disposed"],
  disposed: [],
};
