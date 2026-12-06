import { zodResolver } from "@hookform/resolvers/zod";
import { Plus, Trash2, UsersRound, X } from "lucide-react";
import { useState } from "react";
import { useForm } from "react-hook-form";
import { z } from "zod";
import { useAuth } from "@/auth/auth";
import { Field } from "@/components/field";
import { PageHeader } from "@/components/page-header";
import { EmptyState, ErrorState } from "@/components/states";
import { Badge } from "@/components/ui/badge";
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
import { Input } from "@/components/ui/input";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import { Skeleton } from "@/components/ui/skeleton";
import { api } from "@/lib/api";
import { useDirectory } from "@/lib/directory";
import { applyServerErrors } from "@/lib/forms";
import { humanize } from "@/lib/format";
import { useAction, useTeams } from "@/lib/queries";
import { team as teamSchema, type Team } from "@/lib/schemas";

const schema = z.object({
  name: z.string().trim().min(1, "Enter a name").max(100),
  description: z.string().trim().max(500),
});
type Values = z.infer<typeof schema>;

function TeamDialog({ open, onClose }: { open: boolean; onClose: () => void }) {
  const form = useForm<Values>({
    resolver: zodResolver(schema),
    defaultValues: { name: "", description: "" },
  });
  const err = form.formState.errors;
  const create = useAction(
    (v: Values) => api("/teams", { method: "POST", schema: teamSchema, body: v }),
    {
      invalidate: [["teams"]],
      success: "Team created",
      onSuccess: () => {
        form.reset();
        onClose();
      },
      onError: (e) => {
        if (e.code === "team.name_taken")
          form.setError("name", { message: "A team with this name already exists" });
        else applyServerErrors(e, form.setError);
      },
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
            <DialogTitle>New team</DialogTitle>
            <DialogDescription>
              Teams hear about new tickets and SLA breaches assigned to them.
            </DialogDescription>
          </DialogHeader>
          <Field label="Name" htmlFor="team-name" error={err.name?.message}>
            <Input id="team-name" {...form.register("name")} />
          </Field>
          <Field label="Description" htmlFor="team-description" error={err.description?.message}>
            <Input id="team-description" {...form.register("description")} />
          </Field>
          <DialogFooter>
            <Button type="button" variant="outline" onClick={onClose}>
              Cancel
            </Button>
            <Button type="submit" disabled={create.isPending}>
              {create.isPending ? "Creating…" : "Create team"}
            </Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  );
}

function TeamCard({ team, admin }: { team: Team; admin: boolean }) {
  const { users, name } = useDirectory();
  const [pick, setPick] = useState("");
  const base = `/teams/${team.id}`;
  const add = useAction(
    (userId: string) => api(`${base}/members/${userId}`, { method: "PUT", schema: teamSchema }),
    { invalidate: [["teams"]], success: "Member added", onSuccess: () => setPick("") },
  );
  const remove = useAction(
    (userId: string) => api(`${base}/members/${userId}`, { method: "DELETE", schema: teamSchema }),
    { invalidate: [["teams"]], success: "Member removed" },
  );
  const destroy = useAction(() => api(base, { method: "DELETE" }), {
    invalidate: [["teams"]],
    success: "Team deleted",
  });
  const candidates = users.filter(
    (u) =>
      u.is_active &&
      (u.role === "admin" || u.role === "technician") &&
      !team.member_ids.includes(u.id),
  );
  return (
    <Card>
      <CardHeader className="flex-row items-start justify-between gap-2">
        <div className="space-y-1">
          <CardTitle>{team.name}</CardTitle>
          {team.description && <p className="text-muted-foreground text-sm">{team.description}</p>}
        </div>
        {admin && (
          <Button
            variant="ghost"
            size="icon"
            aria-label={`Delete ${team.name}`}
            disabled={destroy.isPending}
            onClick={() => destroy.mutate(undefined)}
          >
            <Trash2 />
          </Button>
        )}
      </CardHeader>
      <CardContent className="space-y-3">
        {team.member_ids.length === 0 ? (
          <p className="text-muted-foreground text-sm">No members yet.</p>
        ) : (
          <ul className="flex flex-wrap gap-2">
            {team.member_ids.map((id) => (
              <li key={id}>
                <Badge tone="neutral" className="gap-1.5">
                  {name(id)}
                  {admin && (
                    <button
                      type="button"
                      aria-label={`Remove ${name(id)}`}
                      className="hover:text-destructive"
                      onClick={() => remove.mutate(id)}
                    >
                      <X className="size-3" />
                    </button>
                  )}
                </Badge>
              </li>
            ))}
          </ul>
        )}
        {admin && (
          <div className="flex gap-2">
            <Select value={pick} onValueChange={setPick}>
              <SelectTrigger aria-label={`Add member to ${team.name}`}>
                <SelectValue placeholder="Add a member" />
              </SelectTrigger>
              <SelectContent>
                {candidates.map((u) => (
                  <SelectItem key={u.id} value={u.id}>
                    {u.display_name} · {humanize(u.role)}
                  </SelectItem>
                ))}
              </SelectContent>
            </Select>
            <Button disabled={!pick || add.isPending} onClick={() => add.mutate(pick)}>
              Add
            </Button>
          </div>
        )}
      </CardContent>
    </Card>
  );
}

export function TeamsPage() {
  const { can } = useAuth();
  const admin = can("admin");
  const [creating, setCreating] = useState(false);
  const list = useTeams();
  return (
    <>
      <PageHeader
        title="Teams"
        description="Groups of staff who own tickets and are notified together."
        actions={
          admin && (
            <Button onClick={() => setCreating(true)}>
              <Plus /> New team
            </Button>
          )
        }
      />
      {list.isLoading ? (
        <Skeleton className="h-40" />
      ) : list.error ? (
        <ErrorState error={list.error} retry={() => list.refetch()} />
      ) : (list.data ?? []).length === 0 ? (
        <EmptyState icon={UsersRound} title="No teams yet" />
      ) : (
        <div className="grid gap-4 md:grid-cols-2">
          {(list.data ?? []).map((t) => (
            <TeamCard key={t.id} team={t} admin={admin} />
          ))}
        </div>
      )}
      <TeamDialog open={creating} onClose={() => setCreating(false)} />
    </>
  );
}
