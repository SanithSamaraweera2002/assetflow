import { Wrench } from "lucide-react";
import { useState } from "react";
import { useAuth } from "@/auth/auth";
import { StatusBadge } from "@/components/status-badge";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import { Textarea } from "@/components/ui/textarea";
import { api } from "@/lib/api";
import { useDirectory } from "@/lib/directory";
import { formatMoney, humanize, timeAgo } from "@/lib/format";
import { useAction, useMaintenance, useSeats } from "@/lib/queries";
import {
  maintenanceKinds,
  maintenanceRecord,
  seats as seatsSchema,
  type Asset,
  type MaintenanceRecord,
} from "@/lib/schemas";

type Kind = (typeof maintenanceKinds)[number];

function CloseForm({ assetId, record }: { assetId: string; record: MaintenanceRecord }) {
  const [outcome, setOutcome] = useState<"repaired" | "unrepairable">("repaired");
  const [cost, setCost] = useState("");
  const [notes, setNotes] = useState("");
  const close = useAction(
    () =>
      api(`/assets/${assetId}/maintenance/${record.id}/close`, {
        method: "POST",
        schema: maintenanceRecord,
        body: {
          outcome: record.kind === "repair" ? outcome : undefined,
          cost: cost === "" ? undefined : cost,
          notes: notes.trim() || undefined,
        },
      }),
    {
      invalidate: [["asset", assetId], ["assets"], ["report"]],
      success: "Maintenance closed",
    },
  );
  return (
    <div className="mt-3 grid gap-2 rounded-md border p-3">
      {record.kind === "repair" && (
        <Select value={outcome} onValueChange={(v) => setOutcome(v as typeof outcome)}>
          <SelectTrigger aria-label="Outcome">
            <SelectValue />
          </SelectTrigger>
          <SelectContent>
            <SelectItem value="repaired">Repaired: back to stock</SelectItem>
            <SelectItem value="unrepairable">Unrepairable: retire</SelectItem>
          </SelectContent>
        </Select>
      )}
      <Input
        aria-label="Cost"
        inputMode="decimal"
        placeholder="Cost (optional)"
        value={cost}
        onChange={(e) => setCost(e.target.value)}
      />
      <Textarea
        aria-label="Notes"
        placeholder="Notes (optional)"
        value={notes}
        onChange={(e) => setNotes(e.target.value)}
      />
      <Button size="sm" disabled={close.isPending} onClick={() => close.mutate(undefined)}>
        {close.isPending ? "Closing…" : "Close record"}
      </Button>
    </div>
  );
}

export function MaintenancePanel({ asset }: { asset: Asset }) {
  const { can } = useAuth();
  const { name } = useDirectory();
  const write = can("admin", "technician");
  const list = useMaintenance(asset.id);
  const [kind, setKind] = useState<Kind>("inspection");
  const [description, setDescription] = useState("");
  const [closing, setClosing] = useState<string | null>(null);
  const open = (list.data ?? []).find((r) => r.closed_at === null);
  const create = useAction(
    () =>
      api(`/assets/${asset.id}/maintenance`, {
        method: "POST",
        schema: maintenanceRecord,
        body: { kind, description },
      }),
    {
      invalidate: [["asset", asset.id], ["assets"], ["report"]],
      success: "Maintenance opened",
      onSuccess: () => setDescription(""),
    },
  );
  const canOpen = write && !open && ["in_stock", "assigned", "in_repair"].includes(asset.state);
  return (
    <Card>
      <CardHeader>
        <CardTitle className="flex items-center gap-2">
          <Wrench className="size-4" /> Maintenance
        </CardTitle>
      </CardHeader>
      <CardContent className="space-y-4">
        {canOpen && (
          <div className="grid gap-2">
            <Select value={kind} onValueChange={(v) => setKind(v as Kind)}>
              <SelectTrigger aria-label="Kind">
                <SelectValue />
              </SelectTrigger>
              <SelectContent>
                {maintenanceKinds.map((k) => (
                  <SelectItem key={k} value={k}>
                    {humanize(k)}
                    {k === "repair" ? " (moves the asset to In repair)" : ""}
                  </SelectItem>
                ))}
              </SelectContent>
            </Select>
            <Textarea
              aria-label="What needs doing"
              placeholder="What needs doing?"
              value={description}
              onChange={(e) => setDescription(e.target.value)}
            />
            <Button
              size="sm"
              disabled={!description.trim() || create.isPending}
              onClick={() => create.mutate(undefined)}
            >
              Open record
            </Button>
          </div>
        )}
        {(list.data ?? []).length === 0 ? (
          <p className="text-muted-foreground text-sm">No maintenance recorded.</p>
        ) : (
          <ul className="space-y-3">
            {(list.data ?? []).map((r) => (
              <li key={r.id} className="text-sm">
                <div className="flex items-center gap-2">
                  <Badge tone="neutral">{humanize(r.kind)}</Badge>
                  <StatusBadge value={r.closed_at ? "closed" : "open"} />
                </div>
                <p className="mt-1">{r.description}</p>
                <p className="text-muted-foreground text-xs">
                  Opened by {name(r.opened_by)} · {timeAgo(r.opened_at)}
                  {r.closed_at && ` · closed ${timeAgo(r.closed_at)}`}
                  {r.cost !== null && ` · ${formatMoney(r.cost)}`}
                </p>
                {r.outcome && <p className="text-xs">{r.outcome}</p>}
                {write && !r.closed_at && (
                  <>
                    {closing === r.id ? (
                      <CloseForm assetId={asset.id} record={r} />
                    ) : (
                      <Button
                        size="sm"
                        variant="outline"
                        className="mt-2"
                        onClick={() => setClosing(r.id)}
                      >
                        Close…
                      </Button>
                    )}
                  </>
                )}
              </li>
            ))}
          </ul>
        )}
      </CardContent>
    </Card>
  );
}

export function SeatsPanel({ asset }: { asset: Asset }) {
  const { can } = useAuth();
  const { users, name } = useDirectory();
  const write = can("admin", "technician") && asset.state === "in_stock";
  const seats = useSeats(asset.id);
  const [pick, setPick] = useState("");
  const keys = [["asset", asset.id, "seats"]];
  const assign = useAction(
    (userId: string) =>
      api(`/assets/${asset.id}/seats`, {
        method: "POST",
        schema: seatsSchema,
        body: { user_id: userId },
      }),
    { invalidate: keys, success: "Seat assigned", onSuccess: () => setPick("") },
  );
  const release = useAction(
    (userId: string) =>
      api(`/assets/${asset.id}/seats/${userId}`, { method: "DELETE", schema: seatsSchema }),
    { invalidate: keys, success: "Seat released" },
  );
  const data = seats.data;
  const held = new Set((data?.holders ?? []).map((h) => h.user_id));
  const free = data ? data.total - data.used : 0;
  return (
    <Card>
      <CardHeader>
        <CardTitle>
          Seats{" "}
          {data && (
            <span className="text-muted-foreground text-sm font-normal">
              {data.used} of {data.total} used
            </span>
          )}
        </CardTitle>
      </CardHeader>
      <CardContent className="space-y-4">
        {write && (
          <div className="flex gap-2">
            <Select value={pick} onValueChange={setPick}>
              <SelectTrigger aria-label="Person">
                <SelectValue placeholder={free > 0 ? "Assign a seat" : "No free seats"} />
              </SelectTrigger>
              <SelectContent>
                {users
                  .filter((u) => u.is_active && !held.has(u.id))
                  .map((u) => (
                    <SelectItem key={u.id} value={u.id}>
                      {u.display_name}
                    </SelectItem>
                  ))}
              </SelectContent>
            </Select>
            <Button
              disabled={!pick || free === 0 || assign.isPending}
              onClick={() => assign.mutate(pick)}
            >
              Assign
            </Button>
          </div>
        )}
        {(data?.holders ?? []).length === 0 ? (
          <p className="text-muted-foreground text-sm">No seats assigned.</p>
        ) : (
          <ul className="divide-y">
            {(data?.holders ?? []).map((h) => (
              <li key={h.id} className="flex items-center justify-between py-2 text-sm">
                <span>
                  {name(h.user_id)}{" "}
                  <span className="text-muted-foreground text-xs">· {timeAgo(h.assigned_at)}</span>
                </span>
                {write && (
                  <Button
                    size="sm"
                    variant="ghost"
                    disabled={release.isPending}
                    onClick={() => release.mutate(h.user_id)}
                  >
                    Release
                  </Button>
                )}
              </li>
            ))}
          </ul>
        )}
      </CardContent>
    </Card>
  );
}
