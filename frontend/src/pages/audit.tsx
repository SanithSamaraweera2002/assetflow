import { ShieldAlert, ShieldCheck, ScrollText } from "lucide-react";
import { DataTable, type Column } from "@/components/data-table";
import { FilterSelect } from "@/components/filter-select";
import { PageHeader } from "@/components/page-header";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { formatDateTime } from "@/lib/format";
import { useDirectory } from "@/lib/directory";
import { useAudit, useAuditVerify } from "@/lib/queries";
import { useState } from "react";

const RESOURCES = ["asset", "ticket"] as const;

export function AuditPage() {
  const [resource, setResource] = useState("");
  const list = useAudit({ limit: 50, sort: "-seq", resource_type: resource });
  const verify = useAuditVerify();
  const { name } = useDirectory();
  const columns: Column<NonNullable<typeof list.data>["items"][number]>[] = [
    {
      header: "#",
      cell: (e) => <span className="text-muted-foreground tabular-nums">{e.seq}</span>,
    },
    { header: "When", cell: (e) => formatDateTime(e.occurred_at) },
    { header: "Actor", cell: (e) => (e.actor_id ? name(e.actor_id) : "System") },
    {
      header: "Action",
      cell: (e) => (
        <Badge tone="outline" className="font-mono">
          {e.action}
        </Badge>
      ),
    },
    {
      header: "Resource",
      cell: (e) => (
        <span className="text-muted-foreground">
          {e.resource_type} · <span className="font-mono text-xs">{e.resource_id.slice(0, 8)}</span>
        </span>
      ),
    },
  ];
  return (
    <>
      <PageHeader
        title="Audit log"
        description="An append-only record of changes. Each entry is chained to the one before it."
        actions={
          <Button variant="outline" onClick={() => verify.mutate()} disabled={verify.isPending}>
            <ShieldCheck /> {verify.isPending ? "Verifying…" : "Verify integrity"}
          </Button>
        }
      />
      {verify.data && (
        <div
          role="status"
          className={`mb-4 flex items-center gap-3 rounded-lg border px-4 py-3 text-sm ${verify.data.ok ? "border-success/30 bg-success/10 text-success" : "border-destructive/30 bg-destructive/10 text-destructive"}`}
        >
          {verify.data.ok ? <ShieldCheck className="size-4" /> : <ShieldAlert className="size-4" />}
          {verify.data.ok
            ? `Chain intact. ${verify.data.checked} entries verified.`
            : `Chain broken at entry ${verify.data.first_broken_seq}${verify.data.reason ? `: ${verify.data.reason}` : ""}.`}
        </div>
      )}
      <DataTable
        columns={columns}
        rows={list.data?.items}
        rowKey={(e) => e.id}
        loading={list.isLoading}
        error={list.error}
        onRetry={() => list.refetch()}
        hasMore={list.hasNextPage}
        fetchingMore={list.isFetchingNextPage}
        onLoadMore={() => list.fetchNextPage()}
        empty={{ icon: ScrollText, title: "No audit entries yet" }}
        toolbar={
          <FilterSelect
            label="Resources"
            value={resource}
            options={RESOURCES}
            onChange={setResource}
          />
        }
      />
    </>
  );
}
