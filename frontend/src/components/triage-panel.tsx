import { useQuery } from "@tanstack/react-query";
import { Check, Sparkles, X } from "lucide-react";
import { StatusBadge } from "@/components/status-badge";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { api } from "@/lib/api";
import { useDirectory } from "@/lib/directory";
import { humanize } from "@/lib/format";
import { useAction } from "@/lib/queries";
import { suggestion, ticket, type Ticket } from "@/lib/schemas";

const SOURCE: Record<string, string> = {
  llm: "AI model",
  rules: "Keyword rules",
  rules_fallback: "Keyword rules (model unavailable)",
};

/** A proposed category, priority and assignee for a new ticket. A person accepts or rejects it. */
export function TriagePanel({ t }: { t: Ticket }) {
  const { name } = useDirectory();
  const key = ["ticket", t.id, "triage"];
  const query = useQuery({
    queryKey: key,
    queryFn: () => api(`/tickets/${t.id}/triage`, { schema: suggestion }),
    retry: false,
  });
  const refresh = [key, ["ticket", t.id], ["tickets"]];
  const accept = useAction(
    () =>
      api(`/tickets/${t.id}/triage/accept`, {
        method: "POST",
        version: t.version,
        schema: ticket,
      }),
    { invalidate: refresh, success: "Suggestion applied" },
  );
  const reject = useAction(
    () => api(`/tickets/${t.id}/triage/reject`, { method: "POST", schema: suggestion }),
    { invalidate: refresh, success: "Suggestion dismissed" },
  );

  const s = query.data;
  if (!s || s.status === "rejected") return null;
  const pending = s.status === "pending";
  const busy = accept.isPending || reject.isPending;
  return (
    <Card>
      <CardHeader>
        <CardTitle className="flex items-center gap-2">
          <Sparkles className="text-primary size-4" aria-hidden /> Suggested triage
        </CardTitle>
        <CardDescription>
          {SOURCE[s.source]} · {Math.round(s.confidence * 100)}% confident
        </CardDescription>
      </CardHeader>
      <CardContent className="space-y-4">
        <dl className="grid grid-cols-[auto_1fr] items-center gap-x-4 gap-y-2 text-sm">
          <dt className="text-muted-foreground">Category</dt>
          <dd>{humanize(s.category)}</dd>
          <dt className="text-muted-foreground">Priority</dt>
          <dd>
            <StatusBadge value={s.priority} />
          </dd>
          <dt className="text-muted-foreground">Assignee</dt>
          <dd>{name(s.assignee_id)}</dd>
        </dl>
        <p className="text-muted-foreground text-sm break-words">{s.rationale}</p>
        {pending ? (
          <div className="flex gap-2">
            <Button size="sm" disabled={busy} onClick={() => accept.mutate()}>
              <Check className="size-4" /> Apply
            </Button>
            <Button size="sm" variant="outline" disabled={busy} onClick={() => reject.mutate()}>
              <X className="size-4" /> Dismiss
            </Button>
          </div>
        ) : (
          <Badge tone="success">Applied</Badge>
        )}
      </CardContent>
    </Card>
  );
}
