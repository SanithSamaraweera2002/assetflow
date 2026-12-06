import { zodResolver } from "@hookform/resolvers/zod";
import { ArrowLeft, Lock, Paperclip, Send } from "lucide-react";
import { useState } from "react";
import { useForm } from "react-hook-form";
import { Link, useParams } from "react-router-dom";
import { z } from "zod";
import { useAuth } from "@/auth/auth";
import { DescriptionList } from "@/components/field";
import { ReasonDialog } from "@/components/reason-dialog";
import { ErrorState } from "@/components/states";
import { StatusBadge } from "@/components/status-badge";
import { TriagePanel } from "@/components/triage-panel";
import { Avatar, AvatarFallback } from "@/components/ui/avatar";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import { Skeleton } from "@/components/ui/skeleton";
import { Textarea } from "@/components/ui/textarea";
import { api, ApiError } from "@/lib/api";
import { useDirectory } from "@/lib/directory";
import { formatDateTime, formatDuration, humanize, initials, timeAgo } from "@/lib/format";
import { ticketMoveLabel, ticketMoves } from "@/lib/lifecycle";
import {
  useAction,
  useComments,
  useInfiniteList,
  useTeams,
  useTicket,
  useTicketEvents,
} from "@/lib/queries";
import { priorities, ticket, type Clock, type Priority, type TicketState } from "@/lib/schemas";
import { attachment } from "@/lib/schemas-extra";
import { cn } from "@/lib/utils";

function SlaClocks({ clocks }: { clocks: Clock[] }) {
  return (
    <div className="space-y-3">
      {clocks.map((c) => {
        const breached = !!c.breached_at;
        return (
          <div key={c.target} className="flex items-center justify-between gap-3">
            <div>
              <p className="text-sm font-medium">{humanize(c.target)}</p>
              <p className="text-muted-foreground text-xs">
                {c.state === "pending"
                  ? "Starts at triage"
                  : c.state === "stopped"
                    ? breached
                      ? "Stopped after breach"
                      : "Met"
                    : c.due_at
                      ? `Due ${formatDateTime(c.due_at)}`
                      : `${formatDuration(c.remaining_seconds)} left when resumed`}
              </p>
            </div>
            {breached ? <Badge tone="danger">Breached</Badge> : <StatusBadge value={c.state} />}
          </div>
        );
      })}
    </div>
  );
}

const commentSchema = z.object({
  body: z.string().trim().min(1, "Write a comment first").max(5000),
});

function Comments({ ticketId, closed }: { ticketId: string; closed: boolean }) {
  const { can } = useAuth();
  const { name } = useDirectory();
  const comments = useComments(ticketId);
  const staff = can("admin", "technician");
  const [internal, setInternal] = useState(false);
  const form = useForm<z.infer<typeof commentSchema>>({
    resolver: zodResolver(commentSchema),
    defaultValues: { body: "" },
  });
  const post = useAction(
    (body: string) =>
      api(`/tickets/${ticketId}/comments`, {
        method: "POST",
        body: { body, visibility: internal ? "internal" : "public" },
      }),
    { invalidate: [["ticket", ticketId], ["tickets"]], onSuccess: () => form.reset() },
  );
  const items = comments.data?.items ?? [];
  return (
    <Card>
      <CardHeader>
        <CardTitle>Conversation</CardTitle>
        {staff && <CardDescription>Internal notes are only visible to staff.</CardDescription>}
      </CardHeader>
      <CardContent className="space-y-5">
        {comments.isLoading && <Skeleton className="h-20" />}
        {!comments.isLoading && items.length === 0 && (
          <p className="text-muted-foreground text-sm">No comments yet.</p>
        )}
        <ul className="space-y-5">
          {items.map((c) => (
            <li key={c.id} className="flex gap-3">
              <Avatar className="size-8">
                <AvatarFallback>{initials(name(c.author_id).replace("You", "Me"))}</AvatarFallback>
              </Avatar>
              <div
                className={cn(
                  "min-w-0 flex-1 space-y-1 rounded-lg border p-3",
                  c.visibility === "internal" && "border-warning/40 bg-warning/5",
                )}
              >
                <div className="flex flex-wrap items-center gap-2 text-xs">
                  <span className="text-sm font-medium">{name(c.author_id)}</span>
                  <span className="text-muted-foreground">{timeAgo(c.created_at)}</span>
                  {c.visibility === "internal" && (
                    <Badge tone="warning">
                      <Lock /> Internal
                    </Badge>
                  )}
                </div>
                <p className="text-sm break-words whitespace-pre-wrap">{c.body}</p>
              </div>
            </li>
          ))}
        </ul>
        {!closed && (
          <form
            onSubmit={form.handleSubmit((v) => post.mutate(v.body))}
            className="space-y-3 border-t pt-5"
            noValidate
          >
            <Textarea
              aria-label="Add a comment"
              placeholder={internal ? "Add an internal note…" : "Write a reply…"}
              aria-invalid={!!form.formState.errors.body}
              {...form.register("body")}
            />
            {form.formState.errors.body && (
              <p role="alert" className="text-destructive text-xs">
                {form.formState.errors.body.message}
              </p>
            )}
            <div className="flex items-center justify-between">
              {staff ? (
                <label className="text-muted-foreground flex cursor-pointer items-center gap-2 text-sm">
                  <input
                    type="checkbox"
                    checked={internal}
                    onChange={(e) => setInternal(e.target.checked)}
                    className="accent-[var(--primary)]"
                  />
                  Internal note
                </label>
              ) : (
                <span />
              )}
              <Button type="submit" size="sm" disabled={post.isPending}>
                <Send /> {internal ? "Add note" : "Reply"}
              </Button>
            </div>
          </form>
        )}
      </CardContent>
    </Card>
  );
}

async function sha256(file: File) {
  const digest = await crypto.subtle.digest("SHA-256", await file.arrayBuffer());
  return [...new Uint8Array(digest)].map((b) => b.toString(16).padStart(2, "0")).join("");
}

const ACCEPTED = ["image/png", "image/jpeg", "application/pdf", "text/plain", "text/csv"];
const MAX_BYTES = 10 * 1024 * 1024;

function Attachments({ ticketId, closed }: { ticketId: string; closed: boolean }) {
  const list = useInfiniteList(
    ["ticket", ticketId, "attachments"],
    `/tickets/${ticketId}/attachments`,
    attachment,
    { limit: 50 },
  );
  const add = useAction(
    async (file: File) => {
      if (!ACCEPTED.includes(file.type))
        throw new ApiError(422, {
          title: "File type not allowed",
          detail: "Use PNG, JPEG, PDF, plain text or CSV.",
        });
      if (file.size > MAX_BYTES)
        throw new ApiError(422, { title: "File too large", detail: "The limit is 10 MiB." });
      return api(`/tickets/${ticketId}/attachments`, {
        method: "POST",
        body: {
          filename: file.name,
          content_type: file.type,
          size_bytes: file.size,
          sha256: await sha256(file),
        },
      });
    },
    { invalidate: [["ticket", ticketId, "attachments"]], success: "Attachment recorded" },
  );
  const items = list.data?.items ?? [];
  return (
    <Card>
      <CardHeader>
        <CardTitle>Attachments</CardTitle>
        <CardDescription>
          The name, size and checksum are recorded; file contents are not stored yet.
        </CardDescription>
      </CardHeader>
      <CardContent className="space-y-3">
        {items.length === 0 && <p className="text-muted-foreground text-sm">Nothing attached.</p>}
        <ul className="space-y-2">
          {items.map((a) => (
            <li key={a.id} className="flex items-center gap-2 text-sm">
              <Paperclip className="text-muted-foreground size-4 shrink-0" />
              <span className="min-w-0 flex-1 truncate">{a.filename}</span>
              <span className="text-muted-foreground text-xs">
                {(a.size_bytes / 1024).toFixed(1)} KB
              </span>
            </li>
          ))}
        </ul>
        {!closed && (
          <Button asChild variant="outline" size="sm" className="w-full">
            <label className="cursor-pointer">
              <Paperclip /> Add attachment
              <input
                type="file"
                className="sr-only"
                onChange={(e) => {
                  const file = e.target.files?.[0];
                  if (file) add.mutate(file);
                  e.target.value = "";
                }}
              />
            </label>
          </Button>
        )}
      </CardContent>
    </Card>
  );
}

function Timeline({ ticketId }: { ticketId: string }) {
  const events = useTicketEvents(ticketId);
  const { name } = useDirectory();
  return (
    <Card>
      <CardHeader>
        <CardTitle>Activity</CardTitle>
      </CardHeader>
      <CardContent>
        <ol className="border-border relative ml-1.5 space-y-4 border-l pl-5">
          {(events.data?.items ?? []).map((e) => (
            <li key={e.id} className="relative text-sm">
              <span className="bg-primary ring-card absolute top-1.5 -left-[25px] size-2 rounded-full ring-4" />
              <p>
                {e.from_state ? (
                  <>
                    Moved to <StatusBadge value={e.to_state} />
                  </>
                ) : (
                  <>
                    Created as <StatusBadge value={e.to_state} />
                  </>
                )}
              </p>
              <p className="text-muted-foreground text-xs">
                {name(e.actor_id)} · {timeAgo(e.occurred_at)}
              </p>
              {e.reason && <p className="mt-1 text-sm">{e.reason}</p>}
            </li>
          ))}
        </ol>
      </CardContent>
    </Card>
  );
}

export function TicketDetailPage() {
  const { id = "" } = useParams();
  const { user, can } = useAuth();
  const { name, users, canList } = useDirectory();
  const query = useTicket(id);
  const t = query.data;
  const teams = useTeams(can("admin", "technician", "auditor"));
  const teamName = (teamId: string | null) =>
    teamId ? ((teams.data ?? []).find((x) => x.id === teamId)?.name ?? "Team") : "None";
  const [move, setMove] = useState<TicketState | null>(null);
  const refresh: string[][] = [["ticket", id], ["tickets"]];

  const transition = useAction(
    (v: { to: TicketState; reason?: string }) =>
      api(`/tickets/${id}/transitions`, {
        method: "POST",
        version: t?.version,
        idempotent: true,
        schema: ticket,
        body: { to_state: v.to, reason: v.reason },
      }),
    { invalidate: refresh, success: "Ticket updated", onSuccess: () => setMove(null) },
  );
  const update = useAction(
    (changes: Record<string, unknown>) =>
      api(`/tickets/${id}`, {
        method: "PATCH",
        version: t?.version,
        schema: ticket,
        body: changes,
      }),
    { invalidate: refresh, success: "Ticket updated" },
  );

  if (query.isLoading) return <Skeleton className="h-96" />;
  if (query.error || !t || !user)
    return (
      <ErrorState
        error={query.error ?? new ApiError(404, { title: "Ticket not found" })}
        retry={() => query.refetch()}
      />
    );

  const staff = can("admin", "technician");
  const moves = ticketMoves(t.state, user.role, t.requester_id === user.id);
  const closed = t.state === "closed";
  return (
    <>
      <Link
        to="/tickets"
        className="text-muted-foreground hover:text-foreground mb-4 inline-flex items-center gap-1.5 text-sm"
      >
        <ArrowLeft className="size-4" /> Tickets
      </Link>
      <div className="mb-6 flex flex-wrap items-start justify-between gap-4">
        <div className="min-w-0 space-y-2">
          <div className="flex items-center gap-2">
            <span className="text-muted-foreground font-mono text-sm">{t.number_label}</span>
            <StatusBadge value={t.state} />
            <StatusBadge value={t.priority} />
          </div>
          <h1 className="text-2xl font-semibold tracking-tight break-words">{t.title}</h1>
        </div>
        <div className="flex flex-wrap gap-2">
          {moves.map((to) => (
            <Button
              key={to}
              variant={to === "closed" ? "outline" : "default"}
              size="sm"
              onClick={() => setMove(to)}
            >
              {ticketMoveLabel(t.state, to)}
            </Button>
          ))}
        </div>
      </div>
      <div className="grid gap-4 lg:grid-cols-3">
        <div className="space-y-4 lg:col-span-2">
          <Card>
            <CardHeader>
              <CardTitle>Description</CardTitle>
            </CardHeader>
            <CardContent>
              {t.description ? (
                <p className="text-sm break-words whitespace-pre-wrap">{t.description}</p>
              ) : (
                <p className="text-muted-foreground text-sm">No description provided.</p>
              )}
            </CardContent>
          </Card>
          <Comments ticketId={t.id} closed={closed} />
        </div>
        <div className="space-y-4">
          <Card>
            <CardHeader>
              <CardTitle>Details</CardTitle>
            </CardHeader>
            <CardContent className="space-y-4">
              <DescriptionList
                items={[
                  { label: "Requester", value: name(t.requester_id) },
                  { label: "Category", value: humanize(t.category) },
                  { label: "Team", value: teamName(t.team_id) },
                  { label: "Created", value: formatDateTime(t.created_at) },
                  { label: "Updated", value: formatDateTime(t.updated_at) },
                ]}
              />
              {staff && !closed && (
                <div className="grid gap-3 border-t pt-4">
                  <div className="grid gap-1.5">
                    <span className="text-muted-foreground text-xs">Priority</span>
                    <Select
                      value={t.priority}
                      onValueChange={(v) => update.mutate({ priority: v as Priority })}
                    >
                      <SelectTrigger aria-label="Priority">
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
                  </div>
                  <div className="grid gap-1.5">
                    <span className="text-muted-foreground text-xs">Team</span>
                    <Select
                      value={t.team_id ?? ""}
                      onValueChange={(v) => update.mutate({ team_id: v })}
                    >
                      <SelectTrigger aria-label="Team">
                        <SelectValue placeholder="No team" />
                      </SelectTrigger>
                      <SelectContent>
                        {(teams.data ?? []).map((x) => (
                          <SelectItem key={x.id} value={x.id}>
                            {x.name}
                          </SelectItem>
                        ))}
                      </SelectContent>
                    </Select>
                  </div>
                  <div className="grid gap-1.5">
                    <span className="text-muted-foreground text-xs">Assignee</span>
                    {canList ? (
                      <Select
                        value={t.assignee_id ?? ""}
                        onValueChange={(v) => update.mutate({ assignee_id: v })}
                      >
                        <SelectTrigger aria-label="Assignee">
                          <SelectValue placeholder="Unassigned" />
                        </SelectTrigger>
                        <SelectContent>
                          {users
                            .filter(
                              (u) => u.is_active && (u.role === "admin" || u.role === "technician"),
                            )
                            .map((u) => (
                              <SelectItem key={u.id} value={u.id}>
                                {u.display_name}
                              </SelectItem>
                            ))}
                        </SelectContent>
                      </Select>
                    ) : (
                      <div className="flex items-center justify-between gap-2">
                        <span className="text-sm">{name(t.assignee_id)}</span>
                        {t.assignee_id !== user.id && (
                          <Button
                            size="sm"
                            variant="outline"
                            onClick={() => update.mutate({ assignee_id: user.id })}
                          >
                            Assign to me
                          </Button>
                        )}
                      </div>
                    )}
                  </div>
                </div>
              )}
              {!staff && (
                <DescriptionList items={[{ label: "Assignee", value: name(t.assignee_id) }]} />
              )}
            </CardContent>
          </Card>
          <Card>
            <CardHeader>
              <CardTitle>Service levels</CardTitle>
              <CardDescription>Counted in business hours</CardDescription>
            </CardHeader>
            <CardContent>
              <SlaClocks clocks={t.sla} />
            </CardContent>
          </Card>
          {staff && !closed && <TriagePanel t={t} />}
          <Attachments ticketId={t.id} closed={closed} />
          <Timeline ticketId={t.id} />
        </div>
      </div>
      <ReasonDialog
        key={move ?? "none"}
        open={move !== null}
        title={move ? ticketMoveLabel(t.state, move) : ""}
        description={
          move ? `${t.number_label} will move from ${humanize(t.state)} to ${humanize(move)}.` : ""
        }
        confirmLabel={move ? ticketMoveLabel(t.state, move) : "Confirm"}
        pending={transition.isPending}
        onCancel={() => setMove(null)}
        onConfirm={(reason) => move && transition.mutate({ to: move, reason })}
      />
    </>
  );
}
