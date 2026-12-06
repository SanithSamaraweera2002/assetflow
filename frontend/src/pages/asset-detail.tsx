import { ArrowLeft, RotateCcw, UserPlus } from "lucide-react";
import { useState } from "react";
import { Link, useParams } from "react-router-dom";
import { useAuth } from "@/auth/auth";
import { MaintenancePanel, SeatsPanel } from "@/components/asset-extras";
import { DescriptionList } from "@/components/field";
import { ReasonDialog } from "@/components/reason-dialog";
import { ErrorState } from "@/components/states";
import { StatusBadge } from "@/components/status-badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import { Skeleton } from "@/components/ui/skeleton";
import { api, ApiError } from "@/lib/api";
import { useDirectory } from "@/lib/directory";
import { formatDate, formatDateTime, formatMoney, humanize, timeAgo } from "@/lib/format";
import { ASSET_TRANSITIONS } from "@/lib/lifecycle";
import { useAction, useAsset, useAssetHistory } from "@/lib/queries";
import { asset, type AssetState } from "@/lib/schemas";

function AssignDialog({
  open,
  onClose,
  onAssign,
  pending,
}: {
  open: boolean;
  onClose: () => void;
  onAssign: (userId: string) => void;
  pending: boolean;
}) {
  const { users } = useDirectory();
  const [userId, setUserId] = useState("");
  return (
    <Dialog open={open} onOpenChange={(o) => !o && onClose()}>
      <DialogContent>
        <DialogHeader>
          <DialogTitle>Assign asset</DialogTitle>
          <DialogDescription>
            Choose who will hold this asset. They'll see it under My assets.
          </DialogDescription>
        </DialogHeader>
        <Select value={userId} onValueChange={setUserId}>
          <SelectTrigger aria-label="Person">
            <SelectValue placeholder="Select a person" />
          </SelectTrigger>
          <SelectContent>
            {users
              .filter((u) => u.is_active)
              .map((u) => (
                <SelectItem key={u.id} value={u.id}>
                  {u.display_name} · {humanize(u.role)}
                </SelectItem>
              ))}
          </SelectContent>
        </Select>
        <DialogFooter>
          <Button variant="outline" onClick={onClose}>
            Cancel
          </Button>
          <Button disabled={!userId || pending} onClick={() => onAssign(userId)}>
            {pending ? "Assigning…" : "Assign"}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}

export function AssetDetailPage() {
  const { id = "" } = useParams();
  const { can } = useAuth();
  const { name } = useDirectory();
  const query = useAsset(id);
  const history = useAssetHistory(id);
  const a = query.data;
  const [moveTo, setMoveTo] = useState<AssetState | null>(null);
  const [returning, setReturning] = useState(false);
  const [assigning, setAssigning] = useState(false);
  const refresh = [["asset", id], ["assets"], ["report"]];

  const transition = useAction(
    (v: { to: AssetState; reason?: string }) =>
      api(`/assets/${id}/transitions`, {
        method: "POST",
        version: a?.version,
        idempotent: true,
        schema: asset,
        body: { to_state: v.to, reason: v.reason },
      }),
    { invalidate: refresh, success: "Asset updated", onSuccess: () => setMoveTo(null) },
  );
  const assign = useAction(
    (userId: string) =>
      api(`/assets/${id}/assignments`, {
        method: "POST",
        version: a?.version,
        idempotent: true,
        schema: asset,
        body: { user_id: userId },
      }),
    { invalidate: refresh, success: "Asset assigned", onSuccess: () => setAssigning(false) },
  );
  const giveBack = useAction(
    (reason?: string) =>
      api(`/assets/${id}/assignments/current/return`, {
        method: "POST",
        version: a?.version,
        idempotent: true,
        schema: asset,
        body: { reason },
      }),
    {
      invalidate: refresh,
      success: "Asset returned to stock",
      onSuccess: () => setReturning(false),
    },
  );

  if (query.isLoading) return <Skeleton className="h-96" />;
  if (query.error || !a)
    return (
      <ErrorState
        error={query.error ?? new ApiError(404, { title: "Asset not found" })}
        retry={() => query.refetch()}
      />
    );

  const edit = can("admin", "technician");
  const moves = ASSET_TRANSITIONS[a.state];
  return (
    <>
      <Link
        to="/assets"
        className="text-muted-foreground hover:text-foreground mb-4 inline-flex items-center gap-1.5 text-sm"
      >
        <ArrowLeft className="size-4" /> Assets
      </Link>
      <div className="mb-6 flex flex-wrap items-start justify-between gap-4">
        <div className="space-y-2">
          <div className="flex items-center gap-2">
            <span className="text-muted-foreground font-mono text-sm">{a.tag}</span>
            <StatusBadge value={a.state} />
          </div>
          <h1 className="text-2xl font-semibold tracking-tight">{a.name}</h1>
        </div>
        {edit && (
          <div className="flex flex-wrap gap-2">
            {a.state === "in_stock" && a.type !== "license" && (
              <Button size="sm" onClick={() => setAssigning(true)}>
                <UserPlus /> Assign
              </Button>
            )}
            {a.state === "assigned" && (
              <Button size="sm" variant="outline" onClick={() => setReturning(true)}>
                <RotateCcw /> Return to stock
              </Button>
            )}
            {moves.map((to) => (
              <Button key={to} size="sm" variant="outline" onClick={() => setMoveTo(to)}>
                Move to {humanize(to)}
              </Button>
            ))}
          </div>
        )}
      </div>
      <div className="grid gap-4 lg:grid-cols-3">
        <Card className="lg:col-span-2">
          <CardHeader>
            <CardTitle>Details</CardTitle>
          </CardHeader>
          <CardContent>
            <DescriptionList
              items={[
                { label: "Type", value: humanize(a.type) },
                { label: "Serial number", value: a.serial ?? "—" },
                { label: "Holder", value: a.assigned_to ? name(a.assigned_to) : "—" },
                { label: "Seats", value: a.license_seats ?? "—" },
                { label: "Purchased", value: formatDate(a.purchase_date) },
                { label: "Warranty ends", value: formatDate(a.warranty_end) },
                { label: "Purchase cost", value: formatMoney(a.purchase_cost) },
                { label: "Salvage value", value: formatMoney(a.salvage_value) },
                { label: "Useful life", value: `${a.useful_life_months} months` },
                { label: "Last updated", value: formatDateTime(a.updated_at) },
              ]}
            />
          </CardContent>
        </Card>
        {can("admin", "technician", "auditor") && (
          <div className="space-y-4">
            {a.type === "license" ? <SeatsPanel asset={a} /> : <MaintenancePanel asset={a} />}
            <Card>
              <CardHeader>
                <CardTitle>History</CardTitle>
              </CardHeader>
              <CardContent>
                <ol className="border-border relative ml-1.5 space-y-4 border-l pl-5">
                  {(history.data?.items ?? []).map((h) => (
                    <li key={h.id} className="relative text-sm">
                      <span className="bg-primary ring-card absolute top-1.5 -left-[25px] size-2 rounded-full ring-4" />
                      <p>
                        {h.from_state ? (
                          <>
                            Moved to <StatusBadge value={h.to_state} />
                          </>
                        ) : (
                          <>
                            Created as <StatusBadge value={h.to_state} />
                          </>
                        )}
                      </p>
                      <p className="text-muted-foreground text-xs">
                        {name(h.actor_id)} · {timeAgo(h.occurred_at)}
                      </p>
                      {h.reason && <p className="mt-1">{h.reason}</p>}
                    </li>
                  ))}
                </ol>
              </CardContent>
            </Card>
          </div>
        )}
      </div>
      <AssignDialog
        open={assigning}
        onClose={() => setAssigning(false)}
        onAssign={(u) => assign.mutate(u)}
        pending={assign.isPending}
      />
      <ReasonDialog
        key={`m-${moveTo ?? "none"}`}
        open={moveTo !== null}
        title={moveTo ? `Move to ${humanize(moveTo)}` : ""}
        description={
          moveTo ? `${a.tag} will change from ${humanize(a.state)} to ${humanize(moveTo)}.` : ""
        }
        confirmLabel="Confirm"
        destructive={moveTo === "disposed" || moveTo === "retired"}
        pending={transition.isPending}
        onCancel={() => setMoveTo(null)}
        onConfirm={(reason) => moveTo && transition.mutate({ to: moveTo, reason })}
      />
      <ReasonDialog
        key={`r-${returning}`}
        open={returning}
        title="Return to stock"
        description={`${a.tag} will be marked as returned by ${name(a.assigned_to)} and become available again.`}
        confirmLabel="Return"
        pending={giveBack.isPending}
        onCancel={() => setReturning(false)}
        onConfirm={(reason) => giveBack.mutate(reason)}
      />
    </>
  );
}
