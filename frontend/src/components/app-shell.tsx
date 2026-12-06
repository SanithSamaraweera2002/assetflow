import {
  Bell,
  Boxes,
  ChartColumn,
  ClipboardList,
  LayoutDashboard,
  LogOut,
  Menu,
  Moon,
  ScrollText,
  Settings2,
  Sun,
  Users,
  UsersRound,
} from "lucide-react";
import type { LucideIcon } from "lucide-react";
import { useState } from "react";
import { NavLink, Outlet, useLocation, useNavigate } from "react-router-dom";
import { useAuth } from "@/auth/auth";
import { Avatar, AvatarFallback } from "@/components/ui/avatar";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Dialog, DialogContent, DialogDescription, DialogTitle } from "@/components/ui/dialog";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuLabel,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
import { humanize, initials, timeAgo } from "@/lib/format";
import { useAction, useNotifications } from "@/lib/queries";
import { api } from "@/lib/api";
import { useTheme } from "@/lib/theme";
import type { Role } from "@/lib/schemas";
import { cn } from "@/lib/utils";

interface NavItem {
  to: string;
  label: string;
  icon: LucideIcon;
  roles?: Role[];
}

const NAV: { heading: string; items: NavItem[] }[] = [
  {
    heading: "Overview",
    items: [{ to: "/", label: "Dashboard", icon: LayoutDashboard }],
  },
  {
    heading: "Workspace",
    items: [
      { to: "/tickets", label: "Tickets", icon: ClipboardList },
      {
        to: "/assets",
        label: "Assets",
        icon: Boxes,
        roles: ["admin", "technician", "auditor", "requester"],
      },
      {
        to: "/reports",
        label: "Reports",
        icon: ChartColumn,
        roles: ["admin", "technician", "auditor"],
      },
    ],
  },
  {
    heading: "Administration",
    items: [
      { to: "/users", label: "Users", icon: Users, roles: ["admin", "technician", "auditor"] },
      { to: "/teams", label: "Teams", icon: UsersRound, roles: ["admin", "technician", "auditor"] },
      {
        to: "/sla",
        label: "SLA settings",
        icon: Settings2,
        roles: ["admin", "technician", "auditor"],
      },
      { to: "/audit", label: "Audit log", icon: ScrollText, roles: ["admin", "auditor"] },
    ],
  },
];

function Brand() {
  return (
    <div className="flex h-14 items-center gap-2.5 px-5">
      <div className="bg-primary text-primary-foreground flex size-7 items-center justify-center rounded-md text-sm font-bold">
        A
      </div>
      <span className="text-[15px] font-semibold tracking-tight">AssetFlow</span>
    </div>
  );
}

function Nav({ onNavigate }: { onNavigate?: () => void }) {
  const { user } = useAuth();
  return (
    <nav className="flex-1 space-y-6 overflow-y-auto px-3 py-4" aria-label="Main">
      {NAV.map((group) => {
        const items = group.items.filter((i) => !i.roles || (user && i.roles.includes(user.role)));
        if (items.length === 0) return null;
        return (
          <div key={group.heading} className="space-y-1">
            <p className="text-muted-foreground px-2 pb-1 text-xs font-medium">{group.heading}</p>
            {items.map((item) => (
              <NavLink
                key={item.to}
                to={item.to}
                end={item.to === "/"}
                onClick={onNavigate}
                className={({ isActive }) =>
                  cn(
                    "text-sidebar-foreground hover:bg-sidebar-accent flex items-center gap-2.5 rounded-md px-2.5 py-2 text-sm font-medium transition-colors",
                    isActive && "bg-sidebar-accent text-foreground",
                  )
                }
              >
                <item.icon className="size-4" />
                {item.label}
              </NavLink>
            ))}
          </div>
        );
      })}
    </nav>
  );
}

function NotificationsMenu() {
  const navigate = useNavigate();
  const list = useNotifications({ limit: 8 });
  const items = list.data?.items ?? [];
  const unread = items.filter((n) => !n.read_at).length;
  const markRead = useAction(
    (id: string) => api(`/me/notifications/${id}/read`, { method: "POST" }),
    {
      invalidate: [["notifications"]],
    },
  );
  return (
    <DropdownMenu>
      <DropdownMenuTrigger asChild>
        <Button
          variant="ghost"
          size="icon"
          aria-label={`Notifications${unread ? `, ${unread} unread` : ""}`}
          className="relative"
        >
          <Bell />
          {unread > 0 && (
            <span className="bg-primary text-primary-foreground absolute top-1 right-1 flex size-4 items-center justify-center rounded-full text-[10px] font-semibold">
              {unread}
            </span>
          )}
        </Button>
      </DropdownMenuTrigger>
      <DropdownMenuContent align="end" className="w-80">
        <DropdownMenuLabel>Notifications</DropdownMenuLabel>
        <DropdownMenuSeparator />
        {items.length === 0 && (
          <p className="text-muted-foreground px-2 py-6 text-center text-sm">
            You're all caught up.
          </p>
        )}
        {items.map((n) => (
          <DropdownMenuItem
            key={n.id}
            className="flex-col items-start gap-0.5"
            onSelect={() => {
              if (!n.read_at) markRead.mutate(n.id);
              if (n.ticket_id) navigate(`/tickets/${n.ticket_id}`);
            }}
          >
            <span className={cn("text-sm", !n.read_at && "font-medium")}>{n.message}</span>
            <span className="text-muted-foreground text-xs">{timeAgo(n.created_at)}</span>
          </DropdownMenuItem>
        ))}
        <DropdownMenuSeparator />
        <DropdownMenuItem onSelect={() => navigate("/notifications")} className="justify-center">
          View all
        </DropdownMenuItem>
      </DropdownMenuContent>
    </DropdownMenu>
  );
}

function UserMenu() {
  const { user, signOut } = useAuth();
  const navigate = useNavigate();
  if (!user) return null;
  return (
    <DropdownMenu>
      <DropdownMenuTrigger asChild>
        <Button variant="ghost" className="gap-2 px-2" aria-label="Account menu">
          <Avatar className="size-7">
            <AvatarFallback>{initials(user.display_name)}</AvatarFallback>
          </Avatar>
          <span className="hidden text-sm font-medium sm:inline">{user.display_name}</span>
        </Button>
      </DropdownMenuTrigger>
      <DropdownMenuContent align="end" className="w-56">
        <DropdownMenuLabel className="space-y-0.5">
          <div>{user.display_name}</div>
          <div className="text-muted-foreground text-xs font-normal">{user.email}</div>
          <Badge tone="primary" className="mt-1.5">
            {humanize(user.role)}
          </Badge>
        </DropdownMenuLabel>
        <DropdownMenuSeparator />
        <DropdownMenuItem
          onSelect={async () => {
            await signOut();
            navigate("/login");
          }}
        >
          <LogOut /> Sign out
        </DropdownMenuItem>
      </DropdownMenuContent>
    </DropdownMenu>
  );
}

function ThemeToggle() {
  const { theme, setTheme } = useTheme();
  const dark =
    theme === "dark" ||
    (theme === "system" && window.matchMedia("(prefers-color-scheme: dark)").matches);
  return (
    <Button
      variant="ghost"
      size="icon"
      aria-label="Toggle colour theme"
      onClick={() => setTheme(dark ? "light" : "dark")}
    >
      {dark ? <Sun /> : <Moon />}
    </Button>
  );
}

export function AppShell() {
  const [open, setOpen] = useState(false);
  const location = useLocation();
  return (
    <div className="min-h-screen">
      <aside className="bg-sidebar border-sidebar-border fixed inset-y-0 left-0 z-30 hidden w-60 flex-col border-r md:flex">
        <Brand />
        <Nav />
      </aside>
      <Dialog open={open} onOpenChange={setOpen}>
        <DialogContent className="top-0 left-0 h-full max-w-64 translate-x-0 translate-y-0 gap-0 rounded-none p-0 sm:max-w-64">
          <DialogTitle className="sr-only">Navigation</DialogTitle>
          <DialogDescription className="sr-only">Main navigation</DialogDescription>
          <Brand />
          <Nav onNavigate={() => setOpen(false)} />
        </DialogContent>
      </Dialog>
      <div className="md:pl-60">
        <header className="bg-background/85 border-border sticky top-0 z-20 flex h-14 items-center justify-between border-b px-4 backdrop-blur md:px-8">
          <Button
            variant="ghost"
            size="icon"
            className="md:hidden"
            aria-label="Open navigation"
            onClick={() => setOpen(true)}
          >
            <Menu />
          </Button>
          <div className="hidden md:block" />
          <div className="flex items-center gap-1">
            <ThemeToggle />
            <NotificationsMenu />
            <UserMenu />
          </div>
        </header>
        <main key={location.pathname.split("/")[1]} className="mx-auto max-w-7xl px-4 py-8 md:px-8">
          <Outlet />
        </main>
      </div>
    </div>
  );
}
