import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { AuthProvider } from "@/auth/auth";
import { LoginPage } from "@/pages/login";

const profile = {
  id: "u1",
  email: "a@x.test",
  display_name: "Ada Admin",
  role: "admin",
  is_active: true,
  version: 1,
  created_at: "2026-01-01T00:00:00Z",
  updated_at: "2026-01-01T00:00:00Z",
};
const reply = (status: number, body: unknown) =>
  new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });

function mount() {
  render(
    <QueryClientProvider client={new QueryClient()}>
      <AuthProvider>
        <MemoryRouter>
          <LoginPage />
        </MemoryRouter>
      </AuthProvider>
    </QueryClientProvider>,
  );
}

describe("LoginPage", () => {
  const fetchMock = vi.fn<typeof fetch>();
  beforeEach(() => {
    vi.stubGlobal("fetch", fetchMock);
    fetchMock.mockReset();
    // the silent refresh on boot finds no session
    fetchMock.mockResolvedValueOnce(reply(401, {}));
  });
  afterEach(() => vi.unstubAllGlobals());

  it("validates before calling the API", async () => {
    mount();
    await userEvent.click(await screen.findByRole("button", { name: "Sign in" }));
    expect(await screen.findByText("Enter your organisation")).toBeInTheDocument();
    expect(screen.getByText("Enter a valid email address")).toBeInTheDocument();
    expect(fetchMock).toHaveBeenCalledTimes(1);
  });

  it("explains a rejected sign-in without revealing which part was wrong", async () => {
    fetchMock.mockResolvedValueOnce(
      reply(401, { title: "Invalid credentials", code: "auth.invalid_credentials" }),
    );
    mount();
    await userEvent.type(await screen.findByLabelText("Organisation"), "acme");
    await userEvent.type(screen.getByLabelText("Email"), profile.email);
    await userEvent.type(screen.getByLabelText("Password"), "wrong-password");
    await userEvent.click(screen.getByRole("button", { name: "Sign in" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("don't match an active account");
  });

  it("signs in with the entered details", async () => {
    fetchMock.mockResolvedValueOnce(
      reply(200, { access_token: "tok", expires_in: 900, user: profile }),
    );
    mount();
    await userEvent.type(await screen.findByLabelText("Organisation"), "acme");
    await userEvent.type(screen.getByLabelText("Email"), profile.email);
    await userEvent.type(screen.getByLabelText("Password"), "correct horse battery");
    await userEvent.click(screen.getByRole("button", { name: "Sign in" }));
    await waitFor(() => expect(fetchMock).toHaveBeenCalledTimes(2));
    const [url, init] = fetchMock.mock.calls[1]!;
    expect(url).toBe("/api/v1/auth/login");
    expect(JSON.parse(init!.body as string)).toEqual({
      tenant: "acme",
      email: profile.email,
      password: "correct horse battery",
    });
  });
});
