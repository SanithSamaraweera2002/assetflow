import { Badge } from "@/components/ui/badge";
import { humanize } from "@/lib/format";

type Tone = "neutral" | "primary" | "success" | "warning" | "danger" | "info" | "outline";

/** One mapping from domain value to colour keeps every table and detail page consistent. */
const TONES: Record<string, Tone> = {
  // asset states
  procured: "neutral",
  in_stock: "info",
  assigned: "primary",
  in_repair: "warning",
  retired: "neutral",
  disposed: "neutral",
  // ticket states
  new: "info",
  triaged: "primary",
  in_progress: "primary",
  waiting: "warning",
  resolved: "success",
  closed: "neutral",
  // priorities
  critical: "danger",
  high: "warning",
  medium: "info",
  low: "neutral",
  // roles
  admin: "primary",
  technician: "info",
  requester: "neutral",
  auditor: "warning",
  // sla clock
  running: "info",
  paused: "warning",
  stopped: "neutral",
  pending: "neutral",
  active: "success",
  inactive: "neutral",
};

export function StatusBadge({ value, label }: { value: string; label?: string }) {
  return <Badge tone={TONES[value] ?? "neutral"}>{label ?? humanize(value)}</Badge>;
}
