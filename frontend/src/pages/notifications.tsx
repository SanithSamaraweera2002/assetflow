import { Bell } from "lucide-react";
import { useNavigate } from "react-router-dom";
import { DataTable, type Column } from "@/components/data-table";
import { PageHeader } from "@/components/page-header";
import { Badge } from "@/components/ui/badge";
import { api } from "@/lib/api";
import { timeAgo } from "@/lib/format";
import { useAction, useNotifications } from "@/lib/queries";
import type { z } from "zod";
import type { notification } from "@/lib/schemas";

type Note = z.infer<typeof notification>;

export function NotificationsPage() {
  const navigate = useNavigate();
  const list = useNotifications({ limit: 30 });
  const read = useAction((id: string) => api(`/me/notifications/${id}/read`, { method: "POST" }), {
    invalidate: [["notifications"]],
  });
  const columns: Column<Note>[] = [
    {
      header: "",
      className: "w-8",
      cell: (n) =>
        n.read_at ? null : (
          <span aria-label="Unread" className="bg-primary block size-2 rounded-full" />
        ),
    },
    {
      header: "Message",
      cell: (n) => (
        <span className={n.read_at ? "text-muted-foreground" : "font-medium"}>{n.message}</span>
      ),
    },
    {
      header: "Type",
      cell: (n) => (
        <Badge tone="outline">{n.kind.replace("ticket.", "").replace("sla.", "SLA ")}</Badge>
      ),
    },
    {
      header: "When",
      cell: (n) => <span className="text-muted-foreground">{timeAgo(n.created_at)}</span>,
    },
  ];
  return (
    <>
      <PageHeader title="Notifications" description="Updates on your tickets and service levels." />
      <DataTable
        columns={columns}
        rows={list.data?.items}
        rowKey={(n) => n.id}
        loading={list.isLoading}
        error={list.error}
        onRetry={() => list.refetch()}
        hasMore={list.hasNextPage}
        fetchingMore={list.isFetchingNextPage}
        onLoadMore={() => list.fetchNextPage()}
        onRowClick={(n) => {
          if (!n.read_at) read.mutate(n.id);
          if (n.ticket_id) navigate(`/tickets/${n.ticket_id}`);
        }}
        empty={{
          icon: Bell,
          title: "You're all caught up",
          description: "New activity on your tickets shows up here.",
        }}
      />
    </>
  );
}
