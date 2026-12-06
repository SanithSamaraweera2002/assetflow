import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { BrowserRouter, Navigate, Route, Routes } from "react-router-dom";
import { lazy, Suspense } from "react";
import type { ReactNode } from "react";
import { AuthProvider, useAuth } from "@/auth/auth";
import { AppShell } from "@/components/app-shell";
import { Toaster } from "@/components/ui/sonner";
import { TooltipProvider } from "@/components/ui/tooltip";
import { ApiError } from "@/lib/api";
import type { Role } from "@/lib/schemas";
import { ThemeProvider } from "@/lib/theme";
import { Skeleton } from "@/components/ui/skeleton";

const AssetDetailPage = lazy(() =>
  import("@/pages/asset-detail").then((m) => ({ default: m.AssetDetailPage })),
);
const AssetsPage = lazy(() => import("@/pages/assets").then((m) => ({ default: m.AssetsPage })));
const AuditPage = lazy(() => import("@/pages/audit").then((m) => ({ default: m.AuditPage })));
const DashboardPage = lazy(() =>
  import("@/pages/dashboard").then((m) => ({ default: m.DashboardPage })),
);
const LoginPage = lazy(() => import("@/pages/login").then((m) => ({ default: m.LoginPage })));
const NotificationsPage = lazy(() =>
  import("@/pages/notifications").then((m) => ({ default: m.NotificationsPage })),
);
const ReportsPage = lazy(() => import("@/pages/reports").then((m) => ({ default: m.ReportsPage })));
const SlaPage = lazy(() => import("@/pages/sla").then((m) => ({ default: m.SlaPage })));
const TeamsPage = lazy(() => import("@/pages/teams").then((m) => ({ default: m.TeamsPage })));
const TicketDetailPage = lazy(() =>
  import("@/pages/ticket-detail").then((m) => ({ default: m.TicketDetailPage })),
);
const TicketsPage = lazy(() => import("@/pages/tickets").then((m) => ({ default: m.TicketsPage })));
const UsersPage = lazy(() => import("@/pages/users").then((m) => ({ default: m.UsersPage })));

const queryClient = new QueryClient({
  defaultOptions: {
    queries: {
      staleTime: 15_000,
      refetchOnWindowFocus: true,
      retry: (count, error) => !(error instanceof ApiError && error.status < 500) && count < 2,
    },
  },
});

function Protected() {
  const { user, booting } = useAuth();
  if (booting) {
    return (
      <div className="p-10">
        <Skeleton className="h-8 w-48" />
      </div>
    );
  }
  return user ? <AppShell /> : <Navigate to="/login" replace />;
}

function Only({ roles, children }: { roles: Role[]; children: ReactNode }) {
  const { user } = useAuth();
  return user && roles.includes(user.role) ? <>{children}</> : <Navigate to="/" replace />;
}

export function App() {
  return (
    <QueryClientProvider client={queryClient}>
      <ThemeProvider>
        <TooltipProvider>
          <AuthProvider>
            <BrowserRouter>
              <Suspense
                fallback={
                  <div className="p-10">
                    <Skeleton className="h-8 w-48" />
                  </div>
                }
              >
                <Routes>
                  <Route path="/login" element={<LoginPage />} />
                  <Route element={<Protected />}>
                    <Route index element={<DashboardPage />} />
                    <Route path="tickets" element={<TicketsPage />} />
                    <Route path="tickets/:id" element={<TicketDetailPage />} />
                    <Route path="assets" element={<AssetsPage />} />
                    <Route path="assets/:id" element={<AssetDetailPage />} />
                    <Route path="notifications" element={<NotificationsPage />} />
                    <Route
                      path="reports"
                      element={
                        <Only roles={["admin", "technician", "auditor"]}>
                          <ReportsPage />
                        </Only>
                      }
                    />
                    <Route
                      path="users"
                      element={
                        <Only roles={["admin", "technician", "auditor"]}>
                          <UsersPage />
                        </Only>
                      }
                    />
                    <Route
                      path="teams"
                      element={
                        <Only roles={["admin", "technician", "auditor"]}>
                          <TeamsPage />
                        </Only>
                      }
                    />
                    <Route
                      path="sla"
                      element={
                        <Only roles={["admin", "technician", "auditor"]}>
                          <SlaPage />
                        </Only>
                      }
                    />
                    <Route
                      path="audit"
                      element={
                        <Only roles={["admin", "auditor"]}>
                          <AuditPage />
                        </Only>
                      }
                    />
                    <Route path="*" element={<Navigate to="/" replace />} />
                  </Route>
                </Routes>
              </Suspense>
            </BrowserRouter>
            <Toaster position="bottom-right" richColors closeButton />
          </AuthProvider>
        </TooltipProvider>
      </ThemeProvider>
    </QueryClientProvider>
  );
}
