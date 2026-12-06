import { z } from "zod";

/** Problem document (RFC 9457) returned by the API for every error. */
export class ApiError extends Error {
  readonly status: number;
  readonly code: string;
  readonly title: string;
  readonly fields: { pointer: string; message: string }[];
  readonly extra: Record<string, unknown>;

  constructor(status: number, body: Record<string, unknown>) {
    const title = typeof body.title === "string" ? body.title : "Request failed";
    const detail = typeof body.detail === "string" ? body.detail : undefined;
    super(detail ?? title);
    this.status = status;
    this.code = typeof body.code === "string" ? body.code : "unknown";
    this.title = title;
    this.fields = Array.isArray(body.errors)
      ? (body.errors as { pointer?: string; message?: string }[]).map((e) => ({
          pointer: e.pointer ?? "",
          message: e.message ?? "",
        }))
      : [];
    this.extra = body;
  }
}

let accessToken: string | null = null;
let onSessionLost: () => void = () => {};

export function setAccessToken(token: string | null) {
  accessToken = token;
}
export function setSessionLostHandler(fn: () => void) {
  onSessionLost = fn;
}

const CSRF = { "X-AF-CSRF": "1" };

async function parseError(res: Response): Promise<ApiError> {
  let body: Record<string, unknown> = {};
  try {
    body = (await res.json()) as Record<string, unknown>;
  } catch {
    /* non-JSON error body */
  }
  return new ApiError(res.status, body);
}

let refreshing: Promise<string | null> | null = null;

/** Exchange the HttpOnly refresh cookie for a new access token (single flight). */
export function refreshSession(): Promise<string | null> {
  refreshing ??= (async () => {
    try {
      const res = await fetch("/api/v1/auth/refresh", {
        method: "POST",
        headers: CSRF,
        credentials: "same-origin",
      });
      if (!res.ok) return null;
      const body = (await res.json()) as { access_token: string };
      accessToken = body.access_token;
      return body.access_token;
    } catch {
      return null;
    } finally {
      refreshing = null;
    }
  })();
  return refreshing;
}

export interface RequestOptions<S extends z.ZodType> {
  method?: "GET" | "POST" | "PATCH" | "PUT" | "DELETE";
  body?: unknown;
  query?: Record<string, string | number | boolean | undefined | null>;
  schema?: S;
  /** Entity version for `If-Match` (optimistic concurrency). */
  version?: number;
  /** Send an `Idempotency-Key` so a retried create cannot duplicate. */
  idempotent?: boolean;
  signal?: AbortSignal;
}

function url(path: string, query?: RequestOptions<z.ZodType>["query"]) {
  const params = new URLSearchParams();
  for (const [k, v] of Object.entries(query ?? {})) {
    if (v !== undefined && v !== null && v !== "") params.set(k, String(v));
  }
  const qs = params.toString();
  return `/api/v1${path}${qs ? `?${qs}` : ""}`;
}

export async function api<S extends z.ZodType>(
  path: string,
  opts: RequestOptions<S> & { schema: S },
): Promise<z.infer<S>>;
export async function api(path: string, opts?: RequestOptions<z.ZodType>): Promise<void>;
export async function api(path: string, opts: RequestOptions<z.ZodType> = {}): Promise<unknown> {
  const send = () => {
    const headers: Record<string, string> = {};
    if (accessToken) headers.Authorization = `Bearer ${accessToken}`;
    if (opts.body !== undefined) headers["Content-Type"] = "application/json";
    if (opts.version !== undefined) headers["If-Match"] = `"v${opts.version}"`;
    if (opts.idempotent) headers["Idempotency-Key"] = crypto.randomUUID();
    return fetch(url(path, opts.query), {
      method: opts.method ?? "GET",
      headers,
      body: opts.body === undefined ? undefined : JSON.stringify(opts.body),
      credentials: "same-origin",
      signal: opts.signal,
    });
  };

  let res = await send();
  if (res.status === 401 && accessToken) {
    const fresh = await refreshSession();
    if (fresh) res = await send();
    else {
      accessToken = null;
      onSessionLost();
    }
  }
  if (!res.ok) throw await parseError(res);
  if (res.status === 204 || !opts.schema) return undefined;
  return opts.schema.parse(await res.json());
}

export async function login(tenant: string, email: string, password: string) {
  const res = await fetch("/api/v1/auth/login", {
    method: "POST",
    headers: { "Content-Type": "application/json", ...CSRF },
    body: JSON.stringify({ tenant, email, password }),
    credentials: "same-origin",
  });
  if (!res.ok) throw await parseError(res);
  return (await res.json()) as unknown;
}

export async function logout() {
  try {
    await fetch("/api/v1/auth/logout", {
      method: "POST",
      headers: CSRF,
      credentials: "same-origin",
    });
  } finally {
    accessToken = null;
  }
}

/** Conditional GET for report endpoints is handled by the browser cache; this is a plain read. */
export const pageOf = <T extends z.ZodType>(item: T) =>
  z.object({ items: z.array(item), next_cursor: z.string().nullable() });
