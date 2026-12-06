import { useState } from "react";
import { useAuth } from "@/auth/auth";
import { PageHeader } from "@/components/page-header";
import { ErrorState } from "@/components/states";
import { StatusBadge } from "@/components/status-badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { Skeleton } from "@/components/ui/skeleton";
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table";
import { api } from "@/lib/api";
import { humanize } from "@/lib/format";
import { useAction, useSlaCalendar, useSlaPolicies } from "@/lib/queries";
import { policy, priorities } from "@/lib/schemas";
import { z } from "zod";

const DAYS = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"];

export function SlaPage() {
  const { can } = useAuth();
  const admin = can("admin");
  const policies = useSlaPolicies();
  const calendar = useSlaCalendar();
  // Only the user's edits are state; untouched fields always show the server value.
  const [edits, setEdits] = useState<Record<string, { response?: string; resolution?: string }>>(
    {},
  );
  const draft: Record<string, { response: string; resolution: string }> = Object.fromEntries(
    (policies.data ?? []).map((p) => [
      p.priority,
      {
        response: edits[p.priority]?.response ?? String(p.response_minutes),
        resolution: edits[p.priority]?.resolution ?? String(p.resolution_minutes),
      },
    ]),
  );

  const save = useAction(
    () =>
      api("/sla/policies", {
        method: "PUT",
        schema: z.array(policy),
        body: {
          policies: priorities.map((p) => ({
            priority: p,
            response_minutes: Number(draft[p]?.response),
            resolution_minutes: Number(draft[p]?.resolution),
          })),
        },
      }),
    {
      invalidate: [["sla", "policies"]],
      success: "SLA targets saved",
      onSuccess: () => setEdits({}),
    },
  );
  const valid = priorities.every((p) =>
    [draft[p]?.response, draft[p]?.resolution].every((v) => /^[1-9]\d{0,5}$/.test(v ?? "")),
  );
  const dirty = (policies.data ?? []).some(
    (p) =>
      draft[p.priority]?.response !== String(p.response_minutes) ||
      draft[p.priority]?.resolution !== String(p.resolution_minutes),
  );

  return (
    <>
      <PageHeader
        title="SLA settings"
        description="Targets are counted in business hours on your working calendar."
      />
      <div className="grid gap-4 lg:grid-cols-3">
        <Card className="lg:col-span-2">
          <CardHeader>
            <CardTitle>Targets by priority</CardTitle>
            <CardDescription>
              Minutes of working time allowed to respond and to resolve.
            </CardDescription>
          </CardHeader>
          <CardContent>
            {policies.isLoading ? (
              <Skeleton className="h-48" />
            ) : policies.error ? (
              <ErrorState error={policies.error} retry={() => policies.refetch()} />
            ) : (
              <>
                <Table>
                  <TableHeader>
                    <TableRow>
                      <TableHead>Priority</TableHead>
                      <TableHead>Response (min)</TableHead>
                      <TableHead>Resolution (min)</TableHead>
                    </TableRow>
                  </TableHeader>
                  <TableBody>
                    {priorities.map((p) => (
                      <TableRow key={p}>
                        <TableCell>
                          <StatusBadge value={p} />
                        </TableCell>
                        {(["response", "resolution"] as const).map((k) => (
                          <TableCell key={k}>
                            <Input
                              aria-label={`${humanize(p)} ${k} minutes`}
                              inputMode="numeric"
                              className="h-8 w-28 tabular-nums"
                              disabled={!admin}
                              value={draft[p]?.[k] ?? ""}
                              onChange={(e) =>
                                setEdits((d) => ({ ...d, [p]: { ...d[p], [k]: e.target.value } }))
                              }
                            />
                          </TableCell>
                        ))}
                      </TableRow>
                    ))}
                  </TableBody>
                </Table>
                {admin && (
                  <div className="mt-4 flex justify-end">
                    <Button
                      onClick={() => save.mutate()}
                      disabled={!valid || !dirty || save.isPending}
                    >
                      {save.isPending ? "Saving…" : "Save targets"}
                    </Button>
                  </div>
                )}
              </>
            )}
          </CardContent>
        </Card>
        <Card>
          <CardHeader>
            <CardTitle>Business calendar</CardTitle>
            <CardDescription>
              {calendar.data ? `Time zone ${calendar.data.tz}` : "Working hours"}
            </CardDescription>
          </CardHeader>
          <CardContent>
            {calendar.isLoading ? (
              <Skeleton className="h-40" />
            ) : calendar.error ? (
              <ErrorState error={calendar.error} />
            ) : (
              <ul className="space-y-2 text-sm">
                {DAYS.map((d) => {
                  const spans = calendar.data?.weekly_hours[d] ?? [];
                  return (
                    <li key={d} className="flex justify-between">
                      <span className="text-muted-foreground">{humanize(d)}</span>
                      <span className="tabular-nums">
                        {spans.length ? spans.map((s) => s.join("–")).join(", ") : "Closed"}
                      </span>
                    </li>
                  );
                })}
              </ul>
            )}
          </CardContent>
        </Card>
      </div>
    </>
  );
}
