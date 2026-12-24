import * as React from "react";
import { NavLink, Outlet, useNavigate, Link } from "react-router-dom";
import { useTranslation } from "react-i18next";
import {
  ChevronLeft, Globe, LogOut, Moon, Sun, Bell, CalendarDays, Clock, CalendarRange,
  Users, Boxes, LayoutDashboard, BarChart3, Settings as SettingsIcon, ShieldCheck,
  Building2, Search, Menu, X, Sparkles, Bot, Vote, Puzzle, Code2, ClipboardList,
} from "lucide-react";

import { cn, initials } from "@/lib/utils";
import { useAuthStore } from "@/lib/auth";
import { useUiStore } from "@/stores/ui";
import { Avatar } from "@/components/ui/avatar";
import { Button } from "@/components/ui/button";
import { Toaster } from "@/components/ui/toast";
import { LOCALES, type Locale, setStoredLocale } from "@/lib/locales";
import { post } from "@/lib/api";
import { toast } from "@/components/ui/toast";

export interface NavItem {
  to: string;
  labelKey: string;
  icon: React.ComponentType<{ className?: string }>;
  end?: boolean;
}

export interface NavSection {
  titleKey?: string;
  items: NavItem[];
}

function NavSections({ sections, collapsed, onNavigate }: {
  sections: NavSection[]; collapsed: boolean; onNavigate?: () => void;
}) {
  const { t } = useTranslation();
  return (
    <nav className="flex-1 space-y-4 overflow-y-auto px-2 py-3 scrollbar-thin">
      {sections.map((section, si) => (
        <div key={si}>
          {section.titleKey && !collapsed && (
            <div className="px-2 pb-1 text-2xs font-semibold uppercase tracking-wider text-muted-foreground/70">
              {t(section.titleKey)}
            </div>
          )}
          <div className="space-y-0.5">
            {section.items.map((item) => (
              <NavLink
                key={item.to}
                to={item.to}
                end={item.end}
                onClick={onNavigate}
                title={collapsed ? t(item.labelKey) : undefined}
                className={({ isActive }) =>
                  cn(
                    "flex items-center gap-2.5 rounded-md px-2.5 py-2 text-sm font-medium transition-colors",
                    isActive
                      ? "bg-primary/10 text-primary"
                      : "text-muted-foreground hover:bg-accent hover:text-foreground",
                    collapsed && "justify-center px-0",
                  )
                }
              >
                <item.icon className="h-4 w-4 shrink-0" />
                {!collapsed && <span className="truncate">{t(item.labelKey)}</span>}
              </NavLink>
            ))}
          </div>
        </div>
      ))}
    </nav>
  );
}

function LocaleSwitcher() {
  const { i18n } = useTranslation();
  const [open, setOpen] = React.useState(false);
  const current = (i18n.language || "en") as Locale;
  return (
    <div className="relative">
      <Button variant="ghost" size="icon" aria-label="language" onClick={() => setOpen((v) => !v)}>
        <Globe className="h-4 w-4" />
      </Button>
      {open && (
        <div className="absolute right-0 z-50 mt-1 min-w-[9rem] rounded-md border bg-card p-1 shadow-lg">
          {LOCALES.map((l) => (
            <button
              key={l.code}
              className={cn(
                "flex w-full items-center rounded-sm px-2 py-1.5 text-left text-sm hover:bg-accent",
                current === l.code && "text-primary",
              )}
              onClick={() => {
                i18n.changeLanguage(l.code);
                setStoredLocale(l.code, true);
                setOpen(false);
              }}
            >
              {l.label}
            </button>
          ))}
        </div>
      )}
    </div>
  );
}

function ThemeToggle() {
  const { theme, setTheme } = useUiStore();
  return (
    <Button
      variant="ghost"
      size="icon"
      aria-label="theme"
      onClick={() => setTheme(theme === "dark" ? "light" : "dark")}
    >
      {theme === "dark" ? <Sun className="h-4 w-4" /> : <Moon className="h-4 w-4" />}
    </Button>
  );
}

function NotificationsBell() {
  return (
    <Link to="/dashboard/notifications" aria-label="notifications" className="inline-flex h-9 w-9 items-center justify-center rounded-md text-muted-foreground hover:bg-accent hover:text-foreground">
      <Bell className="h-4 w-4" />
    </Link>
  );
}

function UserMenu() {
  const { t } = useTranslation();
  const { user, logout } = useAuthStore();
  const navigate = useNavigate();
  if (!user) return null;
  const logoutAll = async () => {
    try {
      await post("/auth/logout");
    } catch { /* best-effort */ }
    logout();
    navigate("/login");
    toast.success(t("nav.logout"));
  };
  return (
    <div className="flex items-center gap-2">
      <LocaleSwitcher />
      <ThemeToggle />
      <div className="flex items-center gap-2 rounded-md border px-2 py-1">
        <Avatar name={user.display_name || user.full_name || user.email} size={24} />
        {!useUiStore.getState().sidebarCollapsed && (
          <span className="hidden max-w-[10rem] truncate text-sm md:inline">
            {user.display_name || user.full_name || user.email}
          </span>
        )}
        <button onClick={logoutAll} title={t("nav.logout")} className="text-muted-foreground hover:text-destructive">
          <LogOut className="h-4 w-4" />
        </button>
      </div>
    </div>
  );
}

export function AppShell({
  sections, children, banner,
}: {
  sections: NavSection[];
  children?: React.ReactNode;
  banner?: React.ReactNode;
}) {
  const { t } = useTranslation();
  const { sidebarCollapsed, toggleSidebar } = useUiStore();
  const [mobileOpen, setMobileOpen] = React.useState(false);

  const sidebar = (
    <div className="flex h-full flex-col border-r bg-card">
      <Link to="/dashboard" className="flex h-14 items-center gap-2 border-b px-3">
        {sidebarCollapsed ? (
          <img src="/favicon-64.png" alt="AetherSchedule" className="h-7 w-7" />
        ) : (
          <>
            <img src="/logo-light.png" alt="AetherSchedule" className="h-5 max-w-[150px] object-contain object-left dark:hidden" />
            <img src="/logo-dark.png" alt="AetherSchedule" className="hidden h-6 max-w-[150px] object-contain object-left dark:block" />
          </>
        )}
      </Link>
      <NavSections sections={sections} collapsed={sidebarCollapsed} onNavigate={() => setMobileOpen(false)} />
      <div className="border-t p-2">
        <button
          onClick={toggleSidebar}
          className="hidden w-full items-center justify-center rounded-md px-2 py-1.5 text-muted-foreground hover:bg-accent md:flex"
        >
          <ChevronLeft className={cn("h-4 w-4 transition-transform", sidebarCollapsed && "rotate-180")} />
        </button>
      </div>
    </div>
  );

  return (
    <div className="flex h-screen overflow-hidden">
      {/* desktop sidebar */}
      <aside
        className={cn(
          "hidden shrink-0 md:block transition-all duration-200",
          sidebarCollapsed ? "w-14" : "w-56",
        )}
      >
        {sidebar}
      </aside>

      {/* mobile drawer */}
      {mobileOpen && (
        <div className="fixed inset-0 z-50 md:hidden">
          <div className="absolute inset-0 bg-black/50" onClick={() => setMobileOpen(false)} />
          <div className="absolute left-0 top-0 h-full w-64">{sidebar}</div>
        </div>
      )}

      <div className="flex min-w-0 flex-1 flex-col">
        <header className="flex h-14 items-center justify-between gap-3 border-b bg-card px-4">
          <div className="flex items-center gap-2">
            <Button variant="ghost" size="icon" className="md:hidden" onClick={() => setMobileOpen(true)}>
              <Menu className="h-4 w-4" />
            </Button>
            <Search className="hidden h-4 w-4 text-muted-foreground md:block" />
            <input
              placeholder={`${t("common.search")}…`}
              className="hidden h-8 w-56 rounded-md border border-input bg-transparent px-2 text-sm md:block"
              onKeyDown={(e) => {
                if (e.key === "Enter") {
                  const q = (e.target as HTMLInputElement).value;
                  if (q) window.location.href = `/dashboard/bookings?q=${encodeURIComponent(q)}`;
                }
              }}
            />
          </div>
          <UserMenu />
        </header>
        {banner}
        <main className="flex-1 overflow-y-auto bg-background/50">
          <div className="mx-auto max-w-7xl p-4 md:p-6">{children ?? <Outlet />}</div>
        </main>
      </div>
      <Toaster />
    </div>
  );
}

/** Shared icon set so agents build consistent navs. */
export const NAV_ICONS = {
  overview: LayoutDashboard,
  calendar: CalendarDays,
  bookings: Clock,
  eventTypes: CalendarRange,
  availability: Clock,
  customers: Users,
  teams: Users,
  resources: Boxes,
  analytics: BarChart3,
  settings: SettingsIcon,
  security: ShieldCheck,
  notifications: Bell,
  organization: Building2,
  admin: ShieldCheck,
  aetherX: Sparkles,
  aetherXAutonomous: Bot,
  polls: Vote,
  integrations: Puzzle,
  developers: Code2,
  staff: ClipboardList,
};

export { ThemeToggle, LocaleSwitcher };
