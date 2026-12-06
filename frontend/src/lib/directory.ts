import { useMemo } from "react";
import { useAuth } from "@/auth/auth";
import { useUsers } from "@/lib/queries";
import type { User } from "@/lib/schemas";

/**
 * Resolve user ids to people. Only staff and auditors may list users, so for other roles
 * names fall back to "You" or a short id instead of failing.
 */
export function useDirectory() {
  const { user, can } = useAuth();
  const enabled = can("admin", "technician", "auditor");
  const query = useUsers({ limit: 200 }, enabled);
  const users: User[] = useMemo(() => query.data?.items ?? [], [query.data]);
  const byId = useMemo(() => new Map(users.map((u) => [u.id, u])), [users]);
  const name = (id: string | null | undefined) => {
    if (!id) return "Unassigned";
    if (id === user?.id) return "You";
    return byId.get(id)?.display_name ?? `User ${id.slice(-6)}`;
  };
  return { users, name, canList: enabled };
}
