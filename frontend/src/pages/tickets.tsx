import { zodResolver } from "@hookform/resolvers/zod";
import { ClipboardList, Plus } from "lucide-react";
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
import { Textarea } from "@/components/ui/textarea";
import { api } from "@/lib/api";
import { applyServerErrors } from "@/lib/forms";
import { humanize, timeAgo } from "@/lib/format";
import { useDirectory } from "@/lib/directory";
import { useAction, useTickets } from "@/lib/queries";
import { categories, priorities, ticket, ticketStates, type Ticket } from "@/lib/schemas";

const schema = z.object({
  title: z.string().trim().min(1, "Give the request a short title").max(200),
  description: z.string().max(10000),
  category: z.enum(categories),
  priority: z.enum(priorities),
});
type Values = z.infer<typeof schema>;

function NewTicketDialog({ open, onClose }: { open: boolean; onClose: () => void }) {
  const { can } = useAuth();
  const navigate = useNavigate();
  const staff = can("admin", "technician");
  const form = useForm<Values>({
    resolver: zodResolver(schema),
    defaultValues: { title: "", description: "", category: "hardware", priority: "medium" },
  });
  const create = useAction(
    (v: Values) =>
      api("/tickets", {
        method: "POST",
        idempotent: true,
        schema: ticket,
        body: {
          title: v.title,
          description: v.description,
          category: v.category,
          ...(staff ? { priority: v.priority } : {}),
        },
      }),
    {
      invalidate: [["tickets"]],
      success: "Ticket created",
      onSuccess: (t) => {
        form.reset();
        onClose();
        navigate(`/tickets/${t.id}`);
      },
      onError: (e) => applyServerErrors(e, form.setError),
    },
  );
  return (
    <Dialog open={open} onOpenChange={(o) => !o && onClose()}>
      <DialogContent>
        <form
          onSubmit={form.handleSubmit((v) => create.mutate(v))}
          className="grid gap-4"
          noValidate
        >
          <DialogHeader>
            <DialogTitle>New ticket</DialogTitle>
            <DialogDescription>
              Describe what you need. Support is notified straight away.
            </DialogDescription>
          </DialogHeader>
          <Field label="Title" htmlFor="title" error={form.formState.errors.title?.message}>
            <Input id="title" placeholder="Laptop will not boot" {...form.register("title")} />
          </Field>
          <Field
            label="Details"
            htmlFor="description"
            error={form.formState.errors.description?.message}
          >
            <Textarea id="description" rows={4} {...form.register("description")} />
          </Field>
          <div className={staff ? "grid grid-cols-2 gap-4" : "grid gap-4"}>
            <Field label="Category" htmlFor="category">
              <Select
                value={form.watch("category")}
                onValueChange={(v) => form.setValue("category", v as Values["category"])}
              >
                <SelectTrigger id="category">
                  <SelectValue />
                </SelectTrigger>
                <SelectContent>
                  {categories.map((c) => (
                    <SelectItem key={c} value={c}>
                      {humanize(c)}
                    </SelectItem>
                  ))}
                </SelectContent>
              </Select>
            </Field>
            {staff && (
              <Field label="Priority" htmlFor="priority">
                <Select
                  value={form.watch("priority")}
                  onValueChange={(v) => form.setValue("priority", v as Values["priority"])}
                >
                  <SelectTrigger id="priority">
                    <SelectValue />
                  </SelectTrigger>
                  <SelectContent>
                    {priorities.map((p) => (
                      <SelectItem key={p} value={p}>
                        {humanize(p)}
                      </SelectItem>
                    ))}
                  </SelectContent>
                </Select>
              </Field>
            )}
          </div>
          <DialogFooter>
            <Button type="button" variant="outline" onClick={onClose}>
              Cancel
            </Button>
            <Button type="submit" disabled={create.isPending}>
              {create.isPending ? "Creating…" : "Create ticket"}
            </Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  );
}

export function TicketsPage() {
  const { can } = useAuth();
  const navigate = useNavigate();
  const [params, setParams] = useSearchParams();
  const [creating, setCreating] = useState(params.get("new") === "1");
  const filters = {
    state: params.get("state") ?? "",
    priority: params.get("priority") ?? "",
    category: params.get("category") ?? "",
  };
  const set = (key: string, value: string) => {
    const next = new URLSearchParams(params);
    if (value) next.set(key, value);
    else next.delete(key);
    next.delete("new");
    setParams(next, { replace: true });
  };
  const list = useTickets({ limit: 25, sort: "-created_at", ...filters });
  const { name } = useDirectory();

  const columns: Column<Ticket>[] = [
    {
      header: "Ticket",
      cell: (t) => (
        <span className="text-muted-foreground font-mono text-xs">{t.number_label}</span>
      ),
    },
    {
      header: "Title",
      cell: (t) => <span className="block max-w-md truncate font-medium">{t.title}</span>,
    },
    { header: "State", cell: (t) => <StatusBadge value={t.state} /> },
    { header: "Priority", cell: (t) => <StatusBadge value={t.priority} /> },
    { header: "Category", cell: (t) => humanize(t.category) },
    {
      header: "Assignee",
      cell: (t) => (
        <span className={t.assignee_id ? "" : "text-muted-foreground"}>{name(t.assignee_id)}</span>
      ),
    },
    {
      header: "Created",
      cell: (t) => <span className="text-muted-foreground">{timeAgo(t.created_at)}</span>,
    },
  ];

  const canCreate = can("admin", "technician", "requester");
  return (
    <>
      <PageHeader
        title="Tickets"
        description={
          can("requester") ? "Your service requests." : "Service requests across the organisation."
        }
        actions={
          canCreate && (
            <Button onClick={() => setCreating(true)}>
              <Plus /> New ticket
            </Button>
          )
        }
      />
      <DataTable
        columns={columns}
        rows={list.data?.items}
        rowKey={(t) => t.id}
        loading={list.isLoading}
        error={list.error}
        onRetry={() => list.refetch()}
        onRowClick={(t) => navigate(`/tickets/${t.id}`)}
        hasMore={list.hasNextPage}
        fetchingMore={list.isFetchingNextPage}
        onLoadMore={() => list.fetchNextPage()}
        empty={{
          icon: ClipboardList,
          title: "No tickets found",
          description: Object.values(filters).some(Boolean)
            ? "Try clearing a filter."
            : "Raise a request when you need help.",
          action: canCreate ? (
            <Button size="sm" onClick={() => setCreating(true)}>
              New ticket
            </Button>
          ) : undefined,
        }}
        toolbar={
          <>
            <FilterSelect
              label="States"
              value={filters.state}
              options={ticketStates}
              onChange={(v) => set("state", v)}
            />
            <FilterSelect
              label="Priorities"
              value={filters.priority}
              options={priorities}
              onChange={(v) => set("priority", v)}
            />
            <FilterSelect
              label="Categories"
              value={filters.category}
              options={categories}
              onChange={(v) => set("category", v)}
            />
          </>
        }
      />
      <NewTicketDialog open={creating} onClose={() => setCreating(false)} />
    </>
  );
}
