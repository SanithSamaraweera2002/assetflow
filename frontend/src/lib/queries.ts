import {
  useInfiniteQuery,
  useMutation,
  useQuery,
  useQueryClient,
  type QueryKey,
} from "@tanstack/react-query";
import { toast } from "sonner";
import { z } from "zod";
import { api, ApiError } from "@/lib/api";
import {
  asset,
  assetHistory,
  auditEntry,
  calendar,
  comment,
  depreciation,
  maintenanceRecord,
  mttrRow,
  notification,
  page,
  policy,
  seats,
  slaRow,
  stateCount,
  team,
  ticket,
  ticketEvent,
  user,
  utilisationRow,
  verify,
  volumePoint,
  warranty,
} from "@/lib/schemas";

type Query = Record<string, string | number | boolean | undefined | null>;

/** Cursor-paginated list: pages are appended with "Load more". */
export function useInfiniteList<S extends z.ZodType>(
  key: QueryKey,
  path: string,
  item: S,
  query: Query = {},
  enabled = true,
) {
  const schema = page(item);
  return useInfiniteQuery({
    queryKey: [...key, query],
    enabled,
    initialPageParam: undefined as string | undefined,
    queryFn: ({ pageParam }) => api(path, { schema, query: { ...query, cursor: pageParam } }),
    getNextPageParam: (last) => last.next_cursor ?? undefined,
    select: (data) => ({
      items: data.pages.flatMap((p) => p.items) as z.infer<S>[],
    }),
  });
}

export const useAssets = (query: Query, enabled = true) =>
  useInfiniteList(["assets"], "/assets", asset, query, enabled);
export const useMyAssets = () =>
  useQuery({
    queryKey: ["assets", "mine"],
    queryFn: () => api("/me/assets", { schema: z.array(asset) }),
  });
export const useTickets = (query: Query) => useInfiniteList(["tickets"], "/tickets", ticket, query);
export const useUsers = (query: Query = {}, enabled = true) =>
  useInfiniteList(["users"], "/users", user, query, enabled);
export const useTeams = (enabled = true) =>
  useQuery({
    queryKey: ["teams"],
    enabled,
    queryFn: () => api("/teams", { schema: z.array(team) }),
  });
export const useMaintenance = (assetId: string, enabled = true) =>
  useQuery({
    queryKey: ["asset", assetId, "maintenance"],
    enabled,
    queryFn: () => api(`/assets/${assetId}/maintenance`, { schema: z.array(maintenanceRecord) }),
  });
export const useSeats = (assetId: string, enabled = true) =>
  useQuery({
    queryKey: ["asset", assetId, "seats"],
    enabled,
    queryFn: () => api(`/assets/${assetId}/seats`, { schema: seats }),
  });
export const useAudit = (query: Query) => useInfiniteList(["audit"], "/audit", auditEntry, query);
export const useNotifications = (query: Query = {}) =>
  useInfiniteList(["notifications"], "/me/notifications", notification, query);

export const useAsset = (id: string) =>
  useQuery({ queryKey: ["asset", id], queryFn: () => api(`/assets/${id}`, { schema: asset }) });
export const useAssetHistory = (id: string) =>
  useInfiniteList(["asset", id, "history"], `/assets/${id}/history`, assetHistory, { limit: 50 });
export const useTicket = (id: string) =>
  useQuery({ queryKey: ["ticket", id], queryFn: () => api(`/tickets/${id}`, { schema: ticket }) });
export const useTicketEvents = (id: string) =>
  useInfiniteList(["ticket", id, "events"], `/tickets/${id}/events`, ticketEvent, { limit: 50 });
export const useComments = (id: string) =>
  useInfiniteList(["ticket", id, "comments"], `/tickets/${id}/comments`, comment, { limit: 100 });

const useReport = <S extends z.ZodType>(path: string, schema: S, query?: Query, enabled = true) =>
  useQuery({
    queryKey: ["report", path, query],
    queryFn: () => api(`/reports/${path}`, { schema, query }),
    enabled,
    staleTime: 30_000,
  });
export const useAssetCounts = () => useReport("asset-state-counts", z.array(stateCount));
export const useUtilisation = () => useReport("utilisation", z.array(utilisationRow));
export const useVolume = (from: string, to: string) =>
  useReport("ticket-volume", z.array(volumePoint), { from, to });
export const useSlaReport = () => useReport("sla", z.array(slaRow));
export const useMttr = () => useReport("mttr", z.array(mttrRow));
export const useWarranty = (months: number) => useReport("warranty-forecast", warranty, { months });
export const useDepreciation = (enabled: boolean) =>
  useReport("depreciation", depreciation, undefined, enabled);

export const useSlaPolicies = () =>
  useQuery({
    queryKey: ["sla", "policies"],
    queryFn: () => api("/sla/policies", { schema: z.array(policy) }),
  });
export const useSlaCalendar = () =>
  useQuery({
    queryKey: ["sla", "calendar"],
    queryFn: () => api("/sla/calendar", { schema: calendar }),
  });
export const useAuditVerify = () =>
  useMutation({ mutationFn: () => api("/audit/verify", { schema: verify }) });

/**
 * Mutation that reports API problems as a toast and refreshes the listed query keys.
 * Field-level errors stay available to the caller through `onError`.
 */
export function useAction<TVars, TResult = unknown>(
  fn: (vars: TVars) => Promise<TResult>,
  opts: {
    invalidate?: QueryKey[];
    success?: string;
    onSuccess?: (result: TResult) => void;
    onError?: (error: ApiError) => void;
  } = {},
) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: fn,
    onSuccess: async (result) => {
      await Promise.all(
        (opts.invalidate ?? []).map((k) => queryClient.invalidateQueries({ queryKey: k })),
      );
      if (opts.success) toast.success(opts.success);
      opts.onSuccess?.(result);
    },
    onError: (error) => {
      if (error instanceof ApiError) {
        if (opts.onError) opts.onError(error);
        if (error.status === 412)
          toast.error("Someone else changed this. The latest version was loaded.");
        else if (error.fields.length === 0 || !opts.onError) toast.error(error.message);
        if (error.status === 412) void queryClient.invalidateQueries();
      } else toast.error("Network error. Please try again.");
    },
  });
}
