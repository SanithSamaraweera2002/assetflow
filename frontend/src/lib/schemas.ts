import { z } from "zod";

export const roles = ["admin", "technician", "requester", "auditor"] as const;
export const assetTypes = ["laptop", "peripheral", "license"] as const;
export const assetStates = [
  "procured",
  "in_stock",
  "assigned",
  "in_repair",
  "retired",
  "disposed",
] as const;
export const ticketStates = [
  "new",
  "triaged",
  "in_progress",
  "waiting",
  "resolved",
  "closed",
] as const;
export const priorities = ["critical", "high", "medium", "low"] as const;
export const categories = ["hardware", "software", "access", "network", "other"] as const;

export type Role = (typeof roles)[number];
export type AssetState = (typeof assetStates)[number];
export type TicketState = (typeof ticketStates)[number];
export type Priority = (typeof priorities)[number];

const ts = z.string();

export const user = z.object({
  id: z.string(),
  email: z.string(),
  display_name: z.string(),
  role: z.enum(roles),
  is_active: z.boolean(),
  version: z.number(),
  created_at: ts,
  updated_at: ts,
});
export type User = z.infer<typeof user>;

export const tokenResponse = z.object({
  access_token: z.string(),
  expires_in: z.number(),
  user,
});

export const page = <T extends z.ZodType>(item: T) =>
  z.object({ items: z.array(item), next_cursor: z.string().nullable() });

export const asset = z.object({
  id: z.string(),
  tag: z.string(),
  name: z.string(),
  type: z.enum(assetTypes),
  state: z.enum(assetStates),
  serial: z.string().nullable(),
  purchase_date: z.string(),
  purchase_cost: z.coerce.number(),
  salvage_value: z.coerce.number(),
  useful_life_months: z.number(),
  warranty_end: z.string().nullable(),
  license_seats: z.number().nullable(),
  assigned_to: z.string().nullable(),
  version: z.number(),
  created_at: ts,
  updated_at: ts,
});
export type Asset = z.infer<typeof asset>;

export const assetHistory = z.object({
  id: z.string(),
  from_state: z.enum(assetStates).nullable(),
  to_state: z.enum(assetStates),
  actor_id: z.string(),
  reason: z.string().nullable(),
  occurred_at: ts,
});

export const clock = z.object({
  target: z.enum(["response", "resolution"]),
  state: z.enum(["pending", "running", "paused", "stopped"]),
  due_at: z.string().nullable(),
  remaining_seconds: z.number(),
  breached_at: z.string().nullable(),
});
export type Clock = z.infer<typeof clock>;

export const ticket = z.object({
  id: z.string(),
  number: z.number(),
  number_label: z.string(),
  requester_id: z.string(),
  assignee_id: z.string().nullable(),
  asset_id: z.string().nullable(),
  team_id: z.string().nullable(),
  title: z.string(),
  description: z.string(),
  category: z.enum(categories),
  priority: z.enum(priorities),
  state: z.enum(ticketStates),
  resolved_at: z.string().nullable(),
  closed_at: z.string().nullable(),
  version: z.number(),
  created_at: ts,
  updated_at: ts,
  sla: z.array(clock),
});
export type Ticket = z.infer<typeof ticket>;

export const ticketEvent = z.object({
  id: z.string(),
  from_state: z.enum(ticketStates).nullable(),
  to_state: z.enum(ticketStates),
  actor_id: z.string(),
  reason: z.string().nullable(),
  occurred_at: ts,
});

export const comment = z.object({
  id: z.string(),
  ticket_id: z.string(),
  author_id: z.string(),
  body: z.string(),
  visibility: z.enum(["public", "internal"]),
  created_at: ts,
});

export const notification = z.object({
  id: z.string(),
  kind: z.string(),
  ticket_id: z.string().nullable(),
  message: z.string(),
  created_at: ts,
  read_at: z.string().nullable(),
});

export const auditEntry = z.object({
  seq: z.number(),
  id: z.string(),
  occurred_at: ts,
  actor_id: z.string().nullable(),
  action: z.string(),
  resource_type: z.string(),
  resource_id: z.string(),
  details: z.record(z.string(), z.unknown()),
});

export const verify = z.object({
  ok: z.boolean(),
  checked: z.number(),
  first_broken_seq: z.number().nullable().optional(),
  reason: z.string().nullable().optional(),
});

export const policy = z.object({
  priority: z.enum(priorities),
  response_minutes: z.number(),
  resolution_minutes: z.number(),
});

export const calendar = z.object({
  tz: z.string(),
  weekly_hours: z.record(z.string(), z.array(z.array(z.string()))),
  holidays: z.array(z.unknown()),
  version: z.number().optional(),
});

export const stateCount = z.object({ type: z.string(), state: z.string(), count: z.number() });
export const volumePoint = z.object({ day: z.string(), created: z.number(), resolved: z.number() });
export const slaRow = z.object({
  priority: z.string(),
  target: z.string(),
  total: z.number(),
  breached: z.number(),
  breach_rate: z.number(),
});
export const mttrRow = z.object({
  priority: z.string(),
  resolved: z.number(),
  wall_clock_seconds: z.number(),
  business_seconds: z.number().nullable(),
});
export const warranty = z.object({
  as_of: z.string(),
  expired: z.number(),
  upcoming: z.array(z.object({ month: z.string(), count: z.number() })),
});
export const depreciation = z.object({
  as_of: z.string(),
  rows: z.array(
    z.object({
      type: z.string(),
      assets: z.number(),
      cost: z.coerce.number(),
      accumulated: z.coerce.number(),
      book_value: z.coerce.number(),
    }),
  ),
  total_cost: z.coerce.number(),
  total_accumulated: z.coerce.number(),
  total_book_value: z.coerce.number(),
});
export const utilisationRow = z.object({
  type: z.string(),
  assigned: z.number(),
  available: z.number(),
  utilisation: z.number(),
});

export const suggestion = z.object({
  id: z.string(),
  ticket_id: z.string(),
  category: z.enum(categories),
  priority: z.enum(priorities),
  assignee_id: z.string().nullable(),
  confidence: z.number(),
  rationale: z.string(),
  source: z.enum(["llm", "rules", "rules_fallback"]),
  fallback_reason: z.string().nullable(),
  status: z.enum(["pending", "accepted", "rejected"]),
  created_at: ts,
  decided_at: ts.nullable(),
});
export type Suggestion = z.infer<typeof suggestion>;

export const team = z.object({
  id: z.string(),
  name: z.string(),
  description: z.string(),
  version: z.number(),
  member_ids: z.array(z.string()),
  created_at: ts,
  updated_at: ts,
});
export type Team = z.infer<typeof team>;

export const maintenanceKinds = ["repair", "maintenance", "inspection"] as const;
export const maintenanceRecord = z.object({
  id: z.string(),
  asset_id: z.string(),
  kind: z.enum(maintenanceKinds),
  description: z.string(),
  outcome: z.string().nullable(),
  cost: z.coerce.number().nullable(),
  opened_by: z.string(),
  opened_at: ts,
  closed_by: z.string().nullable(),
  closed_at: z.string().nullable(),
});
export type MaintenanceRecord = z.infer<typeof maintenanceRecord>;

export const seats = z.object({
  asset_id: z.string(),
  total: z.number(),
  used: z.number(),
  holders: z.array(
    z.object({ id: z.string(), user_id: z.string(), assigned_by: z.string(), assigned_at: ts }),
  ),
});
export type Seats = z.infer<typeof seats>;
