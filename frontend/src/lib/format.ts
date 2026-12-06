import { format, formatDistanceToNowStrict, parseISO } from "date-fns";

export const humanize = (value: string) =>
  value.replace(/_/g, " ").replace(/^\w/, (c) => c.toUpperCase());

export function formatDate(value: string | null | undefined) {
  if (!value) return "—";
  return format(parseISO(value), "d MMM yyyy");
}

export function formatDateTime(value: string | null | undefined) {
  if (!value) return "—";
  return format(parseISO(value), "d MMM yyyy, HH:mm");
}

export function timeAgo(value: string) {
  return `${formatDistanceToNowStrict(parseISO(value))} ago`;
}

const money = new Intl.NumberFormat("en-US", {
  style: "currency",
  currency: "USD",
  maximumFractionDigits: 2,
});
export const formatMoney = (value: number) => money.format(value);

export const formatPercent = (ratio: number) => `${(ratio * 100).toFixed(1)}%`;

/** 3725 -> "1h 2m". Used for SLA remaining time and MTTR. */
export function formatDuration(totalSeconds: number) {
  const s = Math.max(0, Math.round(totalSeconds));
  const d = Math.floor(s / 86400);
  const h = Math.floor((s % 86400) / 3600);
  const m = Math.floor((s % 3600) / 60);
  if (d > 0) return `${d}d ${h}h`;
  if (h > 0) return `${h}h ${m}m`;
  if (m > 0) return `${m}m`;
  return `${s}s`;
}

export const initials = (name: string) =>
  name
    .split(/\s+/)
    .filter(Boolean)
    .slice(0, 2)
    .map((p) => p[0]?.toUpperCase())
    .join("");
