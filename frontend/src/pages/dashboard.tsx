import { addDays, format } from "date-fns";
import { Boxes, ClipboardList, Gauge, TimerReset } from "lucide-react";
import { useMemo } from "react";
import { Link } from "react-router-dom";
import { useAuth } from "@/auth/auth";
import { DonutChart, VolumeChart } from "@/components/charts";
import { PageHeader } from "@/components/page-header";
import { StatCard } from "@/components/stat-card";
import { StatusBadge } from "@/components/status-badge";
import { ErrorState } from "@/components/states";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Skeleton } from "@/components/ui/skeleton";
import { formatDuration, formatPercent, timeAgo } from "@/lib/format";
import {
  useAssetCounts,
  useMttr,
  useSlaReport,
  useTickets,
  useUtilisation,
  useVolume,
  useMyAssets,
} from "@/lib/queries";

function StaffDashboard() {
  const today = new Date();
  const from = format(addDays(today, -29), "yyyy-MM-dd");
  const to = format(today, "yyyy-MM-dd");
  const volume = useVolume(from, to);
  const counts = useAssetCounts();
  const utilisation = useUtilisation();
  const sla = useSlaReport();
  const mttr = useMttr();
  const open = useTickets({ limit: 200 });

  const openTickets = (open.data?.items ?? []).filter(
    (t) => t.state !== "closed" && t.state !== "resolved",
  );
  const totalAssets = (counts.data ?? []).reduce((n, c) => n + c.count, 0);
  const byState = useMemo(() => {
    const m = new Map<string, number>();
    for (const c of counts.data ?? []) m.set(c.state, (m.get(c.state) ?? 0) + c.count);
    return [...m].map(([name, value]) => ({ name, value }));
  }, [counts.data]);
  const breached = (sla.data ?? []).reduce((n, r) => n + r.breached, 0);
  const slaTotal = (sla.data ?? []).reduce((n, r) => n + r.total, 0);
  const assigned = (utilisation.data ?? []).reduce((n, r) => n + r.assigned, 0);
  const available = (utilisation.data ?? []).reduce((n, r) => n + r.available, 0);
  const meanWall = (() => {
    const rows = mttr.data ?? [];
    const n = rows.reduce((a, r) => a + r.resolved, 0);
    return n ? rows.reduce((a, r) => a + r.wall_clock_seconds * r.resolved, 0) / n : null;
  })();

  return (
    <>
      <div className="grid gap-4 sm:grid-cols-2 xl:grid-cols-4">
        <StatCard
          label="Open tickets"
          value={openTickets.length}
          hint="Not yet resolved or closed"
          icon={ClipboardList}
          loading={open.isLoading}
        />
        <StatCard
          label="Total assets"
          value={totalAssets}
          hint="Across every lifecycle state"
          icon={Boxes}
          loading={counts.isLoading}
        />
        <StatCard
          label="Fleet utilisation"
          value={assigned + available ? formatPercent(assigned / (assigned + available)) : "—"}
          hint={`${assigned} assigned, ${available} in stock`}
          icon={Gauge}
          loading={utilisation.isLoading}
        />
        <StatCard
          label="Mean time to resolve"
          value={meanWall === null ? "—" : formatDuration(meanWall)}
          hint={slaTotal ? `${breached} of ${slaTotal} SLA clocks breached` : "No SLA data yet"}
          icon={TimerReset}
          loading={mttr.isLoading}
        />
      </div>
      <div className="mt-4 grid gap-4 lg:grid-cols-3">
        <Card className="lg:col-span-2">
          <CardHeader>
            <CardTitle>Ticket volume</CardTitle>
            <CardDescription>Created and resolved per day, last 30 days</CardDescription>
          </CardHeader>
          <CardContent>
            {volume.isLoading ? (
              <Skeleton className="h-64" />
            ) : volume.error ? (
              <ErrorState error={volume.error} retry={() => volume.refetch()} />
            ) : (
              <VolumeChart data={volume.data ?? []} />
            )}
          </CardContent>
        </Card>
        <Card>
          <CardHeader>
            <CardTitle>Assets by state</CardTitle>
            <CardDescription>Where the fleet is right now</CardDescription>
          </CardHeader>
          <CardContent>
            {counts.isLoading ? (
              <Skeleton className="h-60" />
            ) : byState.length ? (
              <DonutChart data={byState} />
            ) : (
              <p className="text-muted-foreground py-16 text-center text-sm">No assets yet.</p>
            )}
          </CardContent>
        </Card>
      </div>
      <Card className="mt-4">
        <CardHeader>
          <CardTitle>Latest tickets</CardTitle>
        </CardHeader>
        <CardContent>
          <TicketMiniList tickets={(open.data?.items ?? []).slice(0, 6)} loading={open.isLoading} />
        </CardContent>
      </Card>
    </>
  );
}

function TicketMiniList({
  tickets,
  loading,
}: {
  tickets: {
    id: string;
    number_label: string;
    title: string;
    state: string;
    priority: string;
    created_at: string;
  }[];
  loading: boolean;
}) {
  if (loading) return <Skeleton className="h-32" />;
  if (tickets.length === 0)
    return <p className="text-muted-foreground py-6 text-center text-sm">Nothing here yet.</p>;
  return (
    <ul className="divide-y">
      {tickets.map((t) => (
        <li key={t.id}>
          <Link
            to={`/tickets/${t.id}`}
            className="hover:bg-muted/50 -mx-2 flex items-center gap-3 rounded-md px-2 py-2.5"
          >
            <span className="text-muted-foreground w-24 shrink-0 font-mono text-xs">
              {t.number_label}
            </span>
            <span className="min-w-0 flex-1 truncate font-medium">{t.title}</span>
            <StatusBadge value={t.priority} />
            <StatusBadge value={t.state} />
            <span className="text-muted-foreground hidden w-28 text-right text-xs sm:block">
              {timeAgo(t.created_at)}
            </span>
          </Link>
        </li>
      ))}
    </ul>
  );
}

function RequesterDashboard() {
  const tickets = useTickets({ limit: 50 });
  const assets = useMyAssets();
  const items = tickets.data?.items ?? [];
  const active = items.filter((t) => t.state !== "closed");
  return (
    <>
      <div className="grid gap-4 sm:grid-cols-2">
        <StatCard
          label="Your open tickets"
          value={active.length}
          icon={ClipboardList}
          loading={tickets.isLoading}
        />
        <StatCard
          label="Assets you hold"
          value={assets.data?.length ?? 0}
          icon={Boxes}
          loading={assets.isLoading}
        />
      </div>
      <Card className="mt-4">
        <CardHeader>
          <CardTitle>Your recent tickets</CardTitle>
          <CardDescription>Need something? Raise a request and track it here.</CardDescription>
        </CardHeader>
        <CardContent>
          <TicketMiniList tickets={items.slice(0, 8)} loading={tickets.isLoading} />
        </CardContent>
      </Card>
    </>
  );
}

export function DashboardPage() {
  const { user, can } = useAuth();
  const staff = can("admin", "technician", "auditor");
  return (
    <>
      <PageHeader
        title={`Welcome back, ${user?.display_name.split(" ")[0] ?? ""}`}
        description={
          staff
            ? "Here's how service and assets are doing."
            : "Your requests and equipment at a glance."
        }
        actions={
          can("admin", "technician", "requester") && (
            <Button asChild>
              <Link to="/tickets?new=1">New ticket</Link>
            </Button>
          )
        }
      />
      {staff ? <StaffDashboard /> : <RequesterDashboard />}
    </>
  );
}
