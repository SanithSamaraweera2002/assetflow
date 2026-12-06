import { PageHeader } from "@/components/page-header";
import { DonutChart, SimpleBars } from "@/components/charts";
import { ErrorState } from "@/components/states";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Skeleton } from "@/components/ui/skeleton";
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table";
import { StatusBadge } from "@/components/status-badge";
import { useAuth } from "@/auth/auth";
import { format, parseISO } from "date-fns";
import { formatDuration, formatMoney, formatPercent, humanize } from "@/lib/format";
import {
  useAssetCounts,
  useDepreciation,
  useMttr,
  useSlaReport,
  useUtilisation,
  useWarranty,
} from "@/lib/queries";

function Panel({
  title,
  description,
  loading,
  error,
  children,
  className,
}: {
  title: string;
  description?: string;
  loading: boolean;
  error: unknown;
  children: React.ReactNode;
  className?: string;
}) {
  return (
    <Card className={className}>
      <CardHeader>
        <CardTitle>{title}</CardTitle>
        {description && <CardDescription>{description}</CardDescription>}
      </CardHeader>
      <CardContent>
        {loading ? <Skeleton className="h-52" /> : error ? <ErrorState error={error} /> : children}
      </CardContent>
    </Card>
  );
}

export function ReportsPage() {
  const { can } = useAuth();
  const finance = can("admin", "auditor");
  const counts = useAssetCounts();
  const utilisation = useUtilisation();
  const sla = useSlaReport();
  const mttr = useMttr();
  const warranty = useWarranty(12);
  const depreciation = useDepreciation(finance);

  const byType = (() => {
    const m = new Map<string, Record<string, number | string>>();
    for (const c of counts.data ?? []) {
      const row = m.get(c.type) ?? { type: humanize(c.type) };
      row[c.state] = ((row[c.state] as number) ?? 0) + c.count;
      m.set(c.type, row);
    }
    return [...m.values()];
  })();
  const states = [...new Set((counts.data ?? []).map((c) => c.state))];

  return (
    <>
      <PageHeader
        title="Reports"
        description="Live figures for your organisation. Cached briefly in your browser."
      />
      <div className="grid gap-4 lg:grid-cols-2">
        <Panel title="Assets by type and state" loading={counts.isLoading} error={counts.error}>
          {byType.length ? (
            <SimpleBars
              data={byType}
              xKey="type"
              bars={states.map((s) => ({ key: s, name: humanize(s) }))}
            />
          ) : (
            <p className="text-muted-foreground py-16 text-center text-sm">No assets yet.</p>
          )}
        </Panel>
        <Panel
          title="Utilisation"
          description="Share of assignable assets currently assigned"
          loading={utilisation.isLoading}
          error={utilisation.error}
        >
          {(utilisation.data ?? []).length ? (
            <Table>
              <TableHeader>
                <TableRow>
                  <TableHead>Type</TableHead>
                  <TableHead className="text-right">Assigned</TableHead>
                  <TableHead className="text-right">In stock</TableHead>
                  <TableHead className="text-right">Utilisation</TableHead>
                </TableRow>
              </TableHeader>
              <TableBody>
                {(utilisation.data ?? []).map((r) => (
                  <TableRow key={r.type}>
                    <TableCell className="font-medium">{humanize(r.type)}</TableCell>
                    <TableCell className="text-right tabular-nums">{r.assigned}</TableCell>
                    <TableCell className="text-right tabular-nums">{r.available}</TableCell>
                    <TableCell className="text-right tabular-nums">
                      {formatPercent(r.utilisation)}
                    </TableCell>
                  </TableRow>
                ))}
              </TableBody>
            </Table>
          ) : (
            <p className="text-muted-foreground py-10 text-center text-sm">Nothing to show yet.</p>
          )}
        </Panel>
        <Panel
          title="Warranty forecast"
          description={`Next 12 months · ${warranty.data?.expired ?? 0} already expired`}
          loading={warranty.isLoading}
          error={warranty.error}
        >
          {(warranty.data?.upcoming ?? []).length ? (
            <SimpleBars
              data={(warranty.data?.upcoming ?? []).map((u) => ({
                month: format(parseISO(u.month), "MMM yy"),
                count: u.count,
              }))}
              xKey="month"
              bars={[{ key: "count", name: "Warranties ending" }]}
            />
          ) : (
            <p className="text-muted-foreground py-16 text-center text-sm">
              No warranties end in the next year.
            </p>
          )}
        </Panel>
        <Panel
          title="SLA performance"
          description="Breaches by priority and target"
          loading={sla.isLoading}
          error={sla.error}
        >
          {(sla.data ?? []).length ? (
            <Table>
              <TableHeader>
                <TableRow>
                  <TableHead>Priority</TableHead>
                  <TableHead>Target</TableHead>
                  <TableHead className="text-right">Clocks</TableHead>
                  <TableHead className="text-right">Breached</TableHead>
                  <TableHead className="text-right">Rate</TableHead>
                </TableRow>
              </TableHeader>
              <TableBody>
                {(sla.data ?? []).map((r) => (
                  <TableRow key={`${r.priority}-${r.target}`}>
                    <TableCell>
                      <StatusBadge value={r.priority} />
                    </TableCell>
                    <TableCell>{humanize(r.target)}</TableCell>
                    <TableCell className="text-right tabular-nums">{r.total}</TableCell>
                    <TableCell className="text-right tabular-nums">{r.breached}</TableCell>
                    <TableCell className="text-right tabular-nums">
                      {formatPercent(r.breach_rate)}
                    </TableCell>
                  </TableRow>
                ))}
              </TableBody>
            </Table>
          ) : (
            <p className="text-muted-foreground py-10 text-center text-sm">
              No tickets have started an SLA clock yet.
            </p>
          )}
        </Panel>
        <Panel
          title="Time to resolve"
          description="Mean per priority. Business time excludes waiting and off-hours."
          loading={mttr.isLoading}
          error={mttr.error}
          className={finance ? "" : "lg:col-span-2"}
        >
          {(mttr.data ?? []).length ? (
            <Table>
              <TableHeader>
                <TableRow>
                  <TableHead>Priority</TableHead>
                  <TableHead className="text-right">Resolved</TableHead>
                  <TableHead className="text-right">Wall clock</TableHead>
                  <TableHead className="text-right">Business time</TableHead>
                </TableRow>
              </TableHeader>
              <TableBody>
                {(mttr.data ?? []).map((r) => (
                  <TableRow key={r.priority}>
                    <TableCell>
                      <StatusBadge value={r.priority} />
                    </TableCell>
                    <TableCell className="text-right tabular-nums">{r.resolved}</TableCell>
                    <TableCell className="text-right tabular-nums">
                      {formatDuration(r.wall_clock_seconds)}
                    </TableCell>
                    <TableCell className="text-right tabular-nums">
                      {r.business_seconds === null ? "—" : formatDuration(r.business_seconds)}
                    </TableCell>
                  </TableRow>
                ))}
              </TableBody>
            </Table>
          ) : (
            <p className="text-muted-foreground py-10 text-center text-sm">
              No resolved tickets yet.
            </p>
          )}
        </Panel>
        {finance && (
          <Panel
            title="Depreciation"
            description={`Straight line, as of ${depreciation.data ? format(parseISO(depreciation.data.as_of), "d MMM yyyy") : "today"}`}
            loading={depreciation.isLoading}
            error={depreciation.error}
          >
            {depreciation.data && depreciation.data.rows.length ? (
              <div className="grid gap-4 sm:grid-cols-2">
                <DonutChart
                  data={depreciation.data.rows.map((r) => ({
                    name: r.type,
                    value: Math.round(r.book_value),
                  }))}
                />
                <dl className="space-y-3 self-center">
                  {[
                    ["Purchase cost", depreciation.data.total_cost],
                    ["Accumulated", depreciation.data.total_accumulated],
                    ["Book value", depreciation.data.total_book_value],
                  ].map(([label, value]) => (
                    <div
                      key={label as string}
                      className="flex items-baseline justify-between border-b pb-2"
                    >
                      <dt className="text-muted-foreground text-sm">{label}</dt>
                      <dd className="font-semibold tabular-nums">{formatMoney(value as number)}</dd>
                    </div>
                  ))}
                </dl>
              </div>
            ) : (
              <p className="text-muted-foreground py-16 text-center text-sm">
                No depreciable assets yet.
              </p>
            )}
          </Panel>
        )}
      </div>
    </>
  );
}
