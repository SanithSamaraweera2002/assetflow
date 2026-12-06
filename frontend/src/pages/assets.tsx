import { zodResolver } from "@hookform/resolvers/zod";
import { Boxes, Plus } from "lucide-react";
import { useState } from "react";
import { useForm } from "react-hook-form";
import { useNavigate, useSearchParams } from "react-router-dom";
import { z } from "zod";
import { useAuth } from "@/auth/auth";
import { DataTable, type Column } from "@/components/data-table";
import { Field } from "@/components/field";
import { FilterSelect } from "@/components/filter-select";
import { PageHeader } from "@/components/page-header";
import { StatusBadge } from "@/components/status-badge";
import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import { api } from "@/lib/api";
import { applyServerErrors } from "@/lib/forms";
import { formatDate, formatMoney, humanize } from "@/lib/format";
import { useDirectory } from "@/lib/directory";
import { useAction, useAssets, useMyAssets } from "@/lib/queries";
import { asset, assetStates, assetTypes, type Asset } from "@/lib/schemas";

const schema = z
  .object({
    type: z.enum(assetTypes),
    tag: z.string().trim().min(1, "Enter an asset tag").max(64),
    name: z.string().trim().min(1, "Enter a name").max(200),
    serial: z.string().trim().max(200),
    purchase_date: z.string().min(1, "Choose the purchase date"),
    purchase_cost: z.string().regex(/^\d+(\.\d{1,2})?$/, "Enter an amount like 1200.00"),
    salvage_value: z.string().regex(/^\d+(\.\d{1,2})?$/, "Enter an amount like 100.00"),
    useful_life_months: z.string().regex(/^[1-9]\d{0,2}$/, "Enter whole months, 1 to 600"),
    warranty_end: z.string(),
    license_seats: z.string(),
  })
  .superRefine((v, ctx) => {
    if (v.type === "license" && !/^[1-9]\d*$/.test(v.license_seats))
      ctx.addIssue({
        code: "custom",
        path: ["license_seats"],
        message: "Licences need a seat count",
      });
    if (Number(v.salvage_value) > Number(v.purchase_cost))
      ctx.addIssue({
        code: "custom",
        path: ["salvage_value"],
        message: "Cannot exceed the purchase cost",
      });
  });
type Values = z.infer<typeof schema>;

function NewAssetDialog({ open, onClose }: { open: boolean; onClose: () => void }) {
  const navigate = useNavigate();
  const form = useForm<Values>({
    resolver: zodResolver(schema),
    defaultValues: {
      type: "laptop",
      tag: "",
      name: "",
      serial: "",
      purchase_date: new Date().toISOString().slice(0, 10),
      purchase_cost: "",
      salvage_value: "0",
      useful_life_months: "36",
      warranty_end: "",
      license_seats: "",
    },
  });
  const type = form.watch("type");
  const err = form.formState.errors;
  const create = useAction(
    (v: Values) =>
      api("/assets", {
        method: "POST",
        idempotent: true,
        schema: asset,
        body: {
          type: v.type,
          tag: v.tag,
          name: v.name,
          serial: v.serial || null,
          purchase_date: v.purchase_date,
          purchase_cost: v.purchase_cost,
          salvage_value: v.salvage_value,
          useful_life_months: Number(v.useful_life_months),
          warranty_end: v.warranty_end || null,
          license_seats: v.type === "license" ? Number(v.license_seats) : null,
        },
      }),
    {
      invalidate: [["assets"], ["report"]],
      success: "Asset created",
      onSuccess: (a) => {
        form.reset();
        onClose();
        navigate(`/assets/${a.id}`);
      },
      onError: (e) => {
        if (e.code === "asset.tag_taken")
          form.setError("tag", { message: "This tag is already in use" });
        else applyServerErrors(e, form.setError);
      },
    },
  );
  return (
    <Dialog open={open} onOpenChange={(o) => !o && onClose()}>
      <DialogContent className="max-h-[90vh] overflow-y-auto sm:max-w-xl">
        <form
          onSubmit={form.handleSubmit((v) => create.mutate(v))}
          className="grid gap-4"
          noValidate
        >
          <DialogHeader>
            <DialogTitle>New asset</DialogTitle>
            <DialogDescription>
              Register hardware or a licence. It starts in the Procured state.
            </DialogDescription>
          </DialogHeader>
          <div className="grid grid-cols-2 gap-4">
            <Field label="Type" htmlFor="type">
              <Select
                value={type}
                onValueChange={(v) => form.setValue("type", v as Values["type"])}
              >
                <SelectTrigger id="type">
                  <SelectValue />
                </SelectTrigger>
                <SelectContent>
                  {assetTypes.map((t) => (
                    <SelectItem key={t} value={t}>
                      {humanize(t)}
                    </SelectItem>
                  ))}
                </SelectContent>
              </Select>
            </Field>
            <Field label="Asset tag" htmlFor="tag" error={err.tag?.message}>
              <Input id="tag" placeholder="LT-0042" {...form.register("tag")} />
            </Field>
          </div>
          <Field label="Name" htmlFor="name" error={err.name?.message}>
            <Input id="name" placeholder="ThinkPad T14" {...form.register("name")} />
          </Field>
          <div className="grid grid-cols-2 gap-4">
            <Field label="Serial number" htmlFor="serial" error={err.serial?.message}>
              <Input id="serial" {...form.register("serial")} />
            </Field>
            {type === "license" && (
              <Field label="Seats" htmlFor="license_seats" error={err.license_seats?.message}>
                <Input id="license_seats" inputMode="numeric" {...form.register("license_seats")} />
              </Field>
            )}
          </div>
          <div className="grid grid-cols-2 gap-4">
            <Field label="Purchase date" htmlFor="purchase_date" error={err.purchase_date?.message}>
              <Input id="purchase_date" type="date" {...form.register("purchase_date")} />
            </Field>
            <Field label="Warranty ends" htmlFor="warranty_end" error={err.warranty_end?.message}>
              <Input id="warranty_end" type="date" {...form.register("warranty_end")} />
            </Field>
          </div>
          <div className="grid grid-cols-3 gap-4">
            <Field label="Cost" htmlFor="purchase_cost" error={err.purchase_cost?.message}>
              <Input
                id="purchase_cost"
                inputMode="decimal"
                placeholder="1200.00"
                {...form.register("purchase_cost")}
              />
            </Field>
            <Field label="Salvage value" htmlFor="salvage_value" error={err.salvage_value?.message}>
              <Input id="salvage_value" inputMode="decimal" {...form.register("salvage_value")} />
            </Field>
            <Field
              label="Life (months)"
              htmlFor="useful_life_months"
              error={err.useful_life_months?.message}
            >
              <Input
                id="useful_life_months"
                inputMode="numeric"
                {...form.register("useful_life_months")}
              />
            </Field>
          </div>
          <DialogFooter>
            <Button type="button" variant="outline" onClick={onClose}>
              Cancel
            </Button>
            <Button type="submit" disabled={create.isPending}>
              {create.isPending ? "Creating…" : "Create asset"}
            </Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  );
}

export function AssetsPage() {
  const { can } = useAuth();
  const navigate = useNavigate();
  const staff = can("admin", "technician", "auditor");
  const [params, setParams] = useSearchParams();
  const [creating, setCreating] = useState(false);
  const filters = { state: params.get("state") ?? "", type: params.get("type") ?? "" };
  const set = (key: string, value: string) => {
    const next = new URLSearchParams(params);
    if (value) next.set(key, value);
    else next.delete(key);
    setParams(next, { replace: true });
  };
  const all = useAssets({ limit: 25, ...filters }, staff);
  const mine = useMyAssets();
  const { name } = useDirectory();

  const columns: Column<Asset>[] = [
    { header: "Tag", cell: (a) => <span className="font-mono text-xs">{a.tag}</span> },
    { header: "Name", cell: (a) => <span className="font-medium">{a.name}</span> },
    { header: "Type", cell: (a) => humanize(a.type) },
    { header: "State", cell: (a) => <StatusBadge value={a.state} /> },
    ...(staff
      ? [
          {
            header: "Holder",
            cell: (a: Asset) => (
              <span className={a.assigned_to ? "" : "text-muted-foreground"}>
                {a.assigned_to ? name(a.assigned_to) : "—"}
              </span>
            ),
          },
        ]
      : []),
    {
      header: "Warranty",
      cell: (a) => <span className="text-muted-foreground">{formatDate(a.warranty_end)}</span>,
    },
    {
      header: "Cost",
      className: "text-right tabular-nums",
      cell: (a) => formatMoney(a.purchase_cost),
    },
  ];
  const canEdit = can("admin", "technician");
  return (
    <>
      <PageHeader
        title={staff ? "Assets" : "My assets"}
        description={
          staff
            ? "Hardware and licences through their lifecycle."
            : "Equipment currently assigned to you."
        }
        actions={
          canEdit && (
            <Button onClick={() => setCreating(true)}>
              <Plus /> New asset
            </Button>
          )
        }
      />
      <DataTable
        columns={columns}
        rows={staff ? all.data?.items : mine.data}
        rowKey={(a) => a.id}
        loading={staff ? all.isLoading : mine.isLoading}
        error={staff ? all.error : mine.error}
        onRetry={() => (staff ? all.refetch() : mine.refetch())}
        onRowClick={(a) => navigate(`/assets/${a.id}`)}
        hasMore={staff ? all.hasNextPage : false}
        fetchingMore={all.isFetchingNextPage}
        onLoadMore={() => all.fetchNextPage()}
        empty={{
          icon: Boxes,
          title: staff ? "No assets match" : "You don't hold any assets",
          description: staff
            ? Object.values(filters).some(Boolean)
              ? "Try clearing a filter."
              : "Register the first asset to get started."
            : undefined,
        }}
        toolbar={
          staff && (
            <>
              <FilterSelect
                label="States"
                value={filters.state}
                options={assetStates}
                onChange={(v) => set("state", v)}
              />
              <FilterSelect
                label="Types"
                value={filters.type}
                options={assetTypes}
                onChange={(v) => set("type", v)}
              />
            </>
          )
        }
      />
      <NewAssetDialog open={creating} onClose={() => setCreating(false)} />
    </>
  );
}
