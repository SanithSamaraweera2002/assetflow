import { zodResolver } from "@hookform/resolvers/zod";
import { Plus, Users as UsersIcon } from "lucide-react";
import { useState } from "react";
import { useForm } from "react-hook-form";
import { z } from "zod";
import { useAuth } from "@/auth/auth";
import { DataTable, type Column } from "@/components/data-table";
import { Field } from "@/components/field";
import { FilterSelect } from "@/components/filter-select";
import { PageHeader } from "@/components/page-header";
import { StatusBadge } from "@/components/status-badge";
import { Avatar, AvatarFallback } from "@/components/ui/avatar";
import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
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
import { formatDate, humanize, initials } from "@/lib/format";
import { useAction, useUsers } from "@/lib/queries";
import { roles, user as userSchema, type Role, type User } from "@/lib/schemas";

const schema = z.object({
  display_name: z.string().trim().min(1, "Enter a name").max(200),
  email: z.email("Enter a valid email address"),
  password: z.string().min(12, "Use at least 12 characters").max(128),
  role: z.enum(roles),
});
type Values = z.infer<typeof schema>;

function NewUserDialog({ open, onClose }: { open: boolean; onClose: () => void }) {
  const form = useForm<Values>({
    resolver: zodResolver(schema),
    defaultValues: { display_name: "", email: "", password: "", role: "requester" },
  });
  const err = form.formState.errors;
  const create = useAction(
    (v: Values) => api("/users", { method: "POST", schema: userSchema, body: v }),
    {
      invalidate: [["users"]],
      success: "User created",
      onSuccess: () => {
        form.reset();
        onClose();
      },
      onError: (e) => {
        if (e.code === "user.email_taken")
          form.setError("email", { message: "This email is already registered" });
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
            <DialogTitle>Add user</DialogTitle>
            <DialogDescription>
              They can sign in right away with the password you set.
            </DialogDescription>
          </DialogHeader>
          <Field label="Full name" htmlFor="display_name" error={err.display_name?.message}>
            <Input id="display_name" {...form.register("display_name")} />
          </Field>
          <Field label="Email" htmlFor="email" error={err.email?.message}>
            <Input id="email" type="email" {...form.register("email")} />
          </Field>
          <Field
            label="Temporary password"
            htmlFor="password"
            error={err.password?.message}
            hint="At least 12 characters."
          >
            <Input
              id="password"
              type="password"
              autoComplete="new-password"
              {...form.register("password")}
            />
          </Field>
          <Field label="Role" htmlFor="role">
            <Select
              value={form.watch("role")}
              onValueChange={(v) => form.setValue("role", v as Role)}
            >
              <SelectTrigger id="role">
                <SelectValue />
              </SelectTrigger>
              <SelectContent>
                {roles.map((r) => (
                  <SelectItem key={r} value={r}>
                    {humanize(r)}
                  </SelectItem>
                ))}
              </SelectContent>
            </Select>
          </Field>
          <DialogFooter>
            <Button type="button" variant="outline" onClick={onClose}>
              Cancel
            </Button>
            <Button type="submit" disabled={create.isPending}>
              {create.isPending ? "Adding…" : "Add user"}
            </Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  );
}

export function UsersPage() {
  const { user: me, can } = useAuth();
  const admin = can("admin");
  const [role, setRole] = useState("");
  const [creating, setCreating] = useState(false);
  const list = useUsers({ limit: 50, role });
  const patch = useAction(
    (v: { user: User; changes: Record<string, unknown> }) =>
      api(`/users/${v.user.id}`, {
        method: "PATCH",
        version: v.user.version,
        schema: userSchema,
        body: v.changes,
      }),
    { invalidate: [["users"]], success: "User updated" },
  );

  const columns: Column<User>[] = [
    {
      header: "Name",
      cell: (u) => (
        <div className="flex items-center gap-3">
          <Avatar className="size-8">
            <AvatarFallback>{initials(u.display_name)}</AvatarFallback>
          </Avatar>
          <div>
            <div className="font-medium">
              {u.display_name}
              {u.id === me?.id && <span className="text-muted-foreground"> (you)</span>}
            </div>
            <div className="text-muted-foreground text-xs">{u.email}</div>
          </div>
        </div>
      ),
    },
    { header: "Role", cell: (u) => <StatusBadge value={u.role} /> },
    { header: "Status", cell: (u) => <StatusBadge value={u.is_active ? "active" : "inactive"} /> },
    {
      header: "Added",
      cell: (u) => <span className="text-muted-foreground">{formatDate(u.created_at)}</span>,
    },
    ...(admin
      ? [
          {
            header: "",
            className: "text-right",
            cell: (u: User) =>
              u.id === me?.id ? null : (
                <DropdownMenu>
                  <DropdownMenuTrigger asChild>
                    <Button variant="ghost" size="sm" onClick={(e) => e.stopPropagation()}>
                      Manage
                    </Button>
                  </DropdownMenuTrigger>
                  <DropdownMenuContent align="end">
                    <DropdownMenuItem
                      onSelect={() =>
                        patch.mutate({ user: u, changes: { is_active: !u.is_active } })
                      }
                    >
                      {u.is_active ? "Deactivate" : "Reactivate"}
                    </DropdownMenuItem>
                    {roles
                      .filter((r) => r !== u.role)
                      .map((r) => (
                        <DropdownMenuItem
                          key={r}
                          onSelect={() => patch.mutate({ user: u, changes: { role: r } })}
                        >
                          Make {humanize(r)}
                        </DropdownMenuItem>
                      ))}
                  </DropdownMenuContent>
                </DropdownMenu>
              ),
          },
        ]
      : []),
  ];
  return (
    <>
      <PageHeader
        title="Users"
        description="People in your organisation and what they can do."
        actions={
          admin && (
            <Button onClick={() => setCreating(true)}>
              <Plus /> Add user
            </Button>
          )
        }
      />
      <DataTable
        columns={columns}
        rows={list.data?.items}
        rowKey={(u) => u.id}
        loading={list.isLoading}
        error={list.error}
        onRetry={() => list.refetch()}
        hasMore={list.hasNextPage}
        fetchingMore={list.isFetchingNextPage}
        onLoadMore={() => list.fetchNextPage()}
        empty={{ icon: UsersIcon, title: "No users match" }}
        toolbar={<FilterSelect label="Roles" value={role} options={roles} onChange={setRole} />}
      />
      <NewUserDialog open={creating} onClose={() => setCreating(false)} />
    </>
  );
}
