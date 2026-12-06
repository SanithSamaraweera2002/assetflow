import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { z } from "zod";
import { api, ApiError, setAccessToken, setSessionLostHandler } from "@/lib/api";

const json = (status: number, body: unknown, headers: Record<string, string> = {}) =>
  new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json", ...headers },
  });

describe("api client", () => {
  const fetchMock = vi.fn<typeof fetch>();
  beforeEach(() => {
    vi.stubGlobal("fetch", fetchMock);
    fetchMock.mockReset();
    setAccessToken("t1");
  });
  afterEach(() => vi.unstubAllGlobals());

  it("sends the bearer token, parses the response with the schema, and builds the query", async () => {
    fetchMock.mockResolvedValueOnce(json(200, { n: 3 }));
    const out = await api("/things", {
      schema: z.object({ n: z.number() }),
      query: { a: 1, b: "", c: undefined },
    });
    expect(out.n).toBe(3);
    const [url, init] = fetchMock.mock.calls[0]!;
    expect(url).toBe("/api/v1/things?a=1");
    expect((init!.headers as Record<string, string>).Authorization).toBe("Bearer t1");
  });

  it("rejects a response that breaks the contract", async () => {
    fetchMock.mockResolvedValueOnce(json(200, { n: "three" }));
    await expect(api("/things", { schema: z.object({ n: z.number() }) })).rejects.toThrow();
  });

  it("sends If-Match and an idempotency key on request", async () => {
    fetchMock.mockResolvedValueOnce(json(200, {}));
    await api("/x", {
      method: "POST",
      body: { a: 1 },
      version: 4,
      idempotent: true,
      schema: z.object({}),
    });
    const headers = fetchMock.mock.calls[0]![1]!.headers as Record<string, string>;
    expect(headers["If-Match"]).toBe('"v4"');
    expect(headers["Idempotency-Key"]).toMatch(/[0-9a-f-]{36}/);
  });

  it("turns problem documents into ApiError with field pointers", async () => {
    fetchMock.mockResolvedValueOnce(
      json(422, {
        title: "Request validation failed",
        code: "request.validation_failed",
        errors: [{ pointer: "/title", message: "too short" }],
      }),
    );
    const error = await api("/x", { method: "POST", body: {} }).catch((e: unknown) => e);
    expect(error).toBeInstanceOf(ApiError);
    expect((error as ApiError).fields).toEqual([{ pointer: "/title", message: "too short" }]);
  });

  it("refreshes once on 401 and retries with the new token", async () => {
    fetchMock
      .mockResolvedValueOnce(json(401, { title: "expired" }))
      .mockResolvedValueOnce(json(200, { access_token: "t2" }))
      .mockResolvedValueOnce(json(200, { ok: true }));
    const out = await api("/x", { schema: z.object({ ok: z.boolean() }) });
    expect(out.ok).toBe(true);
    const retry = fetchMock.mock.calls[2]![1]!.headers as Record<string, string>;
    expect(retry.Authorization).toBe("Bearer t2");
  });

  it("signals a lost session when refresh fails", async () => {
    const lost = vi.fn();
    setSessionLostHandler(lost);
    fetchMock
      .mockResolvedValueOnce(json(401, { title: "expired" }))
      .mockResolvedValueOnce(json(401, {}));
    await expect(api("/x", { schema: z.object({}) })).rejects.toBeInstanceOf(ApiError);
    expect(lost).toHaveBeenCalledOnce();
  });
});
