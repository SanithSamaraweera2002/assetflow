import { createContext, useCallback, useContext, useEffect, useMemo, useState } from "react";
import type { ReactNode } from "react";
import { useQueryClient } from "@tanstack/react-query";
import * as client from "@/lib/api";
import { tokenResponse, type Role, type User } from "@/lib/schemas";

interface AuthState {
  user: User | null;
  /** True until the first silent refresh attempt finished. */
  booting: boolean;
  signIn: (tenant: string, email: string, password: string) => Promise<void>;
  signOut: () => Promise<void>;
  can: (...roles: Role[]) => boolean;
}

const AuthContext = createContext<AuthState | null>(null);

export function AuthProvider({ children }: { children: ReactNode }) {
  const [user, setUser] = useState<User | null>(null);
  const [booting, setBooting] = useState(true);
  const queryClient = useQueryClient();

  useEffect(() => {
    client.setSessionLostHandler(() => {
      setUser(null);
      queryClient.clear();
    });
    let cancelled = false;
    (async () => {
      const token = await client.refreshSession();
      if (token && !cancelled) {
        try {
          setUser(await client.api("/me", { schema: tokenResponse.shape.user }));
        } catch {
          /* fall through to the login screen */
        }
      }
      if (!cancelled) setBooting(false);
    })();
    return () => {
      cancelled = true;
    };
  }, [queryClient]);

  const signIn = useCallback(async (tenant: string, email: string, password: string) => {
    const parsed = tokenResponse.parse(await client.login(tenant, email, password));
    client.setAccessToken(parsed.access_token);
    setUser(parsed.user);
  }, []);

  const signOut = useCallback(async () => {
    await client.logout();
    setUser(null);
    queryClient.clear();
  }, [queryClient]);

  const value = useMemo<AuthState>(
    () => ({
      user,
      booting,
      signIn,
      signOut,
      can: (...roles) => (user ? roles.includes(user.role) : false),
    }),
    [user, booting, signIn, signOut],
  );
  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>;
}

export function useAuth(): AuthState {
  const ctx = useContext(AuthContext);
  if (!ctx) throw new Error("useAuth outside AuthProvider");
  return ctx;
}
