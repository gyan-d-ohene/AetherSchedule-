import * as React from "react";
import { Link, Navigate, Outlet, useNavigate, useParams, useSearchParams } from "react-router-dom";
import { useTranslation } from "react-i18next";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  ArrowDown, ArrowUp, Archive, ArchiveRestore, Bell, Building2, CalendarDays, Car, CheckCircle2,
  ChevronLeft, ChevronRight, Circle, Clock, Copy, Download, ExternalLink, FileJson, KeyRound,
  MapPin, Monitor, MoreHorizontal, Pencil, Phone, Plus, RefreshCw, Send, Smartphone, Trash2, Upload,
  Users, Video, Wrench, X, Box,
} from "lucide-react";
import { addDays, addMonths, isSameDay, startOfWeek } from "date-fns";
import {
  ResponsiveContainer, AreaChart, Area, Bar, BarChart, CartesianGrid, Tooltip, XAxis, YAxis,
} from "recharts";

import { ApiError, del, get, patch, post, type Page } from "@/lib/api";
import { useAuthStore } from "@/lib/auth";
import { BOOKING_STATUS_COLORS, cn, downloadFile, formatDateTime, formatTime } from "@/lib/utils";
import { AppShell, NAV_ICONS, type NavSection } from "@/components/layout/AppShell";
import { CalendarGrid, type CalBlockedRange, type CalBooking } from "@/components/layout/CalendarGrid";
import { MoveBookingDialog, movedStartsAt, type MoveTarget } from "@/components/layout/MoveBookingDialog";
import { Avatar } from "@/components/ui/avatar";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Checkbox, Field, Input, Label, Select, Switch, Textarea } from "@/components/ui/input";
import { ConfirmDialog, Dialog, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { Dropdown, DropdownItem, DropdownSeparator, DropdownTriggerChevron } from "@/components/ui/dropdown";
import { EmptyState } from "@/components/ui/empty";
import { KpiCard } from "@/components/ui/kpi";
import { Skeleton, Spinner } from "@/components/ui/skeleton";
import { DataTable, Table, TBody, TD, TH, THead, TR } from "@/components/ui/table";
import { toast } from "@/components/ui/toast";

/* ===================== shared helpers ===================== */

function errMessage(err: unknown, fallback: string): string {
  return err instanceof Error && err.message ? err.message : fallback;
}

/** Normalizes array-vs-paginated list responses. */
function listOf<T>(data: T[] | { items?: T[] } | null | undefined): T[] {
  if (Array.isArray(data)) return data;
  if (data && typeof data === "object" && Array.isArray((data as { items?: T[] }).items)) {
    return (data as { items: T[] }).items;
  }
  return [];
}

function monthParam(d: Date): string {
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}`;
}

function isoDate(d: Date): string {
  return monthParam(d) + "-" + String(d.getDate()).padStart(2, "0");
}

function slugify(input: string): string {
  return input
    .toLowerCase()
    .trim()
    .replace(/[^a-z0-9]+/g, "-")
    .replace(/^-+|-+$/g, "") || "event";
}

/** IANA timezone list without depending on newer lib typings. */
function timezoneList(): string[] {
  const supported = (Intl as unknown as { supportedValuesOf?: (key: string) => string[] }).supportedValuesOf;
  if (typeof supported === "function") {
    try {
      return supported("timeZone");
    } catch { /* fall through */ }
  }
  return [
    "UTC", "America/New_York", "America/Chicago", "America/Denver", "America/Los_Angeles",
    "America/Sao_Paulo", "Europe/London", "Europe/Paris", "Europe/Berlin", "Europe/Madrid",
    "Africa/Lagos", "Asia/Dubai", "Asia/Kolkata", "Asia/Shanghai", "Asia/Tokyo", "Australia/Sydney",
  ];
}

function uid(): string {
  const c = globalThis.crypto as Crypto | undefined;
  if (c && typeof c.randomUUID === "function") return c.randomUUID();
  return `id-${Date.now().toString(36)}-${Math.random().toString(36).slice(2)}`;
}

/** Any 401 clears the session and bounces to /login. Use with query errors. */
function useUnauthorizedGuard(err: unknown) {
  const navigate = useNavigate();
  const logout = useAuthStore((s) => s.logout);
  React.useEffect(() => {
    if (err instanceof ApiError && err.status === 401) {
      logout();
      navigate("/login", { replace: true });
    }
  }, [err, navigate, logout]);
}

/** Mutation error handler: redirect on 401, toast otherwise. */
function useApiToast() {
  const navigate = useNavigate();
  const logout = useAuthStore((s) => s.logout);
  const { t } = useTranslation();
  return React.useCallback(
    (err: unknown, fallback?: string) => {
      if (err instanceof ApiError && err.status === 401) {
        logout();
        navigate("/login", { replace: true });
        return;
      }
      toast.error(errMessage(err, fallback ?? t("common.error")));
    },
    [navigate, logout, t],
  );
}

/** Raw fetch (JSON-only api client cannot serve CSV) → downloadFile. */
async function downloadRaw(
  path: string,
  params: Record<string, string | number | undefined | null>,
  filename: string,
): Promise<void> {
  const qs = new URLSearchParams();
  for (const [k, v] of Object.entries(params)) {
    if (v !== undefined && v !== null && v !== "") qs.set(k, String(v));
  }
  const token = useAuthStore.getState().accessToken;
  const headers: Record<string, string> = {};
  if (token) headers["Authorization"] = `Bearer ${token}`;
  const apiKey = localStorage.getItem("aether.api_key");
  if (apiKey) headers["X-API-Key"] = apiKey;
  const q = qs.toString();
  const resp = await fetch(`/api/v1${path}${q ? `?${q}` : ""}`, { headers });
  if (!resp.ok) throw new Error(`Export failed (${resp.status})`);
  const text = await resp.text();
  downloadFile(filename, text, "text/csv");
}

function PageHeader({ title, description, actions }: {
  title: React.ReactNode; description?: React.ReactNode; actions?: React.ReactNode;
}) {
  return (
    <div className="mb-5 flex flex-wrap items-start justify-between gap-3">
      <div>
        <h1 className="text-xl font-semibold tracking-tight">{title}</h1>
        {description && <p className="mt-1 text-sm text-muted-foreground">{description}</p>}
      </div>
      {actions && <div className="flex flex-wrap items-center gap-2">{actions}</div>}
    </div>
  );
}

function SidePanel({ open, onClose, title, children }: {
  open: boolean; onClose: () => void; title: React.ReactNode; children: React.ReactNode;
}) {
  if (!open) return null;
  return (
    <div className="fixed inset-0 z-40">
      <div className="absolute inset-0 bg-black/40" onClick={onClose} />
      <div className="absolute inset-y-0 right-0 flex w-full max-w-md flex-col border-l bg-card shadow-xl">
        <div className="flex h-12 shrink-0 items-center justify-between border-b px-4">
          <div className="truncate text-sm font-semibold">{title}</div>
          <button onClick={onClose} aria-label="close" className="rounded-md p-1 text-muted-foreground hover:bg-accent">
            <X className="h-4 w-4" />
          </button>
        </div>
        <div className="flex-1 overflow-y-auto p-4">{children}</div>
      </div>
    </div>
  );
}

function statusLabel(status: string | null | undefined, t: (k: string) => string): string {
  switch (status) {
    case "confirmed": return t("dashboard.statusConfirmed");
    case "pending_approval": return t("dashboard.statusPendingApproval");
    case "hold": return t("dashboard.statusHold");
    case "completed": return t("dashboard.statusCompleted");
    case "cancelled": return t("dashboard.statusCancelled");
    case "no_show": return t("dashboard.statusNoShow");
    default: return status || "—";
  }
}

function StatusBadge({ status }: { status: string | null | undefined }) {
  const { t } = useTranslation();
  return (
    <Badge className={cn("border-transparent", BOOKING_STATUS_COLORS[status ?? ""])}>
      {statusLabel(status, t)}
    </Badge>
  );
}

/* ===================== types ===================== */

export interface EventTypeRecord {
  org_id?: string;
  id: string;
  name: string;
  slug?: string | null;
  description?: string | null;
  duration_minutes?: number | null;
  duration_options?: number[] | null;
  color?: string | null;
  location_type?: string | null;
  location_value?: string | null;
  visibility?: string | null;
  is_active?: boolean | null;
  requires_approval?: boolean | null;
  capacity?: number | null;
  buffer_before?: number | null;
  buffer_after?: number | null;
  minimum_notice?: number | null;
  horizon_days?: number | null;
  questions?: EventTypeQuestion[] | null;
}

export interface EventTypeQuestion {
  id?: string;
  label: string;
  type: string;
  required?: boolean;
  options?: string[] | null;
  conditional_on?: string | null;
  conditional_values?: string[] | string | null;
}

export interface BookingRow {
  id: string;
  starts_at: string;
  ends_at?: string | null;
  status?: string | null;
  event_type_name?: string | null;
  event_type_id?: string | null;
  attendee_name?: string | null;
  attendee_email?: string | null;
  host_name?: string | null;
  org_slug?: string | null;
  is_group?: boolean | null;
}

export interface BookingDetail extends BookingRow {
  notes?: string | null;
  answers?: Record<string, unknown> | null;
  location_value?: string | null;
  attendees?: { email: string; name?: string | null; status?: string | null }[] | null;
  events?: { id: string; kind?: string | null; message?: string | null; created_at: string }[] | null;
}

interface OrgMemberLite {
  id?: string;
  user_id?: string;
  email: string;
  full_name?: string | null;
  role?: string;
}

export interface CalendarResponse {
  bookings?: CalBooking[] | null;
  blocked_dates?: CalBlockedRange[] | null;
}

interface OverviewData {
  today_count?: number;
  upcoming_count?: number;
  pending_approvals?: number;
  unread_notifications?: number;
  today_bookings?: {
    id: string; title?: string | null; event_type_name?: string | null; attendee_name?: string | null;
    attendee_email?: string | null; starts_at: string; status?: string | null;
  }[] | null;
  checklist?: {
    org_exists?: boolean;
    event_type_created?: boolean;
    availability_set?: boolean;
    booking_link_shared?: boolean;
    first_booking?: boolean;
  } | null;
}

interface Customer {
  email: string;
  name?: string | null;
  bookings_count?: number | null;
  no_shows?: number | null;
  last_booking_at?: string | null;
}

interface CustomerBooking {
  id: string;
  event_type_name?: string | null;
  starts_at: string;
  status?: string | null;
}

interface OrgSummary {
  id: string;
  name: string;
  slug: string;
  role?: string | null;
}

interface TeamMember {
  user_id: string;
  full_name?: string | null;
  email?: string | null;
  weight?: number | null;
}

interface TeamRecord {
  id: string;
  name: string;
  description?: string | null;
  color?: string | null;
  member_count?: number | null;
  manager_name?: string | null;
  members?: TeamMember[] | null;
}

interface OrgTeamAnalytics {
  team_performance?: { team_id: string; team_name?: string; bookings?: number }[] | null;
}

interface Interval {
  start: string;
  end: string;
}

interface DayRule {
  day: number;
  enabled: boolean;
  intervals: Interval[];
}

interface DateOverride {
  date: string;
  start: string;
  end: string;
}

interface BlockedRange {
  id?: string;
  start_date: string;
  end_date: string;
  reason?: string | null;
}

interface Schedule {
  id: string;
  name: string;
  timezone: string;
  is_default?: boolean | null;
  rules?: DayRule[] | null;
  overrides?: DateOverride[] | null;
  blocked_ranges?: BlockedRange[] | null;
}

interface ResourceRecord {
  id: string;
  name: string;
  type: string;
  capacity?: number | null;
  timezone?: string | null;
  is_active?: boolean | null;
  rules?: DayRule[] | null;
}

interface ResourceReservation {
  id: string;
  starts_at: string;
  ends_at?: string | null;
  title?: string | null;
  booked_by?: string | null;
}

interface UserAnalytics {
  kpis?: {
    total?: number; total_bookings?: number;
    completed?: number; completed_bookings?: number;
    cancelled?: number; cancelled_bookings?: number;
    no_show_rate?: number;
    upcoming?: number; upcoming_bookings?: number;
  } | null;
  trends?: { date: string; count: number }[] | null;
  heatmap?: number[][] | null;
  event_type_distribution?: { name: string; count: number }[] | null;
  retention?: { cohort: string; retained_pct: number }[] | null;
}

/* The backend analytics endpoint emits its own key names (total_bookings,
   bucket/bookings trends, dow/hour heatmap cells, cohorts). Normalize it
   into the chart-friendly shape the page renders. */
function normalizeUserAnalytics(raw: unknown): UserAnalytics {
  const r = (raw ?? {}) as Record<string, unknown>;
  const k = (r.kpis ?? {}) as Record<string, unknown>;
  const num = (v: unknown) => (typeof v === "number" ? v : 0);
  const kpis = {
    total: num(k.total ?? k.total_bookings),
    completed: num(k.completed ?? k.completed_bookings),
    cancelled: num(k.cancelled ?? k.cancelled_bookings),
    no_show_rate: num(k.no_show_rate),
  };
  const trends = ((r.trends ?? []) as Record<string, unknown>[]).map((row) => ({
    date: String(row.date ?? row.bucket ?? ""),
    count: num(row.count ?? row.bookings),
  }));
  const rawHeat = (r.heatmap ?? []) as unknown;
  let heatmap: number[][] = [];
  if (Array.isArray(rawHeat) && rawHeat.length > 0) {
    if (Array.isArray(rawHeat[0])) {
      heatmap = rawHeat as number[][]; // already a 7x24 matrix
    } else {
      // sparse cells [{dow, hour, bookings}] -> dense matrix
      const matrix: number[][] = Array.from({ length: 7 }, () => Array.from({ length: 24 }, () => 0));
      for (const cell of rawHeat as { dow?: number; hour?: number; bookings?: number; count?: number }[]) {
        const dow = Math.min(6, Math.max(0, Number(cell.dow ?? 0)));
        const hour = Math.min(23, Math.max(0, Number(cell.hour ?? 0)));
        matrix[dow][hour] += num(cell.bookings ?? cell.count);
      }
      heatmap = matrix;
    }
  }
  const dist = ((r.event_type_distribution ?? r.event_types ?? []) as Record<string, unknown>[]).map((row) => ({
    name: String(row.name ?? row.event_type ?? ""),
    count: num(row.count ?? row.bookings),
  }));
  const retention = ((r.retention ?? r.cohorts ?? []) as Record<string, unknown>[]).map((row) => ({
    cohort: String(row.cohort ?? row.bucket ?? ""),
    retained_pct: num(row.retained_pct ?? row.retention_pct),
  }));
  return { kpis, trends, heatmap, event_type_distribution: dist, retention };
}

interface MeProfile {
  id?: string;
  email?: string;
  full_name?: string | null;
  display_name?: string | null;
  bio?: string | null;
  job_title?: string | null;
  company?: string | null;
  phone?: string | null;
  contact_email?: string | null;
  timezone?: string | null;
  language?: string | null;
  date_format?: string | null;
  time_format?: string | null;
  week_start?: number | null;
  profile_visibility?: string | null;
}

interface SessionRecord {
  id: string;
  device?: string | null;
  ip?: string | null;
  created_at?: string | null;
  last_active?: string | null;
  current?: boolean | null;
}

interface LoginEvent {
  time: string;
  ip?: string | null;
  device?: string | null;
  success?: boolean | null;
}

interface NotificationRecord {
  id: string;
  type?: string | null;
  title: string;
  body?: string | null;
  read?: boolean | null;
  created_at?: string | null;
}

/* ===================== layout ===================== */

export function DashboardLayoutRoute() {
  const accessToken = useAuthStore((s) => s.accessToken);
  const sections: NavSection[] = [
    {
      items: [
        { to: "/dashboard", labelKey: "nav.overview", icon: NAV_ICONS.overview, end: true },
        { to: "/dashboard/calendar", labelKey: "nav.calendar", icon: NAV_ICONS.calendar },
        { to: "/dashboard/bookings", labelKey: "nav.bookings", icon: NAV_ICONS.bookings },
        { to: "/dashboard/event-types", labelKey: "nav.eventTypes", icon: NAV_ICONS.eventTypes },
        { to: "/dashboard/availability", labelKey: "nav.availability", icon: NAV_ICONS.availability },
        { to: "/dashboard/customers", labelKey: "nav.customers", icon: NAV_ICONS.customers },
        { to: "/dashboard/analytics", labelKey: "nav.analytics", icon: NAV_ICONS.analytics },
      ],
    },
    {
      items: [
        { to: "/dashboard/aether-x", labelKey: "nav.aetherX", icon: NAV_ICONS.aetherX },
        { to: "/dashboard/aether-x/autonomous", labelKey: "nav.aetherXAutonomous", icon: NAV_ICONS.aetherXAutonomous },
      ],
    },
    {
      items: [
        { to: "/dashboard/teams", labelKey: "nav.teams", icon: NAV_ICONS.teams },
        { to: "/dashboard/resources", labelKey: "nav.resources", icon: NAV_ICONS.resources },
        { to: "/dashboard/staff", labelKey: "nav.staff", icon: NAV_ICONS.staff },
        { to: "/dashboard/integrations", labelKey: "nav.integrations", icon: NAV_ICONS.integrations },
        { to: "/dashboard/polls", labelKey: "nav.polls", icon: NAV_ICONS.polls },
      ],
    },
    {
      items: [
        { to: "/dashboard/developers", labelKey: "nav.developers", icon: NAV_ICONS.developers },
        { to: "/dashboard/developers/keys", labelKey: "dev.keysTitle", icon: NAV_ICONS.developers },
        { to: "/dashboard/developers/webhooks", labelKey: "dev.webhooksTitle", icon: NAV_ICONS.developers },
        { to: "/dashboard/developers/connectors", labelKey: "dev.connectorsTitle", icon: NAV_ICONS.developers },
        { to: "/dashboard/developers/usage", labelKey: "dev.usageTitle", icon: NAV_ICONS.developers },
        { to: "/dashboard/developers/apps", labelKey: "dev.appsTitle", icon: NAV_ICONS.developers },
        { to: "/dashboard/developers/docs", labelKey: "dev.docsTitle", icon: NAV_ICONS.developers },
      ],
    },
    {
      items: [
        { to: "/dashboard/business/new", labelKey: "nav.newBusiness", icon: NAV_ICONS.organization },
        { to: "/dashboard/settings", labelKey: "nav.settings", icon: NAV_ICONS.settings },
        { to: "/dashboard/security", labelKey: "nav.security", icon: NAV_ICONS.security },
        { to: "/dashboard/notifications", labelKey: "nav.notifications", icon: NAV_ICONS.notifications },
      ],
    },
  ];
  if (!accessToken) return <Navigate to="/login" replace />;
  return <AppShell sections={sections} />;
}

/* ===================== overview ===================== */

export function Overview() {
  const { t } = useTranslation();
  const user = useAuthStore((s) => s.user);
  const overview = useQuery({
    queryKey: ["me-overview"],
    queryFn: () => get<OverviewData>("/me/overview"),
  });
  useUnauthorizedGuard(overview.error);

  if (overview.isLoading) {
    return (
      <div className="space-y-4">
        <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
          {Array.from({ length: 4 }).map((_, i) => <Skeleton key={i} className="h-24" />)}
        </div>
        <Skeleton className="h-48" />
      </div>
    );
  }

  const data = overview.data ?? {};
  const checklist = data.checklist ?? {};
  const steps: { done: boolean; label: string; to: string }[] = [
    { done: checklist.org_exists !== false, label: t("dashboard.stepCreateBusiness"), to: "/dashboard/business/new" },
    { done: Boolean(checklist.event_type_created), label: t("dashboard.stepCreateEventType"), to: "/dashboard/event-types" },
    { done: Boolean(checklist.availability_set), label: t("dashboard.stepSetAvailability"), to: "/dashboard/availability" },
    { done: Boolean(checklist.booking_link_shared), label: t("dashboard.stepShareLink"), to: "/dashboard/settings" },
    { done: Boolean(checklist.first_booking), label: t("dashboard.stepFirstBooking"), to: "/dashboard/calendar" },
  ];
  const allDone = steps.every((s) => s.done);
  const todayBookings = data.today_bookings ?? [];

  return (
    <div>
      <PageHeader
        title={t("dashboard.overviewTitle")}
        description={user ? `${t("dashboard.welcomeBack")}, ${user.display_name || user.full_name || user.email}` : undefined}
      />

      <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
        <KpiCard label={t("dashboard.kpiToday")} value={data.today_count ?? 0} icon={<CalendarDays className="h-4 w-4" />} />
        <KpiCard label={t("dashboard.kpiUpcoming")} value={data.upcoming_count ?? 0} icon={<Clock className="h-4 w-4" />} />
        <KpiCard label={t("dashboard.kpiPending")} value={data.pending_approvals ?? 0} icon={<Users className="h-4 w-4" />} />
        <KpiCard label={t("dashboard.kpiUnread")} value={data.unread_notifications ?? 0} icon={<Bell className="h-4 w-4" />} />
      </div>

      <div className="mt-4 grid gap-4 lg:grid-cols-3">
        <Card className="lg:col-span-2">
          <CardHeader className="flex-row items-center justify-between space-y-0">
            <CardTitle>{t("dashboard.todayBookings")}</CardTitle>
            <Link to="/dashboard/bookings" className="text-xs text-primary hover:underline">
              {t("dashboard.viewAll")}
            </Link>
          </CardHeader>
          <CardContent>
            {todayBookings.length === 0 ? (
              <EmptyState
                icon={<CalendarDays className="h-8 w-8" />}
                title={t("dashboard.noBookingsToday")}
              />
            ) : (
              <ul className="divide-y">
                {todayBookings.map((b) => (
                  <li key={b.id} className="flex items-center justify-between gap-3 py-2">
                    <div className="flex min-w-0 items-center gap-3">
                      <span className="w-14 shrink-0 text-xs font-semibold tabular-nums text-muted-foreground">
                        {formatTime(b.starts_at)}
                      </span>
                      <div className="min-w-0">
                        <div className="truncate text-sm font-medium">{b.event_type_name || b.title || "—"}</div>
                        <div className="truncate text-xs text-muted-foreground">
                          {b.attendee_name || b.attendee_email || "—"}
                        </div>
                      </div>
                    </div>
                    <StatusBadge status={b.status} />
                  </li>
                ))}
              </ul>
            )}
          </CardContent>
        </Card>

        <Card>
          <CardHeader>
            <CardTitle>{t("dashboard.gettingStarted")}</CardTitle>
          </CardHeader>
          <CardContent className="space-y-3">
            {allDone && <Badge variant="success">{t("dashboard.checklistDone")}</Badge>}
            <ul className="space-y-2">
              {steps.map((s) => (
                <li key={s.label}>
                  <Link to={s.to} className="flex items-center gap-2 text-sm hover:text-primary">
                    {s.done
                      ? <CheckCircle2 className="h-4 w-4 shrink-0 text-emerald-500" />
                      : <Circle className="h-4 w-4 shrink-0 text-muted-foreground/50" />}
                    <span className={cn(s.done && "text-muted-foreground line-through")}>{s.label}</span>
                  </Link>
                </li>
              ))}
            </ul>
          </CardContent>
        </Card>
      </div>

      <Card className="mt-4">
        <CardHeader>
          <CardTitle>{t("dashboard.quickActions")}</CardTitle>
        </CardHeader>
        <CardContent className="flex flex-wrap gap-2">
          <Link to="/dashboard/event-types" className="inline-flex">
            <Button size="sm"><Plus className="h-4 w-4" />{t("dashboard.newEventType")}</Button>
          </Link>
          <Link to="/dashboard/availability" className="inline-flex">
            <Button size="sm" variant="outline"><Clock className="h-4 w-4" />{t("dashboard.setAvailability")}</Button>
          </Link>
          <Link to="/dashboard/business/new" className="inline-flex">
            <Button size="sm" variant="outline"><Building2 className="h-4 w-4" />{t("dashboard.newBusiness")}</Button>
          </Link>
          <span className="inline-flex items-center gap-1.5 rounded-full bg-emerald-100 px-2.5 py-1 text-2xs font-semibold text-emerald-700 dark:bg-emerald-950 dark:text-emerald-400">
            {t("dashboard.workspaceBadge")}
          </span>
        </CardContent>
      </Card>
    </div>
  );
}

/* ===================== calendar ===================== */

function dateKeyOf(d: Date): string {
  const p = (n: number) => String(n).padStart(2, "0");
  return `${d.getFullYear()}-${p(d.getMonth() + 1)}-${p(d.getDate())}`;
}

function BookingChip({ b, onClick, draggable, dragging, onDragStart, onDragEnd }: {
  b: CalBooking;
  onClick?: () => void;
  draggable?: boolean;
  dragging?: boolean;
  onDragStart?: () => void;
  onDragEnd?: () => void;
}) {
  const color = b.color && /^#[0-9a-fA-F]{6}$/.test(b.color) ? b.color : undefined;
  return (
    <button
      type="button"
      onClick={onClick}
      draggable={draggable}
      onDragStart={onDragStart ? (e) => { e.dataTransfer.setData("text/plain", b.id); e.dataTransfer.effectAllowed = "move"; onDragStart(); } : undefined}
      onDragEnd={onDragEnd}
      className={cn(
        "block w-full truncate rounded border px-1.5 py-0.5 text-left text-2xs font-medium",
        draggable && "cursor-grab active:cursor-grabbing",
        dragging && "opacity-40",
      )}
      style={color ? { backgroundColor: `${color}24`, color, borderColor: `${color}66` } : undefined}
    >
      <span className="mr-1 tabular-nums opacity-80">{formatTime(b.starts_at)}</span>
      {b.title}
    </button>
  );
}

function CalendarDayList({ bookings, emptyText }: { bookings: CalBooking[]; emptyText: string }) {
  if (bookings.length === 0) return <p className="py-6 text-center text-sm text-muted-foreground">{emptyText}</p>;
  return (
    <ul className="space-y-2">
      {bookings
        .slice()
        .sort((a, b) => a.starts_at.localeCompare(b.starts_at))
        .map((b) => (
          <li key={b.id} className="flex items-start justify-between gap-2 rounded-md border p-2">
            <div className="min-w-0">
              <div className="truncate text-sm font-medium">{b.title}</div>
              <div className="text-xs text-muted-foreground">
                {formatTime(b.starts_at)} – {b.ends_at ? formatTime(b.ends_at) : "…"}
              </div>
            </div>
            <StatusBadge status={b.status} />
          </li>
        ))}
    </ul>
  );
}

export function CalendarPage() {
  const { t } = useTranslation();
  const qc = useQueryClient();
  const apiToast = useApiToast();
  const [month, setMonth] = React.useState(() => new Date());
  const [view, setView] = React.useState<"month" | "week" | "day">("month");
  const [selectedDay, setSelectedDay] = React.useState(() => new Date());
  const [panelOpen, setPanelOpen] = React.useState(false);
  const [moveTarget, setMoveTarget] = React.useState<MoveTarget | null>(null);
  const [dragId, setDragId] = React.useState<string | null>(null);
  const [weekOver, setWeekOver] = React.useState<string | null>(null);

  const cal = useQuery({
    queryKey: ["calendar", monthParam(month)],
    queryFn: () => get<CalendarResponse>("/calendar", { month: monthParam(month) }),
  });
  useUnauthorizedGuard(cal.error);

  const bookings = React.useMemo(() => cal.data?.bookings ?? [], [cal.data]);
  const blocked = cal.data?.blocked_dates ?? undefined;

  const dayBookings = React.useMemo(() => {
    return bookings.filter((b) => isSameDay(new Date(b.starts_at), selectedDay));
  }, [bookings, selectedDay]);

  const move = useMutation({
    mutationFn: ({ id, newStart }: { id: string; newStart: string }) =>
      post(`/bookings/${id}/reschedule`, { new_start: newStart }),
    onSuccess: () => {
      toast.success(t("dashboard.rescheduledToast"));
      void qc.invalidateQueries({ queryKey: ["calendar"] });
      void qc.invalidateQueries({ queryKey: ["bookings"] });
    },
    onError: (err) => apiToast(err),
  });

  const requestMove = React.useCallback((b: CalBooking, day: Date) => {
    setMoveTarget({ booking: b, day });
  }, []);

  const confirmMove = React.useCallback(
    (target: MoveTarget) => {
      move.mutate(
        { id: target.booking.id, newStart: movedStartsAt(target.booking, target.day) },
        { onSettled: () => setMoveTarget(null) },
      );
    },
    [move],
  );

  const weekDays = React.useMemo(() => {
    const start = startOfWeek(selectedDay, { weekStartsOn: 0 });
    return Array.from({ length: 7 }, (_, i) => addDays(start, i));
  }, [selectedDay]);

  const dayFmt = new Intl.DateTimeFormat(undefined, { weekday: "long", month: "long", day: "numeric" });

  if (cal.isLoading) {
    return (
      <div>
        <PageHeader title={t("nav.calendar")} />
        <Skeleton className="h-[480px]" />
      </div>
    );
  }

  return (
    <div>
      <PageHeader
        title={t("nav.calendar")}
        actions={
          <>
            <div className="inline-flex h-9 items-center rounded-md bg-muted p-1 text-muted-foreground">
              {(["month", "week", "day"] as const).map((v) => (
                <button
                  key={v}
                  type="button"
                  onClick={() => setView(v)}
                  className={cn(
                    "rounded-sm px-3 py-1 text-sm font-medium",
                    view === v ? "bg-background text-foreground shadow" : "hover:text-foreground",
                  )}
                >
                  {v === "month" ? t("dashboard.calMonth") : v === "week" ? t("dashboard.calWeek") : t("dashboard.calDay")}
                </button>
              ))}
            </div>
            <Button variant="outline" size="icon" aria-label={t("dashboard.calPrev")} onClick={() => setMonth((m) => addMonths(m, -1))}>
              <ChevronLeft className="h-4 w-4" />
            </Button>
            <Button variant="outline" size="sm" onClick={() => { setMonth(new Date()); setSelectedDay(new Date()); }}>
              {t("dashboard.calToday")}
            </Button>
            <Button variant="outline" size="icon" aria-label={t("dashboard.calNext")} onClick={() => setMonth((m) => addMonths(m, 1))}>
              <ChevronRight className="h-4 w-4" />
            </Button>
          </>
        }
      />

      <div className="mb-2 flex items-center gap-3 text-xs text-muted-foreground">
        <span className="font-medium">{dayFmt.format(month)}</span>
        <span>{t("dashboard.calBlockedLegend")}</span>
      </div>

      {view === "month" && (
        <CalendarGrid
          month={month}
          bookings={bookings}
          blockedDates={blocked}
          selectedDay={selectedDay}
          onDayClick={(d) => { setSelectedDay(d); setPanelOpen(true); }}
          onMoveBooking={requestMove}
        />
      )}

      {view === "week" && (
        <div className="overflow-hidden rounded-lg border bg-card">
          <div className="grid grid-cols-7 border-b bg-muted/40">
            {weekDays.map((d) => (
              <button
                key={d.toISOString()}
                type="button"
                onClick={() => setSelectedDay(d)}
                className={cn(
                  "px-2 py-1.5 text-center text-2xs font-semibold uppercase tracking-wide text-muted-foreground hover:bg-accent",
                  isSameDay(d, selectedDay) && "bg-primary/10 text-primary",
                )}
              >
                {new Intl.DateTimeFormat(undefined, { weekday: "short", day: "numeric" }).format(d)}
              </button>
            ))}
          </div>
          <div className="grid grid-cols-7">
            {weekDays.map((d) => {
              const dayBs = bookings.filter((b) => isSameDay(new Date(b.starts_at), d));
              return (
                <div
                  key={d.toISOString()}
                  className={cn(
                    "min-h-[180px] space-y-1 border-r border-b p-1.5 last:border-r-0 [&:nth-child(7n)]:border-r-0",
                    weekOver === dateKeyOf(d) && "bg-accent ring-2 ring-inset ring-primary",
                  )}
                  onDragOver={(e) => { if (dragId) { e.preventDefault(); e.dataTransfer.dropEffect = "move"; setWeekOver(dateKeyOf(d)); } }}
                  onDragLeave={() => setWeekOver((k) => (k === dateKeyOf(d) ? null : k))}
                  onDrop={(e) => {
                    e.preventDefault();
                    setWeekOver(null);
                    const id = e.dataTransfer.getData("text/plain") || dragId;
                    setDragId(null);
                    const b = bookings.find((x) => x.id === id);
                    if (b) requestMove(b, d);
                  }}
                >
                  {dayBs.map((b) => (
                    <BookingChip
                      key={b.id}
                      b={b}
                      draggable
                      dragging={dragId === b.id}
                      onDragStart={() => setDragId(b.id)}
                      onDragEnd={() => { setDragId(null); setWeekOver(null); }}
                      onClick={() => { setSelectedDay(d); setPanelOpen(true); }}
                    />
                  ))}
                </div>
              );
            })}
          </div>
        </div>
      )}

      {view === "day" && (
        <Card>
          <CardHeader>
            <CardTitle className="text-sm">{t("dashboard.calDaySchedule", { date: dayFmt.format(selectedDay) })}</CardTitle>
          </CardHeader>
          <CardContent>
            <CalendarDayList bookings={dayBookings} emptyText={t("dashboard.calDayEmpty")} />
          </CardContent>
        </Card>
      )}

      <SidePanel open={panelOpen} onClose={() => setPanelOpen(false)} title={t("dashboard.calDaySchedule", { date: dayFmt.format(selectedDay) })}>
        <CalendarDayList bookings={dayBookings} emptyText={t("dashboard.calDayEmpty")} />
      </SidePanel>

      <MoveBookingDialog
        target={moveTarget}
        pending={move.isPending}
        onClose={() => setMoveTarget(null)}
        onConfirm={confirmMove}
      />
    </div>
  );
}

/* ===================== bookings ===================== */

const STATUS_OPTIONS = ["confirmed", "pending_approval", "hold", "completed", "cancelled", "no_show"];

export function BookingsPage() {
  const { t } = useTranslation();
  const [sp] = useSearchParams();
  const [filters, setFilters] = React.useState({
    status: "", eventTypeId: "", from: "", to: "", q: sp.get("q") ?? "", page: 1,
  });
  const [qInput, setQInput] = React.useState(sp.get("q") ?? "");
  const [selected, setSelected] = React.useState<BookingRow | null>(null);
  const apiToast = useApiToast();

  React.useEffect(() => {
    const id = window.setTimeout(() => {
      setFilters((f) => (f.q === qInput ? f : { ...f, q: qInput, page: 1 }));
    }, 300);
    return () => window.clearTimeout(id);
  }, [qInput]);

  const bookings = useQuery({
    queryKey: ["bookings", filters],
    queryFn: () =>
      get<Page<BookingRow>>("/bookings", {
        status: filters.status || undefined,
        event_type_id: filters.eventTypeId || undefined,
        date_from: filters.from || undefined,
        date_to: filters.to || undefined,
        q: filters.q || undefined,
        page: filters.page,
        page_size: 20,
      }),
  });
  useUnauthorizedGuard(bookings.error);

  const eventTypes = useQuery({
    queryKey: ["event-types"],
    queryFn: async () => listOf<EventTypeRecord>(await get<EventTypeRecord[] | { items?: EventTypeRecord[] }>("/event-types")),
  });

  const exportCsv = async () => {
    try {
      await downloadRaw("/bookings/export", {
        format: "csv",
        status: filters.status || undefined,
        event_type_id: filters.eventTypeId || undefined,
        date_from: filters.from || undefined,
        date_to: filters.to || undefined,
        q: filters.q || undefined,
      }, "bookings.csv");
      toast.success(t("dashboard.exportReadyToast"));
    } catch (err) {
      apiToast(err, t("dashboard.exportFailed"));
    }
  };

  const exportJson = async () => {
    try {
      const data = await get<unknown>("/bookings/export", { format: "json" });
      downloadFile("bookings.json", JSON.stringify(data, null, 2), "application/json");
      toast.success(t("dashboard.exportReadyToast"));
    } catch (err) {
      apiToast(err, t("dashboard.exportFailed"));
    }
  };

  const rows = bookings.data?.items;

  return (
    <div>
      <PageHeader
        title={t("dashboard.bookingsTitle")}
        actions={
          <>
            <Button variant="outline" size="sm" onClick={() => void exportCsv()}>
              <Download className="h-4 w-4" />{t("dashboard.exportCsv")}
            </Button>
            <Button variant="outline" size="sm" onClick={() => void exportJson()}>
              <FileJson className="h-4 w-4" />{t("dashboard.exportJson")}
            </Button>
          </>
        }
      />

      <div className="mb-3 grid gap-2 sm:grid-cols-2 lg:grid-cols-5">
        <Select
          value={filters.status}
          onChange={(e) => setFilters((f) => ({ ...f, status: e.target.value, page: 1 }))}
          aria-label={t("dashboard.filterStatus")}
        >
          <option value="">{t("dashboard.filterStatus")}</option>
          {STATUS_OPTIONS.map((s) => (
            <option key={s} value={s}>{statusLabel(s, t)}</option>
          ))}
        </Select>
        <Select
          value={filters.eventTypeId}
          onChange={(e) => setFilters((f) => ({ ...f, eventTypeId: e.target.value, page: 1 }))}
          aria-label={t("dashboard.filterEventType")}
        >
          <option value="">{t("dashboard.filterEventType")}</option>
          {(eventTypes.data ?? []).map((et) => (
            <option key={et.id} value={et.id}>{et.name}</option>
          ))}
        </Select>
        <Input type="date" aria-label={t("dashboard.filterFrom")} value={filters.from} onChange={(e) => setFilters((f) => ({ ...f, from: e.target.value, page: 1 }))} />
        <Input type="date" aria-label={t("dashboard.filterTo")} value={filters.to} onChange={(e) => setFilters((f) => ({ ...f, to: e.target.value, page: 1 }))} />
        <Input
          type="search"
          placeholder={t("dashboard.filterSearch")}
          value={qInput}
          onChange={(e) => setQInput(e.target.value)}
        />
      </div>

      <DataTable<BookingRow>
        columns={[
          {
            key: "when",
            header: t("dashboard.colWhen"),
            render: (r) => (
              <div>
                <div className="text-sm font-medium">{formatDateTime(r.starts_at)}</div>
                {r.ends_at && <div className="text-2xs text-muted-foreground">{formatTime(r.ends_at)}</div>}
              </div>
            ),
          },
          { key: "event", header: t("dashboard.colEvent"), render: (r) => <span className="text-sm">{r.event_type_name || "—"}</span> },
          {
            key: "attendee",
            header: t("dashboard.colAttendee"),
            render: (r) => (
              <div>
                <div className="text-sm">{r.attendee_name || "—"}</div>
                {r.attendee_email && <div className="text-2xs text-muted-foreground">{r.attendee_email}</div>}
              </div>
            ),
          },
          { key: "status", header: t("dashboard.colStatus"), render: (r) => <StatusBadge status={r.status} /> },
        ]}
        rows={rows}
        loading={bookings.isLoading}
        rowKey={(r) => r.id}
        onRowClick={(r) => setSelected(r)}
        page={bookings.data?.page}
        pages={bookings.data?.pages}
        total={bookings.data?.total}
        onPageChange={(p) => setFilters((f) => ({ ...f, page: p }))}
        empty={
          <EmptyState
            icon={<Clock className="h-8 w-8" />}
            title={t("dashboard.bookingsEmpty")}
            description={t("dashboard.bookingsEmptyDesc")}
            action={
              <Button
                variant="outline"
                size="sm"
                onClick={() => { setFilters({ status: "", eventTypeId: "", from: "", to: "", q: "", page: 1 }); setQInput(""); }}
              >
                {t("dashboard.clearFilters")}
              </Button>
            }
          />
        }
      />

      <BookingDetailDrawer booking={selected} onClose={() => setSelected(null)} />
    </div>
  );
}

/* ---------- booking detail drawer ---------- */

export function BookingDetailDrawer({ booking, onClose }: {
  booking: BookingRow | null;
  onClose: () => void;
}) {
  const { t } = useTranslation();
  const qc = useQueryClient();
  const apiToast = useApiToast();
  const open = booking !== null;
  const [notes, setNotes] = React.useState("");
  const [cancelReason, setCancelReason] = React.useState("");
  const [newStart, setNewStart] = React.useState("");
  const [reassignOpen, setReassignOpen] = React.useState(false);
  const [reassignTo, setReassignTo] = React.useState("");

  const detail = useQuery({
    queryKey: ["booking", booking?.id],
    queryFn: () => get<BookingDetail>(`/bookings/${booking?.id}`),
    enabled: open,
  });
  useUnauthorizedGuard(detail.error);

  React.useEffect(() => {
    if (detail.data) setNotes(detail.data.notes ?? "");
  }, [detail.data]);

  React.useEffect(() => {
    setCancelReason("");
    setNewStart("");
    setReassignOpen(false);
    setReassignTo("");
  }, [booking?.id]);

  const orgSlug = booking?.org_slug || detail.data?.org_slug || null;

  const members = useQuery({
    queryKey: ["org-members", orgSlug],
    queryFn: async () =>
      listOf<OrgMemberLite>(
        await get<OrgMemberLite[] | { items?: OrgMemberLite[] }>(`/orgs/${orgSlug}/members`),
      ),
    enabled: open && reassignOpen && Boolean(orgSlug),
  });

  const act = useMutation({
    mutationFn: ({ action, body }: { action: string; body?: unknown }) =>
      post(`/bookings/${booking?.id}/${action}`, body),
    onSuccess: (_data, vars) => {
      const msgs: Record<string, string> = {
        complete: t("dashboard.completedToast"),
        "no-show": t("dashboard.noShowToast"),
        approve: t("dashboard.approvedToast"),
        notes: t("dashboard.notesSavedToast"),
        "resend-confirmation": t("dashboard.resentToast"),
        reassign: t("dashboard.reassignedToast"),
        cancel: t("dashboard.cancelledToast"),
        reschedule: t("dashboard.rescheduledToast"),
        "attendees/remove": t("dashboard.attendeeRemovedToast"),
      };
      toast.success(msgs[vars.action] ?? t("common.saved"));
      void qc.invalidateQueries({ queryKey: ["bookings"] });
      void qc.invalidateQueries({ queryKey: ["booking", booking?.id] });
    },
    onError: (err) => apiToast(err),
  });

  const isGroup = Boolean(detail.data?.attendees && detail.data.attendees.length > 0) || Boolean(booking?.is_group);

  return (
    <SidePanel open={open} onClose={onClose} title={t("dashboard.detailTitle")}>
      {!open || !booking ? null : (
        <div className="space-y-4">
          <div className="space-y-1.5">
            <div className="flex items-center justify-between gap-2">
              <span className="text-sm font-semibold">{detail.data?.event_type_name || booking.event_type_name || "—"}</span>
              <StatusBadge status={detail.data?.status ?? booking.status} />
            </div>
            <dl className="space-y-1 text-sm text-muted-foreground">
              <div className="flex gap-2">
                <dt className="w-20 shrink-0">{t("dashboard.whenLabel")}</dt>
                <dd>{formatDateTime(detail.data?.starts_at ?? booking.starts_at)}</dd>
              </div>
              <div className="flex gap-2">
                <dt className="w-20 shrink-0">{t("dashboard.colAttendee")}</dt>
                <dd>
                  {detail.data?.attendee_name || booking.attendee_name || "—"}
                  {(detail.data?.attendee_email || booking.attendee_email) && (
                    <span className="block text-xs">{detail.data?.attendee_email || booking.attendee_email}</span>
                  )}
                </dd>
              </div>
              {(detail.data?.host_name || booking.host_name) && (
                <div className="flex gap-2">
                  <dt className="w-20 shrink-0">{t("dashboard.hostLabel")}</dt>
                  <dd>{detail.data?.host_name || booking.host_name}</dd>
                </div>
              )}
              {(detail.data?.location_value) && (
                <div className="flex gap-2">
                  <dt className="w-20 shrink-0">{t("dashboard.locationLabel")}</dt>
                  <dd className="break-all">{detail.data.location_value}</dd>
                </div>
              )}
            </dl>
            {isGroup && <Badge variant="secondary">{t("dashboard.groupLabel")}</Badge>}
          </div>

          {/* actions */}
          <div className="flex flex-wrap gap-2">
            <Button size="sm" variant="outline" disabled={act.isPending} onClick={() => act.mutate({ action: "complete" })}>
              <CheckCircle2 className="h-3.5 w-3.5" />{t("dashboard.actionComplete")}
            </Button>
            <Button size="sm" variant="outline" disabled={act.isPending} onClick={() => act.mutate({ action: "no-show" })}>
              <X className="h-3.5 w-3.5" />{t("dashboard.actionNoShow")}
            </Button>
            {(detail.data?.status ?? booking.status) === "pending_approval" && (
              <Button size="sm" disabled={act.isPending} onClick={() => act.mutate({ action: "approve" })}>
                <CheckCircle2 className="h-3.5 w-3.5" />{t("dashboard.actionApprove")}
              </Button>
            )}
            <Button size="sm" variant="outline" disabled={act.isPending} onClick={() => act.mutate({ action: "resend-confirmation" })}>
              <Send className="h-3.5 w-3.5" />{t("dashboard.actionResend")}
            </Button>
            {orgSlug && (
              <Button size="sm" variant="outline" onClick={() => setReassignOpen((v) => !v)}>
                <Users className="h-3.5 w-3.5" />{t("dashboard.actionReassign")}
              </Button>
            )}
          </div>

          {reassignOpen && orgSlug && (
            <div className="space-y-2 rounded-md border p-3">
              <Field label={t("dashboard.selectMemberLabel")}>
                <Select value={reassignTo} onChange={(e) => setReassignTo(e.target.value)}>
                  <option value="">—</option>
                  {(members.data ?? []).map((m) => (
                    <option key={m.user_id ?? m.id ?? m.email} value={m.user_id ?? m.id ?? ""}>
                      {m.full_name || m.email} {m.role === "owner" ? "★" : ""}
                    </option>
                  ))}
                </Select>
              </Field>
              <Button
                size="sm"
                disabled={!reassignTo || act.isPending}
                onClick={() => act.mutate({ action: "reassign", body: { host_user_id: reassignTo } })}
              >
                {t("dashboard.reassignConfirm")}
              </Button>
            </div>
          )}

          {/* notes */}
          <div className="space-y-2">
            <Label>{t("dashboard.notesLabel")}</Label>
            <Textarea value={notes} onChange={(e) => setNotes(e.target.value)} placeholder={t("dashboard.notesPlaceholder")} />
            <Button size="sm" variant="outline" disabled={act.isPending} onClick={() => act.mutate({ action: "notes", body: { note: notes } })}>
              {t("dashboard.saveNotes")}
            </Button>
          </div>

          {/* group attendees */}
          {detail.data?.attendees && detail.data.attendees.length > 0 && (
            <div className="space-y-2">
              <Label>{t("dashboard.attendeesLabel")}</Label>
              <ul className="divide-y rounded-md border">
                {detail.data.attendees.map((a) => (
                  <li key={a.email} className="flex items-center justify-between gap-2 px-2 py-1.5 text-sm">
                    <span className="min-w-0 truncate">{a.name || a.email}</span>
                    <button
                      type="button"
                      className="rounded p-1 text-muted-foreground hover:bg-accent hover:text-destructive"
                      aria-label={t("dashboard.removeAttendee")}
                      disabled={act.isPending}
                      onClick={() => act.mutate({ action: "attendees/remove", body: { email: a.email } })}
                    >
                      <X className="h-3.5 w-3.5" />
                    </button>
                  </li>
                ))}
              </ul>
            </div>
          )}

          {/* reschedule + cancel */}
          <div className="space-y-2 rounded-md border p-3">
            <Field label={t("dashboard.newStartLabel")}>
              <Input type="datetime-local" value={newStart} onChange={(e) => setNewStart(e.target.value)} />
            </Field>
            <Button
              size="sm"
              variant="outline"
              disabled={!newStart || act.isPending}
              onClick={() =>
                act.mutate({ action: "reschedule", body: { new_start: new Date(newStart).toISOString() } })
              }
            >
              {t("dashboard.applyReschedule")}
            </Button>
            <div className="border-t pt-2">
              <Field label={t("dashboard.cancelReason")}>
                <Input value={cancelReason} onChange={(e) => setCancelReason(e.target.value)} placeholder={t("dashboard.cancelReasonPlaceholder")} />
              </Field>
              <Button
                size="sm"
                variant="destructive"
                className="mt-2"
                disabled={act.isPending}
                onClick={() => act.mutate({ action: "cancel", body: { reason: cancelReason || undefined } })}
              >
                {t("dashboard.actionCancel")}
              </Button>
            </div>
          </div>

          {/* answers */}
          <div>
            <Label>{t("dashboard.answersLabel")}</Label>
            {detail.data?.answers && Object.keys(detail.data.answers).length > 0 ? (
              <dl className="mt-1 divide-y rounded-md border">
                {Object.entries(detail.data.answers).map(([k, v]) => (
                  <div key={k} className="flex gap-2 px-2 py-1.5 text-sm">
                    <dt className="w-32 shrink-0 text-muted-foreground">{k}</dt>
                    <dd className="min-w-0 break-all">{String(v)}</dd>
                  </div>
                ))}
              </dl>
            ) : (
              <p className="mt-1 text-sm text-muted-foreground">{t("dashboard.noAnswers")}</p>
            )}
          </div>

          {/* activity trail */}
          <div>
            <Label>{t("dashboard.activityLabel")}</Label>
            {detail.data?.events && detail.data.events.length > 0 ? (
              <ul className="mt-2 space-y-2 border-l-2 pl-3">
                {detail.data.events.map((e) => (
                  <li key={e.id} className="relative text-sm">
                    <span className="absolute -left-[19px] top-1.5 h-2 w-2 rounded-full bg-primary/60" />
                    <div>{e.message || e.kind || "—"}</div>
                    <div className="text-2xs text-muted-foreground">{formatDateTime(e.created_at)}</div>
                  </li>
                ))}
              </ul>
            ) : (
              <p className="mt-1 text-sm text-muted-foreground">{t("dashboard.noActivity")}</p>
            )}
          </div>

          {detail.isLoading && <Spinner />}
        </div>
      )}
    </SidePanel>
  );
}

/* ===================== event types ===================== */

function visibilityLabel(v: string | null | undefined, t: (k: string) => string): string {
  if (v === "private") return t("dashboard.visibilityPrivate");
  if (v === "unlisted") return t("dashboard.visibilityUnlisted");
  return t("dashboard.visibilityPublic");
}

export function EventTypesPage() {
  const { t } = useTranslation();
  const navigate = useNavigate();
  const user = useAuthStore((s) => s.user);
  const qc = useQueryClient();
  const apiToast = useApiToast();
  const [pendingDelete, setPendingDelete] = React.useState<EventTypeRecord | null>(null);

  const eventTypes = useQuery({
    queryKey: ["event-types"],
    queryFn: async () => listOf<EventTypeRecord>(await get<EventTypeRecord[] | { items?: EventTypeRecord[] }>("/event-types")),
  });
  useUnauthorizedGuard(eventTypes.error);

  const duplicate = useMutation({
    mutationFn: (id: string) => post(`/event-types/${id}/duplicate`),
    onSuccess: () => {
      toast.success(t("dashboard.duplicatedToast"));
      void qc.invalidateQueries({ queryKey: ["event-types"] });
    },
    onError: (err) => apiToast(err),
  });

  const toggleArchive = useMutation({
    mutationFn: ({ id, isActive }: { id: string; isActive: boolean }) => patch(`/event-types/${id}`, { is_active: isActive }),
    onSuccess: (_d, vars) => {
      toast.success(vars.isActive ? t("dashboard.restoredToast") : t("dashboard.archivedToast"));
      void qc.invalidateQueries({ queryKey: ["event-types"] });
    },
    onError: (err) => apiToast(err),
  });

  const orgsQuery = useQuery({
    queryKey: ["orgs-for-links"],
    queryFn: async () => listOf<{ id: string; slug: string }>(await get("/orgs")),
  });
  const orgSlugMap: OrgSlugMap = Object.fromEntries((orgsQuery.data ?? []).map((o) => [String(o.id), String(o.slug)]));

  const remove = useMutation({
    mutationFn: (id: string) => del(`/event-types/${id}`),
    onSuccess: () => {
      toast.success(t("dashboard.deletedToast"));
      void qc.invalidateQueries({ queryKey: ["event-types"] });
    },
    onError: (err) => apiToast(err),
  });

  const copyLink = (et: EventTypeRecord, orgMap: OrgSlugMap) => {
    if (!user?.public_slug || !et.slug) return;
    const url = `${window.location.origin}/book/${etOrgSlug({ org_id: et.org_id }, orgMap)}/${user.public_slug}/${et.slug}`;
    void navigator.clipboard?.writeText(url).then(
      () => toast.success(t("dashboard.linkCopied")),
      () => toast.info(url),
    );
  };

  if (eventTypes.isLoading) {
    return (
      <div>
        <PageHeader title={t("dashboard.eventTypesTitle")} />
        <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-3">
          {Array.from({ length: 6 }).map((_, i) => <Skeleton key={i} className="h-36" />)}
        </div>
      </div>
    );
  }

  const items = eventTypes.data ?? [];

  return (
    <div>
      <PageHeader
        title={t("dashboard.eventTypesTitle")}
        actions={
          <Link to="/dashboard/event-types/new/edit" className="inline-flex">
            <Button size="sm"><Plus className="h-4 w-4" />{t("dashboard.newEventTypeBtn")}</Button>
          </Link>
        }
      />

      {items.length === 0 ? (
        <EmptyState
          icon={<CalendarDays className="h-8 w-8" />}
          title={t("dashboard.emptyEventTypes")}
          description={t("dashboard.emptyEventTypesDesc")}
          action={
            <Link to="/dashboard/event-types/new/edit" className="inline-flex">
              <Button size="sm"><Plus className="h-4 w-4" />{t("dashboard.newEventTypeBtn")}</Button>
            </Link>
          }
        />
      ) : (
        <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-3">
          {items.map((et) => {
            const archived = et.is_active === false;
            const durations = [et.duration_minutes ?? null, ...(et.duration_options ?? [])].filter(Boolean) as number[];
            return (
              <Card key={et.id} className={cn(archived && "opacity-70")}>
                <CardHeader className="pb-2">
                  <div className="flex items-start justify-between gap-2">
                    <div className="flex min-w-0 items-center gap-2">
                      <span
                        className="h-3 w-3 shrink-0 rounded-full"
                        style={{ backgroundColor: et.color && /^#[0-9a-fA-F]{6}$/.test(et.color) ? et.color : "hsl(var(--primary))" }}
                      />
                      <CardTitle className="truncate text-sm">{et.name}</CardTitle>
                    </div>
                    <Dropdown trigger={<Button variant="ghost" size="icon" aria-label={t("common.actions")}><MoreHorizontal className="h-4 w-4" /></Button>}>
                      <DropdownItem onClick={() => navigate(`/dashboard/event-types/${et.id}/edit`)}>
                        <Pencil className="h-3.5 w-3.5" />{t("common.edit")}
                      </DropdownItem>
                      <DropdownItem onClick={() => copyLink(et, orgSlugMap)}>
                        <Copy className="h-3.5 w-3.5" />{t("dashboard.copyLink")}
                      </DropdownItem>
                      <DropdownItem disabled={duplicate.isPending} onClick={() => duplicate.mutate(et.id)}>
                        <Plus className="h-3.5 w-3.5" />{t("dashboard.duplicate")}
                      </DropdownItem>
                      <DropdownSeparator />
                      <DropdownItem disabled={toggleArchive.isPending} onClick={() => toggleArchive.mutate({ id: et.id, isActive: archived })}>
                        {archived ? <><ArchiveRestoreIcon />{t("dashboard.restore")}</> : <><ArchiveIcon />{t("dashboard.archive")}</>}
                      </DropdownItem>
                      <DropdownItem destructive onClick={() => setPendingDelete(et)}>
                        <Trash2 className="h-3.5 w-3.5" />{t("common.delete")}
                      </DropdownItem>
                    </Dropdown>
                  </div>
                  {et.description && <CardDescription className="line-clamp-2">{et.description}</CardDescription>}
                </CardHeader>
                <CardContent className="flex flex-wrap items-center gap-2">
                  <Badge variant="secondary">
                    {durations.length > 0 ? `${durations.join(", ")} ${t("dashboard.minutesShort")}` : "—"}
                  </Badge>
                  <Badge variant="outline">{visibilityLabel(et.visibility, t)}</Badge>
                  <Badge variant={archived ? "warning" : "success"}>
                    {archived ? t("dashboard.statusArchived") : t("dashboard.statusActive")}
                  </Badge>
                </CardContent>
              </Card>
            );
          })}
        </div>
      )}

      <ConfirmDialog
        open={pendingDelete !== null}
        onClose={() => setPendingDelete(null)}
        title={t("dashboard.deleteEventTypeTitle")}
        description={t("dashboard.deleteEventTypeDesc", { name: pendingDelete?.name ?? "" })}
        confirmLabel={t("common.delete")}
        destructive
        loading={remove.isPending}
        onConfirm={() => {
          if (!pendingDelete) return;
          remove.mutate(pendingDelete.id, { onSuccess: () => setPendingDelete(null) });
        }}
      />
    </div>
  );
}

function ArchiveIcon() {
  return <Archive className="h-3.5 w-3.5" />;
}
function ArchiveRestoreIcon() {
  return <ArchiveRestore className="h-3.5 w-3.5" />;
}

/* ===================== event type editor ===================== */

const COLOR_PRESETS = [
  "#2563eb", "#4f46e5", "#7c3aed", "#db2777", "#dc2626", "#ea580c",
  "#ca8a04", "#16a34a", "#0891b2", "#0f766e", "#334155",
];

const QUESTION_TYPES = ["short_text", "long_text", "number", "select", "multi_select", "email", "phone", "date"];

interface QuestionDraft {
  key: string;
  id?: string;
  label: string;
  type: string;
  required: boolean;
  options: string[];
  conditional_on: string;
  conditional_values: string[];
}

export function EventTypeEdit() {
  const { t } = useTranslation();
  const navigate = useNavigate();
  const { id } = useParams<{ id: string }>();
  const user = useAuthStore((s) => s.user);
  const qc = useQueryClient();
  const apiToast = useApiToast();
  const isNew = id === "new";

  const [name, setName] = React.useState("");
  const [nameError, setNameError] = React.useState<string | null>(null);
  const [slug, setSlug] = React.useState("");
  const [slugTouched, setSlugTouched] = React.useState(false);
  const [description, setDescription] = React.useState("");
  const [duration, setDuration] = React.useState("30");
  const [durationOptionsText, setDurationOptionsText] = React.useState("");
  const [locationType, setLocationType] = React.useState("video");
  const [locationValue, setLocationValue] = React.useState("");
  const [color, setColor] = React.useState(COLOR_PRESETS[0]);
  const [visibility, setVisibility] = React.useState("public");
  const [bufferBefore, setBufferBefore] = React.useState("0");
  const [bufferAfter, setBufferAfter] = React.useState("0");
  const [minNotice, setMinNotice] = React.useState("0");
  const [horizon, setHorizon] = React.useState("60");
  const [capacity, setCapacity] = React.useState("1");
  const [requiresApproval, setRequiresApproval] = React.useState(false);
  const [questions, setQuestions] = React.useState<QuestionDraft[]>([]);

  const existing = useQuery({
    queryKey: ["event-type", id],
    queryFn: () => get<EventTypeRecord>(`/event-types/${id}`),
    enabled: !isNew && Boolean(id),
  });
  useUnauthorizedGuard(existing.error);

  React.useEffect(() => {
    const et = existing.data;
    if (!et) return;
    setName(et.name);
    setSlug(et.slug ?? "");
    setSlugTouched(true);
    setDescription(et.description ?? "");
    setDuration(String(et.duration_minutes ?? 30));
    setDurationOptionsText((et.duration_options ?? []).join(", "));
    setLocationType(et.location_type ?? "video");
    setLocationValue(et.location_value ?? "");
    setColor(et.color ?? COLOR_PRESETS[0]);
    setVisibility(et.visibility ?? "public");
    setBufferBefore(String(et.buffer_before ?? 0));
    setBufferAfter(String(et.buffer_after ?? 0));
    setMinNotice(String(et.minimum_notice ?? 0));
    setHorizon(String(et.horizon_days ?? 60));
    setCapacity(String(et.capacity ?? 1));
    setRequiresApproval(Boolean(et.requires_approval));
    setQuestions(
      (et.questions ?? []).map((q) => ({
        key: uid(),
        id: q.id,
        label: q.label,
        type: q.type,
        required: Boolean(q.required),
        options: q.options ?? [],
        conditional_on: q.conditional_on ?? "",
        conditional_values: Array.isArray(q.conditional_values)
          ? q.conditional_values
          : q.conditional_values
            ? [String(q.conditional_values)]
            : [],
      })),
    );
  }, [existing.data]);

  const updateName = (v: string) => {
    setName(v);
    if (!slugTouched) setSlug(slugify(v));
  };

  const save = useMutation({
    mutationFn: (payload: Record<string, unknown>) =>
      isNew ? post("/event-types", payload) : patch(`/event-types/${id}`, payload),
    onSuccess: () => {
      toast.success(t("dashboard.savedToast"));
      void qc.invalidateQueries({ queryKey: ["event-types"] });
      navigate("/dashboard/event-types");
    },
    onError: (err) => apiToast(err),
  });

  const addQuestion = () => {
    setQuestions((qs) => [
      ...qs,
      { key: uid(), label: "", type: "short_text", required: false, options: [], conditional_on: "", conditional_values: [] },
    ]);
  };

  const updateQuestion = (key: string, patchDraft: Partial<QuestionDraft>) => {
    setQuestions((qs) => qs.map((q) => (q.key === key ? { ...q, ...patchDraft } : q)));
  };

  const moveQuestion = (index: number, dir: -1 | 1) => {
    setQuestions((qs) => {
      const next = qs.slice();
      const j = index + dir;
      if (j < 0 || j >= next.length) return qs;
      const tmp = next[index];
      next[index] = next[j];
      next[j] = tmp;
      return next;
    });
  };

  const onSubmit = (e: React.FormEvent) => {
    e.preventDefault();
    setNameError(null);
    if (!name.trim()) {
      setNameError(t("dashboard.nameRequired"));
      return;
    }
    const durationOptions = durationOptionsText
      .split(/[\s,]+/)
      .map((s) => Number.parseInt(s, 10))
      .filter((n) => Number.isFinite(n) && n > 0);
    save.mutate({
      name: name.trim(),
      slug: slug || slugify(name),
      description: description || null,
      duration_minutes: Number.parseInt(duration, 10) || 30,
      duration_options: durationOptions,
      location_type: locationType,
      location_value: locationValue || null,
      color,
      visibility,
      buffer_before: Number.parseInt(bufferBefore, 10) || 0,
      buffer_after: Number.parseInt(bufferAfter, 10) || 0,
      minimum_notice: Number.parseInt(minNotice, 10) || 0,
      horizon_days: Number.parseInt(horizon, 10) || 60,
      capacity: Number.parseInt(capacity, 10) || 1,
      requires_approval: requiresApproval,
      questions: questions.map((q) => ({
        id: q.id ?? undefined,
        label: q.label,
        type: q.type,
        required: q.required,
        options: q.options.length > 0 ? q.options : null,
        conditional_on: q.conditional_on || null,
        conditional_values: q.conditional_values.length > 0 ? q.conditional_values : null,
      })),
    });
  };

  const orgsQueryEt = useQuery({
    queryKey: ["orgs-for-links"],
    queryFn: async () => listOf<{ id: string; slug: string }>(await get("/orgs")),
  });
  const orgMapEt: OrgSlugMap = Object.fromEntries((orgsQueryEt.data ?? []).map((o) => [String(o.id), String(o.slug)]));
  const bookingUrl =
    !isNew && user?.public_slug && slug
      ? `${window.location.origin}/book/${etOrgSlug({ org_id: (existing.data as { org_id?: string } | null)?.org_id }, orgMapEt)}/${user.public_slug}/${slug}`
      : null;

  if (!isNew && existing.isLoading) return <Spinner />;

  return (
    <form onSubmit={onSubmit} className="max-w-3xl space-y-5">
      <PageHeader
        title={isNew ? t("dashboard.newTitle") : t("dashboard.editTitle")}
        actions={
          <>
            <Link to="/dashboard/event-types" className="inline-flex">
              <Button type="button" variant="ghost" size="sm">{t("dashboard.backToList")}</Button>
            </Link>
            {bookingUrl && (
              <a href={bookingUrl} target="_blank" rel="noreferrer" className="inline-flex">
                <Button type="button" variant="outline" size="sm"><ExternalLink className="h-4 w-4" />{t("dashboard.previewLink")}</Button>
              </a>
            )}
            <Button type="submit" size="sm" loading={save.isPending}>{t("common.save")}</Button>
          </>
        }
      />

      <Card>
        <CardContent className="grid gap-4 pt-5 sm:grid-cols-2">
          <Field label={t("dashboard.nameLabel")} required error={nameError ?? undefined}>
            <Input value={name} onChange={(e) => updateName(e.target.value)} />
          </Field>
          <Field label={t("dashboard.slugLabel")} hint={t("dashboard.slugHint")}>
            <Input value={slug} onChange={(e) => { setSlug(slugify(e.target.value)); setSlugTouched(true); }} />
          </Field>
          <div className="sm:col-span-2">
            <Field label={t("dashboard.descriptionLabel")}>
              <Textarea value={description} onChange={(e) => setDescription(e.target.value)} />
            </Field>
          </div>
          <Field label={t("dashboard.durationLabel")}>
            <Input type="number" min={5} value={duration} onChange={(e) => setDuration(e.target.value)} />
          </Field>
          <Field label={t("dashboard.durationOptionsLabel")} hint={t("dashboard.durationOptionsHint")}>
            <Input value={durationOptionsText} onChange={(e) => setDurationOptionsText(e.target.value)} placeholder="15, 30, 60" />
          </Field>
          <Field label={t("dashboard.locationTypeLabel")}>
            <Select value={locationType} onChange={(e) => setLocationType(e.target.value)}>
              <option value="video">{t("dashboard.locVideo")}</option>
              <option value="in_person">{t("dashboard.locInPerson")}</option>
              <option value="phone">{t("dashboard.locPhone")}</option>
              <option value="custom">{t("dashboard.locCustom")}</option>
            </Select>
          </Field>
          <Field label={t("dashboard.locationValueLabel")}>
            <Input value={locationValue} onChange={(e) => setLocationValue(e.target.value)} placeholder="https://meet.example.com/…" />
          </Field>
          <div className="sm:col-span-2">
            <Field label={t("dashboard.colorLabel")}>
              <div className="flex flex-wrap gap-1.5">
                {COLOR_PRESETS.map((c) => (
                  <button
                    key={c}
                    type="button"
                    aria-label={c}
                    onClick={() => setColor(c)}
                    className={cn(
                      "h-6 w-6 rounded-full border-2 transition-transform",
                      color === c ? "scale-110 border-foreground" : "border-transparent",
                    )}
                    style={{ backgroundColor: c }}
                  />
                ))}
              </div>
            </Field>
          </div>
          <Field label={t("dashboard.visibilityLabel")}>
            <Select value={visibility} onChange={(e) => setVisibility(e.target.value)}>
              <option value="public">{t("dashboard.visibilityPublic")}</option>
              <option value="unlisted">{t("dashboard.visibilityUnlisted")}</option>
              <option value="private">{t("dashboard.visibilityPrivate")}</option>
            </Select>
          </Field>
          <div className="grid grid-cols-2 gap-3">
            <Field label={t("dashboard.bufferBefore")}>
              <Input type="number" min={0} value={bufferBefore} onChange={(e) => setBufferBefore(e.target.value)} />
            </Field>
            <Field label={t("dashboard.bufferAfter")}>
              <Input type="number" min={0} value={bufferAfter} onChange={(e) => setBufferAfter(e.target.value)} />
            </Field>
            <Field label={t("dashboard.minNoticeLabel")}>
              <Input type="number" min={0} value={minNotice} onChange={(e) => setMinNotice(e.target.value)} />
            </Field>
            <Field label={t("dashboard.horizonLabel")}>
              <Input type="number" min={1} value={horizon} onChange={(e) => setHorizon(e.target.value)} />
            </Field>
            <Field label={t("dashboard.capacityLabel")}>
              <Input type="number" min={1} value={capacity} onChange={(e) => setCapacity(e.target.value)} />
            </Field>
            <div className="flex items-end pb-1">
              <label className="flex items-center gap-2 text-sm">
                <Switch checked={requiresApproval} onChange={setRequiresApproval} />
                {t("dashboard.requiresApprovalLabel")}
              </label>
            </div>
          </div>
        </CardContent>
      </Card>

      {/* questions builder */}
      <Card>
        <CardHeader className="flex-row items-center justify-between space-y-0">
          <CardTitle className="text-sm">{t("dashboard.questionsLabel")}</CardTitle>
          <Button type="button" size="sm" variant="outline" onClick={addQuestion}>
            <Plus className="h-4 w-4" />{t("dashboard.addQuestion")}
          </Button>
        </CardHeader>
        <CardContent className="space-y-3">
          {questions.length === 0 && (
            <p className="py-2 text-center text-sm text-muted-foreground">{t("common.none")}</p>
          )}
          {questions.map((q, i) => {
            const hasOptions = q.type === "select" || q.type === "multi_select";
            const earlier = questions.slice(0, i).filter((prev) => prev.label.trim().length > 0);
            return (
              <div key={q.key} className="space-y-3 rounded-md border p-3">
                <div className="flex items-center justify-between">
                  <span className="text-2xs font-semibold text-muted-foreground">#{i + 1}</span>
                  <div className="flex items-center gap-1">
                    <Button type="button" variant="ghost" size="icon" aria-label={t("dashboard.moveUp")} disabled={i === 0} onClick={() => moveQuestion(i, -1)}>
                      <ArrowUp className="h-3.5 w-3.5" />
                    </Button>
                    <Button type="button" variant="ghost" size="icon" aria-label={t("dashboard.moveDown")} disabled={i === questions.length - 1} onClick={() => moveQuestion(i, 1)}>
                      <ArrowDown className="h-3.5 w-3.5" />
                    </Button>
                    <Button type="button" variant="ghost" size="icon" aria-label={t("dashboard.removeQuestion")} onClick={() => setQuestions((qs) => qs.filter((x) => x.key !== q.key))}>
                      <X className="h-3.5 w-3.5" />
                    </Button>
                  </div>
                </div>
                <div className="grid gap-3 sm:grid-cols-2">
                  <Field label={t("dashboard.questionLabelField")}>
                    <Input value={q.label} onChange={(e) => updateQuestion(q.key, { label: e.target.value })} />
                  </Field>
                  <Field label={t("dashboard.questionTypeField")}>
                    <Select value={q.type} onChange={(e) => updateQuestion(q.key, { type: e.target.value })}>
                      {QUESTION_TYPES.map((type) => {
                        const labelKey: Record<string, string> = {
                          short_text: "dashboard.qTypeShort",
                          long_text: "dashboard.qTypeLong",
                          number: "dashboard.qTypeNumber",
                          select: "dashboard.qTypeSelect",
                          multi_select: "dashboard.qTypeMultiSelect",
                          email: "dashboard.qTypeEmail",
                          phone: "dashboard.qTypePhone",
                          date: "dashboard.qTypeDate",
                        };
                        return <option key={type} value={type}>{t(labelKey[type] ?? "dashboard.qTypeShort")}</option>;
                      })}
                    </Select>
                  </Field>
                </div>
                {hasOptions && (
                  <Field label={t("dashboard.questionOptionsField")} hint={t("dashboard.questionOptionsHint")}>
                    <Textarea
                      value={q.options.join("\n")}
                      onChange={(e) =>
                        updateQuestion(q.key, {
                          options: e.target.value.split(/\r?\n|,/).map((s) => s.trim()).filter(Boolean),
                        })
                      }
                    />
                  </Field>
                )}
                <label className="flex items-center gap-2 text-sm">
                  <Checkbox checked={q.required} onChange={(e) => updateQuestion(q.key, { required: e.target.checked })} />
                  {t("dashboard.questionRequiredField")}
                </label>
                <div className="grid gap-3 sm:grid-cols-2">
                  <Field label={t("dashboard.conditionalOnField")}>
                    <Select value={q.conditional_on} onChange={(e) => updateQuestion(q.key, { conditional_on: e.target.value })}>
                      <option value="">{t("dashboard.noCondition")}</option>
                      {earlier.map((prev) => (
                        <option key={prev.key} value={prev.id ?? prev.key}>{prev.label}</option>
                      ))}
                    </Select>
                  </Field>
                  {q.conditional_on && (
                    <Field label={t("dashboard.conditionalValuesField")}>
                      <Input
                        value={q.conditional_values.join(", ")}
                        onChange={(e) =>
                          updateQuestion(q.key, {
                            conditional_values: e.target.value.split(",").map((s) => s.trim()).filter(Boolean),
                          })
                        }
                      />
                    </Field>
                  )}
                </div>
              </div>
            );
          })}
        </CardContent>
      </Card>
    </form>
  );
}

/* ===================== availability ===================== */

function defaultRules(): DayRule[] {
  const rules: DayRule[] = [];
  for (let day = 0; day < 7; day++) {
    rules.push({
      day,
      enabled: day < 5,
      intervals: day < 5 ? [{ start: "09:00", end: "17:00" }] : [],
    });
  }
  return rules;
}

/** Keep exactly what the API returned: rules are keyed by `day`, not by
 *  array position, so any count round-trips. Days the API omitted render as
 *  disabled defaults instead of silently replacing saved data. */
function normalizeRules(rules: DayRule[] | null | undefined): DayRule[] {
  const byDay = new Map<number, DayRule>();
  for (const r of rules ?? []) byDay.set(r.day, r);
  const out: DayRule[] = [];
  for (let day = 0; day < 7; day++) {
    out.push(byDay.get(day) ?? { day, enabled: false, intervals: [] });
  }
  for (const r of rules ?? []) {
    if (r.day < 0 || r.day > 6) out.push(r); // preserve unexpected entries
  }
  return out;
}

const DAY_LABEL_KEYS = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"];

/** Weekly rules editor shared by schedules and resources. */
function WeeklyRulesEditor({ rules, onChange }: {
  rules: DayRule[];
  onChange: (rules: DayRule[]) => void;
}) {
  const { t } = useTranslation();
  const setDay = (day: number, next: DayRule) => {
    onChange(rules.map((r) => (r.day === day ? next : r)));
  };
  return (
    <div className="space-y-2">
      {DAY_LABEL_KEYS.map((key, idx) => {
        const rule = rules[idx] ?? { day: idx, enabled: false, intervals: [] };
        return (
          <div key={key} className={cn("rounded-md border p-2", !rule.enabled && "opacity-60")}>
            <div className="flex items-center gap-3">
              <Switch checked={rule.enabled} onChange={(v) => setDay(rule.day, { ...rule, enabled: v, intervals: v && rule.intervals.length === 0 ? [{ start: "09:00", end: "17:00" }] : rule.intervals })} />
              <span className="w-24 text-sm">{t(`dashboard.${key}`)}</span>
              <div className="flex flex-1 flex-wrap items-center gap-2">
                {rule.enabled ? (
                  <>
                    {rule.intervals.map((iv, ivIdx) => (
                      <div key={ivIdx} className="flex items-center gap-1">
                        <Input
                          type="time"
                          className="h-8 w-[6.5rem]"
                          value={iv.start}
                          onChange={(e) =>
                            setDay(rule.day, {
                              ...rule,
                              intervals: rule.intervals.map((x, i) => (i === ivIdx ? { ...x, start: e.target.value } : x)),
                            })
                          }
                        />
                        <span className="text-xs text-muted-foreground">–</span>
                        <Input
                          type="time"
                          className="h-8 w-[6.5rem]"
                          value={iv.end}
                          onChange={(e) =>
                            setDay(rule.day, {
                              ...rule,
                              intervals: rule.intervals.map((x, i) => (i === ivIdx ? { ...x, end: e.target.value } : x)),
                            })
                          }
                        />
                        <button
                          type="button"
                          aria-label={t("common.delete")}
                          className="rounded p-1 text-muted-foreground hover:bg-accent hover:text-destructive"
                          onClick={() => setDay(rule.day, { ...rule, intervals: rule.intervals.filter((_, i) => i !== ivIdx) })}
                        >
                          <X className="h-3.5 w-3.5" />
                        </button>
                      </div>
                    ))}
                    <Button
                      type="button"
                      variant="ghost"
                      size="sm"
                      onClick={() => setDay(rule.day, { ...rule, intervals: [...rule.intervals, { start: "09:00", end: "17:00" }] })}
                    >
                      <Plus className="h-3.5 w-3.5" />{t("dashboard.addInterval")}
                    </Button>
                  </>
                ) : (
                  <span className="text-xs text-muted-foreground">—</span>
                )}
              </div>
            </div>
          </div>
        );
      })}
    </div>
  );
}

function TimezoneSelect({ value, onChange, id }: { value: string; onChange: (v: string) => void; id?: string }) {
  const zones = React.useMemo(() => timezoneList(), []);
  return (
    <Select id={id} value={value} onChange={(e) => onChange(e.target.value)}>
      {zones.map((z) => (
        <option key={z} value={z}>{z}</option>
      ))}
    </Select>
  );
}

/** Event types are addressed publicly as /book/<org-slug>/<user-slug>/<event-slug>.
 *  orgSlugMap resolves org ids (event_types.org_id) to slugs once per page. */
type OrgSlugMap = Record<string, string>;
function etOrgSlug(et: { org_id?: string | null }, map: OrgSlugMap): string {
  return (et.org_id && map[String(et.org_id)]) || "";
}

export function AvailabilityPage() {
  const { t } = useTranslation();
  const qc = useQueryClient();
  const apiToast = useApiToast();
  const [selectedId, setSelectedId] = React.useState<string | null>(null);
  const [draft, setDraft] = React.useState<Schedule | null>(null);
  const [blockFrom, setBlockFrom] = React.useState("");
  const [blockTo, setBlockTo] = React.useState("");
  const [blockReason, setBlockReason] = React.useState("");
  const [overrideDate, setOverrideDate] = React.useState("");
  const [overrideStart, setOverrideStart] = React.useState("09:00");
  const [overrideEnd, setOverrideEnd] = React.useState("17:00");

  const schedules = useQuery({
    queryKey: ["availability"],
    queryFn: async () => listOf<Schedule>(await get<Schedule[] | { items?: Schedule[] }>("/availability")),
  });
  useUnauthorizedGuard(schedules.error);

  const current = schedules.data?.find((s) => s.id === selectedId) ?? schedules.data?.[0] ?? null;

  React.useEffect(() => {
    if (!current) {
      setDraft(null);
      return;
    }
    setDraft({
      ...current,
      rules: normalizeRules(current.rules),
      overrides: current.overrides ?? [],
      blocked_ranges: current.blocked_ranges ?? [],
    });
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [current?.id, schedules.data]);

  const save = useMutation({
    mutationFn: (s: Schedule) =>
      patch(`/availability/${s.id}`, {
        name: s.name,
        timezone: s.timezone,
        is_default: s.is_default,
        rules: s.rules,
        overrides: s.overrides,
        blocked_ranges: s.blocked_ranges,
      }),
    onSuccess: () => {
      toast.success(t("dashboard.availSavedToast"));
      void qc.invalidateQueries({ queryKey: ["availability"] });
    },
    onError: (err) => apiToast(err),
  });

  const createSchedule = useMutation({
    mutationFn: () => post<{ id?: string }>("/availability", { name: "Schedule", rules: defaultRules() }),
    onSuccess: (resp) => {
      toast.success(t("dashboard.availSavedToast"));
      void qc.invalidateQueries({ queryKey: ["availability"] });
      if (resp?.id) setSelectedId(resp.id);
    },
    onError: (err) => apiToast(err),
  });

  const addBlocked = (reason?: string) => {
    if (!draft || !blockFrom || !blockTo) return;
    setDraft({
      ...draft,
      blocked_ranges: [...(draft.blocked_ranges ?? []), { start_date: blockFrom, end_date: blockTo, reason: reason ?? (blockReason || null) }],
    });
    setBlockFrom("");
    setBlockTo("");
    setBlockReason("");
  };

  if (schedules.isLoading) {
    return (
      <div>
        <PageHeader title={t("dashboard.availabilityTitle")} />
        <Skeleton className="h-96" />
      </div>
    );
  }

  return (
    <div>
      <PageHeader
        title={t("dashboard.availabilityTitle")}
        actions={
          <Button size="sm" variant="outline" loading={createSchedule.isPending} onClick={() => createSchedule.mutate()}>
            <Plus className="h-4 w-4" />{t("dashboard.addSchedule")}
          </Button>
        }
      />

      {!draft ? (
        <EmptyState icon={<Clock className="h-8 w-8" />} title={t("dashboard.emptyEventTypes")} description={t("dashboard.customersEmptyDesc")} />
      ) : (
        <div className="space-y-4">
          <Card>
            <CardContent className="grid gap-4 pt-5 sm:grid-cols-3">
              <Field label={t("dashboard.schedulesLabel")}>
                <Select value={draft.id} onChange={(e) => setSelectedId(e.target.value)}>
                  {(schedules.data ?? []).map((s) => (
                    <option key={s.id} value={s.id}>
                      {s.name}{s.is_default ? ` · ${t("dashboard.defaultBadge")}` : ""}
                    </option>
                  ))}
                </Select>
              </Field>
              <Field label={t("dashboard.scheduleNameLabel")}>
                <Input value={draft.name} onChange={(e) => setDraft({ ...draft, name: e.target.value })} />
              </Field>
              <Field label={t("common.timezone")}>
                <TimezoneSelect value={draft.timezone || "UTC"} onChange={(v) => setDraft({ ...draft, timezone: v })} />
              </Field>
              <div className="flex items-center gap-2 sm:col-span-3">
                {!draft.is_default && (
                  <Button size="sm" variant="outline" onClick={() => setDraft({ ...draft, is_default: true })}>
                    {t("dashboard.setDefault")}
                  </Button>
                )}
                {draft.is_default && <Badge variant="success">{t("dashboard.defaultBadge")}</Badge>}
                <Button size="sm" className="ml-auto" loading={save.isPending} onClick={() => save.mutate(draft)}>
                  {t("common.save")}
                </Button>
              </div>
            </CardContent>
          </Card>

          <Card>
            <CardHeader><CardTitle className="text-sm">{t("dashboard.weeklyHours")}</CardTitle></CardHeader>
            <CardContent>
              <WeeklyRulesEditor rules={draft.rules ?? defaultRules()} onChange={(rules) => setDraft({ ...draft, rules })} />
            </CardContent>
          </Card>

          <div className="grid gap-4 lg:grid-cols-2">
            <Card>
              <CardHeader><CardTitle className="text-sm">{t("dashboard.overridesLabel")}</CardTitle></CardHeader>
              <CardContent className="space-y-3">
                {(draft.overrides ?? []).length === 0 && (
                  <p className="text-sm text-muted-foreground">{t("common.none")}</p>
                )}
                <ul className="divide-y rounded-md border">
                  {(draft.overrides ?? []).map((o, i) => (
                    <li key={`${o.date}-${i}`} className="flex items-center justify-between px-2 py-1.5 text-sm">
                      <span>{o.date} · {o.start}–{o.end}</span>
                      <button
                        type="button"
                        aria-label={t("common.delete")}
                        className="rounded p-1 text-muted-foreground hover:bg-accent hover:text-destructive"
                        onClick={() => setDraft({ ...draft, overrides: (draft.overrides ?? []).filter((_, j) => j !== i) })}
                      >
                        <X className="h-3.5 w-3.5" />
                      </button>
                    </li>
                  ))}
                </ul>
                <div className="grid grid-cols-4 items-end gap-2">
                  <Field label={t("dashboard.overrideDateLabel")}>
                    <Input type="date" value={overrideDate} onChange={(e) => setOverrideDate(e.target.value)} />
                  </Field>
                  <Field label={t("common.from")}>
                    <Input type="time" value={overrideStart} onChange={(e) => setOverrideStart(e.target.value)} />
                  </Field>
                  <Field label={t("common.to")}>
                    <Input type="time" value={overrideEnd} onChange={(e) => setOverrideEnd(e.target.value)} />
                  </Field>
                  <Button
                    size="sm"
                    variant="outline"
                    disabled={!overrideDate}
                    onClick={() => setDraft({ ...draft, overrides: [...(draft.overrides ?? []), { date: overrideDate, start: overrideStart, end: overrideEnd }] })}
                  >
                    <Plus className="h-4 w-4" />
                  </Button>
                </div>
              </CardContent>
            </Card>

            <Card>
              <CardHeader><CardTitle className="text-sm">{t("dashboard.blockedLabel")}</CardTitle></CardHeader>
              <CardContent className="space-y-3">
                {(draft.blocked_ranges ?? []).length === 0 && (
                  <p className="text-sm text-muted-foreground">{t("common.none")}</p>
                )}
                <ul className="divide-y rounded-md border">
                  {(draft.blocked_ranges ?? []).map((b, i) => (
                    <li key={`${b.start_date}-${i}`} className="flex items-center justify-between px-2 py-1.5 text-sm">
                      <span>
                        {b.start_date} → {b.end_date}
                        {b.reason && <Badge variant="warning" className="ml-2">{b.reason}</Badge>}
                      </span>
                      <button
                        type="button"
                        aria-label={t("common.delete")}
                        className="rounded p-1 text-muted-foreground hover:bg-accent hover:text-destructive"
                        onClick={() => setDraft({ ...draft, blocked_ranges: (draft.blocked_ranges ?? []).filter((_, j) => j !== i) })}
                      >
                        <X className="h-3.5 w-3.5" />
                      </button>
                    </li>
                  ))}
                </ul>
                <div className="grid grid-cols-2 gap-2">
                  <Field label={t("dashboard.blockedFromLabel")}>
                    <Input type="date" value={blockFrom} onChange={(e) => setBlockFrom(e.target.value)} />
                  </Field>
                  <Field label={t("dashboard.blockedToLabel")}>
                    <Input type="date" value={blockTo} onChange={(e) => setBlockTo(e.target.value)} />
                  </Field>
                </div>
                <Field label={t("dashboard.blockedReasonLabel")}>
                  <Input value={blockReason} onChange={(e) => setBlockReason(e.target.value)} />
                </Field>
                <div className="flex gap-2">
                  <Button size="sm" variant="outline" disabled={!blockFrom || !blockTo} onClick={() => addBlocked()}>
                    <Plus className="h-4 w-4" />{t("dashboard.addBlocked")}
                  </Button>
                  <Button size="sm" variant="secondary" disabled={!blockFrom || !blockTo} onClick={() => addBlocked("OOO")}>
                    {t("dashboard.oooButton")}
                  </Button>
                </div>
              </CardContent>
            </Card>
          </div>
        </div>
      )}
    </div>
  );
}

/* ===================== customers ===================== */

export function CustomersPage() {
  const { t } = useTranslation();
  const [qInput, setQInput] = React.useState("");
  const [q, setQ] = React.useState("");
  const [page, setPage] = React.useState(1);
  const [selected, setSelected] = React.useState<Customer | null>(null);

  React.useEffect(() => {
    const id = window.setTimeout(() => setQ((prev) => (prev === qInput ? prev : qInput)), 300);
    return () => window.clearTimeout(id);
  }, [qInput]);

  const customers = useQuery({
    queryKey: ["customers", { q, page }],
    queryFn: () => get<Page<Customer>>("/customers", { q: q || undefined, page, page_size: 20 }),
  });
  useUnauthorizedGuard(customers.error);

  const history = useQuery({
    queryKey: ["customer-history", selected?.email],
    queryFn: async () =>
      listOf<CustomerBooking>(await get<{ items?: CustomerBooking[] }>(`/customers/${encodeURIComponent(selected?.email ?? "")}`)),
    enabled: Boolean(selected),
  });
  useUnauthorizedGuard(history.error);

  return (
    <div>
      <PageHeader
        title={t("dashboard.customersTitle")}
        actions={
          <Input
            type="search"
            className="w-56"
            placeholder={t("dashboard.searchCustomers")}
            value={qInput}
            onChange={(e) => { setQInput(e.target.value); setPage(1); }}
          />
        }
      />

      <DataTable<Customer>
        columns={[
          { key: "email", header: t("common.email"), render: (c) => <span className="text-sm font-medium">{c.email}</span> },
          { key: "name", header: t("common.name"), render: (c) => <span className="text-sm">{c.name || "—"}</span> },
          { key: "bookings", header: t("dashboard.colBookingsCount"), render: (c) => <span className="tabular-nums">{c.bookings_count ?? 0}</span> },
          { key: "noshows", header: t("dashboard.colNoShows"), render: (c) => <span className="tabular-nums">{c.no_shows ?? 0}</span> },
          { key: "last", header: t("dashboard.colLastBooking"), render: (c) => <span className="text-sm text-muted-foreground">{c.last_booking_at ? formatDateTime(c.last_booking_at) : "—"}</span> },
        ]}
        rows={customers.data?.items}
        loading={customers.isLoading}
        rowKey={(c) => c.email}
        onRowClick={(c) => setSelected(c)}
        page={customers.data?.page}
        pages={customers.data?.pages}
        total={customers.data?.total}
        onPageChange={setPage}
        empty={<EmptyState icon={<Users className="h-8 w-8" />} title={t("dashboard.customersEmpty")} description={t("dashboard.customersEmptyDesc")} />}
      />

      <SidePanel open={Boolean(selected)} onClose={() => setSelected(null)} title={t("dashboard.histTitle", { email: selected?.email ?? "" })}>
        {history.isLoading ? (
          <Spinner />
        ) : (history.data ?? []).length === 0 ? (
          <EmptyState icon={<Clock className="h-8 w-8" />} title={t("dashboard.histEmpty")} />
        ) : (
          <ul className="space-y-2">
            {(history.data ?? []).map((b) => (
              <li key={b.id} className="flex items-center justify-between gap-2 rounded-md border p-2">
                <div className="min-w-0">
                  <div className="truncate text-sm font-medium">{b.event_type_name || "—"}</div>
                  <div className="text-xs text-muted-foreground">{formatDateTime(b.starts_at)}</div>
                </div>
                <StatusBadge status={b.status} />
              </li>
            ))}
          </ul>
        )}
      </SidePanel>
    </div>
  );
}

/* ===================== teams ===================== */

export function TeamsPage() {
  const { t } = useTranslation();
  const [orgSlug, setOrgSlug] = React.useState("");
  const [selectedTeam, setSelectedTeam] = React.useState<TeamRecord | null>(null);

  const orgs = useQuery({
    queryKey: ["orgs"],
    queryFn: async () => listOf<OrgSummary>(await get<OrgSummary[] | { items?: OrgSummary[] }>("/orgs")),
  });
  useUnauthorizedGuard(orgs.error);

  React.useEffect(() => {
    if (!orgSlug && orgs.data && orgs.data.length > 0) setOrgSlug(orgs.data[0].slug);
  }, [orgs.data, orgSlug]);

  const teams = useQuery({
    queryKey: ["org-teams", orgSlug],
    queryFn: async () => listOf<TeamRecord>(await get<TeamRecord[] | { items?: TeamRecord[] }>(`/orgs/${orgSlug}/teams`)),
    enabled: Boolean(orgSlug),
  });
  useUnauthorizedGuard(teams.error);

  const analytics = useQuery({
    queryKey: ["org-analytics", orgSlug],
    queryFn: () => get<OrgTeamAnalytics>(`/analytics/org/${orgSlug}`, { range: "30d" }),
    enabled: Boolean(orgSlug),
  });

  const teamBookings = useQuery({
    queryKey: ["team-calendar", orgSlug, selectedTeam?.id],
    queryFn: () =>
      get<CalendarResponse>("/calendar", { org_slug: orgSlug, team_slug: selectedTeam?.id, month: monthParam(new Date()) }),
    enabled: Boolean(orgSlug && selectedTeam),
  });

  const performance = analytics.data?.team_performance ?? [];
  const maxPerf = Math.max(1, ...performance.map((p) => p.bookings ?? 0));

  return (
    <div>
      <PageHeader
        title={t("dashboard.teamsTitle")}
        actions={
          <Select className="w-56" value={orgSlug} onChange={(e) => setOrgSlug(e.target.value)} aria-label={t("dashboard.selectOrgLabel")}>
            <option value="">{t("dashboard.selectOrgLabel")}</option>
            {(orgs.data ?? []).map((o) => (
              <option key={o.id} value={o.slug}>{o.name}</option>
            ))}
          </Select>
        }
      />

      {teams.isLoading && orgSlug ? (
        <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-3">
          {Array.from({ length: 3 }).map((_, i) => <Skeleton key={i} className="h-32" />)}
        </div>
      ) : (teams.data ?? []).length === 0 ? (
        <EmptyState icon={<Users className="h-8 w-8" />} title={t("dashboard.teamsEmpty")} />
      ) : (
        <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-3">
          {(teams.data ?? []).map((team) => (
            <Card key={team.id} className="cursor-pointer hover:border-primary/40" onClick={() => setSelectedTeam(team)}>
              <CardHeader className="pb-2">
                <div className="flex items-center gap-2">
                  <span
                    className="h-3 w-3 shrink-0 rounded-full"
                    style={{ backgroundColor: team.color && /^#[0-9a-fA-F]{6}$/.test(team.color) ? team.color : "hsl(var(--primary))" }}
                  />
                  <CardTitle className="truncate text-sm">{team.name}</CardTitle>
                </div>
                {team.description && <CardDescription className="line-clamp-2">{team.description}</CardDescription>}
              </CardHeader>
              <CardContent className="flex flex-wrap items-center gap-2 text-xs text-muted-foreground">
                <Badge variant="secondary">{t("dashboard.memberCount", { n: team.member_count ?? (team.members?.length ?? 0) })}</Badge>
                {team.manager_name && <span>{t("dashboard.managerLabel")}: {team.manager_name}</span>}
              </CardContent>
            </Card>
          ))}
        </div>
      )}

      <SidePanel open={Boolean(selectedTeam)} onClose={() => setSelectedTeam(null)} title={selectedTeam?.name ?? ""}>
        {selectedTeam && (
          <div className="space-y-5">
            <div>
              <Label>{t("dashboard.membersLabel")}</Label>
              <ul className="mt-1 divide-y rounded-md border">
                {(selectedTeam.members ?? []).map((m) => (
                  <li key={m.user_id} className="flex items-center gap-2 px-2 py-1.5 text-sm">
                    <Avatar name={m.full_name || m.email} size={22} />
                    <span className="min-w-0 truncate">{m.full_name || m.email}</span>
                  </li>
                ))}
                {(selectedTeam.members ?? []).length === 0 && (
                  <li className="px-2 py-2 text-sm text-muted-foreground">{t("common.none")}</li>
                )}
              </ul>
            </div>

            <div>
              <Label>{t("dashboard.roundRobinLabel")}</Label>
              <div className="mt-2 space-y-2">
                {performance.map((p) => (
                  <div key={p.team_id}>
                    <div className="mb-1 flex justify-between text-xs">
                      <span className="truncate">{p.team_name || p.team_id}</span>
                      <span className="tabular-nums">{t("dashboard.bookingsCount", { n: p.bookings ?? 0 })}</span>
                    </div>
                    <div className="h-2 rounded-full bg-muted">
                      <div className="h-2 rounded-full bg-primary" style={{ width: `${Math.round(((p.bookings ?? 0) / maxPerf) * 100)}%` }} />
                    </div>
                  </div>
                ))}
                {performance.length === 0 && <p className="text-sm text-muted-foreground">{t("common.none")}</p>}
              </div>
            </div>

            <div>
              <Label>{t("dashboard.teamBookingsLabel")}</Label>
              <div className="mt-2">
                {teamBookings.isLoading ? (
                  <Spinner />
                ) : (
                  <CalendarDayList bookings={teamBookings.data?.bookings ?? []} emptyText={t("dashboard.noTeamBookings")} />
                )}
              </div>
            </div>

            <Link to={`/org/${orgSlug}/teams`} className="inline-flex">
              <Button size="sm" variant="outline">{t("dashboard.openInOrg")}</Button>
            </Link>
          </div>
        )}
      </SidePanel>
    </div>
  );
}

/* ===================== resources ===================== */

function resourceIcon(type: string) {
  switch (type) {
    case "room": return <MapPin className="h-4 w-4" />;
    case "desk": return <Monitor className="h-4 w-4" />;
    case "equipment": return <Wrench className="h-4 w-4" />;
    case "vehicle": return <Car className="h-4 w-4" />;
    default: return <Box className="h-4 w-4" />;
  }
}

function resourceTypeLabel(type: string, t: (k: string) => string): string {
  switch (type) {
    case "room": return t("dashboard.typeRoom");
    case "desk": return t("dashboard.typeDesk");
    case "equipment": return t("dashboard.typeEquipment");
    case "vehicle": return t("dashboard.typeVehicle");
    default: return t("dashboard.typeOther");
  }
}

export function ResourcesPage() {
  const { t } = useTranslation();
  const qc = useQueryClient();
  const apiToast = useApiToast();
  const [createOpen, setCreateOpen] = React.useState(false);
  const [newRes, setNewRes] = React.useState({ name: "", type: "room", capacity: "1", timezone: "UTC" });
  const [selected, setSelected] = React.useState<ResourceRecord | null>(null);
  const [draftRules, setDraftRules] = React.useState<DayRule[]>(defaultRules());
  const [pendingDelete, setPendingDelete] = React.useState<ResourceRecord | null>(null);

  const resources = useQuery({
    queryKey: ["resources"],
    queryFn: async () => listOf<ResourceRecord>(await get<ResourceRecord[] | { items?: ResourceRecord[] }>("/resources")),
  });
  useUnauthorizedGuard(resources.error);

  React.useEffect(() => {
    if (selected) setDraftRules(selected.rules && selected.rules.length === 7 ? selected.rules : defaultRules());
  }, [selected]);

  const reservations = useQuery({
    queryKey: ["resource-reservations", selected?.id],
    queryFn: async () =>
      listOf<ResourceReservation>(await get<ResourceReservation[] | { items?: ResourceReservation[] }>(`/resources/${selected?.id}/reservations`)),
    enabled: Boolean(selected),
  });

  const create = useMutation({
    mutationFn: () =>
      post("/resources", {
        name: newRes.name,
        type: newRes.type,
        capacity: Number.parseInt(newRes.capacity, 10) || 1,
        timezone: newRes.timezone,
        rules: defaultRules(),
      }),
    onSuccess: () => {
      toast.success(t("dashboard.resCreatedToast"));
      setCreateOpen(false);
      setNewRes({ name: "", type: "room", capacity: "1", timezone: "UTC" });
      void qc.invalidateQueries({ queryKey: ["resources"] });
    },
    onError: (err) => apiToast(err),
  });

  const update = useMutation({
    mutationFn: ({ id, body }: { id: string; body: Record<string, unknown> }) => patch(`/resources/${id}`, body),
    onSuccess: () => {
      toast.success(t("dashboard.resSavedToast"));
      void qc.invalidateQueries({ queryKey: ["resources"] });
    },
    onError: (err) => apiToast(err),
  });

  const remove = useMutation({
    mutationFn: (id: string) => del(`/resources/${id}`),
    onSuccess: () => {
      toast.success(t("dashboard.resDeletedToast"));
      setSelected(null);
      void qc.invalidateQueries({ queryKey: ["resources"] });
    },
    onError: (err) => apiToast(err),
  });

  return (
    <div>
      <PageHeader
        title={t("dashboard.resourcesTitle")}
        actions={
          <Button size="sm" onClick={() => setCreateOpen(true)}>
            <Plus className="h-4 w-4" />{t("dashboard.newResource")}
          </Button>
        }
      />

      {resources.isLoading ? (
        <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-3">
          {Array.from({ length: 3 }).map((_, i) => <Skeleton key={i} className="h-32" />)}
        </div>
      ) : (resources.data ?? []).length === 0 ? (
        <EmptyState
          icon={<Box className="h-8 w-8" />}
          title={t("dashboard.resourcesEmpty")}
          description={t("dashboard.resourcesEmptyDesc")}
          action={<Button size="sm" onClick={() => setCreateOpen(true)}><Plus className="h-4 w-4" />{t("dashboard.newResource")}</Button>}
        />
      ) : (
        <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-3">
          {(resources.data ?? []).map((r) => (
            <Card key={r.id} className={cn("cursor-pointer hover:border-primary/40", r.is_active === false && "opacity-70")} onClick={() => setSelected(r)}>
              <CardHeader className="pb-2">
                <div className="flex items-center justify-between">
                  <div className="flex min-w-0 items-center gap-2">
                    <span className="text-muted-foreground">{resourceIcon(r.type)}</span>
                    <CardTitle className="truncate text-sm">{r.name}</CardTitle>
                  </div>
                  <Badge variant={r.is_active === false ? "warning" : "success"}>
                    {r.is_active === false ? t("dashboard.disabledBadge") : t("dashboard.activeBadge")}
                  </Badge>
                </div>
              </CardHeader>
              <CardContent className="flex flex-wrap items-center gap-2 text-xs text-muted-foreground">
                <Badge variant="outline">{resourceTypeLabel(r.type, t)}</Badge>
                <span>{t("dashboard.capacityLabel")}: {r.capacity ?? "—"}</span>
              </CardContent>
            </Card>
          ))}
        </div>
      )}

      <Dialog open={createOpen} onClose={() => setCreateOpen(false)}>
        <DialogHeader>
          <DialogTitle>{t("dashboard.newResource")}</DialogTitle>
        </DialogHeader>
        <div className="grid gap-3">
          <Field label={t("dashboard.resNameLabel")} required>
            <Input value={newRes.name} onChange={(e) => setNewRes({ ...newRes, name: e.target.value })} />
          </Field>
          <Field label={t("dashboard.resTypeLabel")}>
            <Select value={newRes.type} onChange={(e) => setNewRes({ ...newRes, type: e.target.value })}>
              {["room", "desk", "equipment", "vehicle", "other"].map((v) => (
                <option key={v} value={v}>{resourceTypeLabel(v, t)}</option>
              ))}
            </Select>
          </Field>
          <Field label={t("dashboard.capacityLabel")}>
            <Input type="number" min={1} value={newRes.capacity} onChange={(e) => setNewRes({ ...newRes, capacity: e.target.value })} />
          </Field>
          <Field label={t("common.timezone")}>
            <TimezoneSelect value={newRes.timezone} onChange={(v) => setNewRes({ ...newRes, timezone: v })} />
          </Field>
        </div>
        <DialogFooter>
          <Button variant="outline" onClick={() => setCreateOpen(false)}>{t("common.cancel")}</Button>
          <Button
            loading={create.isPending}
            disabled={!newRes.name.trim()}
            onClick={() => create.mutate()}
          >
            {t("common.create")}
          </Button>
        </DialogFooter>
      </Dialog>

      <SidePanel open={Boolean(selected)} onClose={() => setSelected(null)} title={selected?.name ?? ""}>
        {selected && (
          <div className="space-y-5">
            <div className="flex flex-wrap gap-2">
              <Button
                size="sm"
                variant="outline"
                loading={update.isPending}
                onClick={() => update.mutate({ id: selected.id, body: { is_active: selected.is_active === false } })}
              >
                {selected.is_active === false ? t("dashboard.enable") : t("dashboard.disable")}
              </Button>
              <Button size="sm" variant="destructive" onClick={() => setPendingDelete(selected)}>
                <Trash2 className="h-3.5 w-3.5" />{t("common.delete")}
              </Button>
            </div>

            <div>
              <Label>{t("dashboard.weeklyRulesLabel")}</Label>
              <div className="mt-2">
                <WeeklyRulesEditor rules={draftRules} onChange={setDraftRules} />
              </div>
              <Button
                size="sm"
                className="mt-3"
                loading={update.isPending}
                onClick={() => update.mutate({ id: selected.id, body: { rules: draftRules } })}
              >
                {t("common.save")}
              </Button>
            </div>

            <div>
              <Label>{t("dashboard.reservationsLabel")}</Label>
              <div className="mt-2">
                {reservations.isLoading ? (
                  <Spinner />
                ) : (reservations.data ?? []).length === 0 ? (
                  <p className="text-sm text-muted-foreground">{t("dashboard.reservationsEmpty")}</p>
                ) : (
                  <ul className="divide-y rounded-md border">
                    {(reservations.data ?? []).map((r) => (
                      <li key={r.id} className="px-2 py-1.5 text-sm">
                        <div className="font-medium">{r.title || "—"}</div>
                        <div className="text-xs text-muted-foreground">
                          {formatDateTime(r.starts_at)}{r.ends_at ? ` – ${formatTime(r.ends_at)}` : ""}
                        </div>
                      </li>
                    ))}
                  </ul>
                )}
              </div>
            </div>
          </div>
        )}
      </SidePanel>

      <ConfirmDialog
        open={pendingDelete !== null}
        onClose={() => setPendingDelete(null)}
        title={t("dashboard.deleteResourceTitle")}
        description={t("dashboard.deleteResourceDesc", { name: pendingDelete?.name ?? "" })}
        confirmLabel={t("common.delete")}
        destructive
        loading={remove.isPending}
        onConfirm={() => {
          if (!pendingDelete) return;
          remove.mutate(pendingDelete.id, { onSuccess: () => setPendingDelete(null) });
        }}
      />
    </div>
  );
}

/* ===================== analytics ===================== */

export function AnalyticsPage() {
  const { t } = useTranslation();
  const apiToast = useApiToast();
  const [range, setRange] = React.useState<7 | 30 | 90>(30);

  const analytics = useQuery({
    queryKey: ["analytics-user", range],
    queryFn: () => {
      const to = new Date();
      const from = new Date();
      from.setDate(to.getDate() - range);
      return get<UserAnalytics>("/analytics/user", { from: isoDate(from), to: isoDate(to) });
    },
  });
  useUnauthorizedGuard(analytics.error);

  const data = React.useMemo(() => normalizeUserAnalytics(analytics.data), [analytics.data]);
  const kpis = data.kpis ?? {};
  const trends = data.trends ?? [];
  const dist = data.event_type_distribution ?? [];
  const retention = data.retention ?? [];
  const heatmap = data.heatmap ?? [];

  const exportJson = () => {
    downloadFile(`analytics-${range}d.json`, JSON.stringify(data, null, 2), "application/json");
    toast.success(t("dashboard.exportReadyToast"));
  };

  const exportCsv = () => {
    const csv = ["date,count", ...trends.map((r) => `${r.date},${r.count}`)].join("\n");
    downloadFile(`analytics-${range}d.csv`, csv, "text/csv");
    toast.success(t("dashboard.exportReadyToast"));
  };

  const heatMax = Math.max(1, ...heatmap.flat());
  const dowFmt = new Intl.DateTimeFormat(undefined, { weekday: "narrow" });
  const dowLabels = Array.from({ length: 7 }, (_, i) => {
    const d = new Date();
    d.setDate(d.getDate() - d.getDay() + i); // Sunday-based row labels
    return dowFmt.format(d);
  });

  return (
    <div>
      <PageHeader
        title={t("dashboard.analyticsTitle")}
        actions={
          <>
            <div className="inline-flex h-9 items-center rounded-md bg-muted p-1 text-muted-foreground">
              {([7, 30, 90] as const).map((r) => (
                <button
                  key={r}
                  type="button"
                  onClick={() => setRange(r)}
                  className={cn("rounded-sm px-3 py-1 text-sm font-medium", range === r && "bg-background text-foreground shadow")}
                >
                  {r === 7 ? t("dashboard.range7") : r === 30 ? t("dashboard.range30") : t("dashboard.range90")}
                </button>
              ))}
            </div>
            <Button variant="outline" size="sm" onClick={exportCsv}><Download className="h-4 w-4" />CSV</Button>
            <Button variant="outline" size="sm" onClick={exportJson}><FileJson className="h-4 w-4" />JSON</Button>
          </>
        }
      />

      {analytics.isLoading ? (
        <div className="space-y-4">
          <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
            {Array.from({ length: 4 }).map((_, i) => <Skeleton key={i} className="h-24" />)}
          </div>
          <Skeleton className="h-72" />
        </div>
      ) : (
        <div className="space-y-4">
          <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
            <KpiCard label={t("dashboard.kpiTotal")} value={kpis.total ?? 0} />
            <KpiCard label={t("dashboard.kpiCompleted")} value={kpis.completed ?? 0} />
            <KpiCard label={t("dashboard.kpiCancelled")} value={kpis.cancelled ?? 0} />
            <KpiCard label={t("dashboard.kpiNoShowRate")} value={`${kpis.no_show_rate ?? 0}%`} />
          </div>

          {trends.length === 0 && heatmap.length === 0 && dist.length === 0 ? (
            <EmptyState icon={<CalendarDays className="h-8 w-8" />} title={t("dashboard.noAnalytics")} />
          ) : (
            <>
              {trends.length > 0 && (
                <Card>
                  <CardHeader><CardTitle className="text-sm">{t("dashboard.trendTitle")}</CardTitle></CardHeader>
                  <CardContent className="h-64">
                    <ResponsiveContainer width="100%" height="100%">
                      <AreaChart data={trends}>
                        <CartesianGrid strokeDasharray="3 3" stroke="hsl(var(--border))" />
                        <XAxis dataKey="date" tick={{ fontSize: 10 }} />
                        <YAxis allowDecimals={false} tick={{ fontSize: 10 }} width={28} />
                        <Tooltip />
                        <Area type="monotone" dataKey="count" stroke="hsl(var(--primary))" fill="hsl(var(--primary))" fillOpacity={0.18} />
                      </AreaChart>
                    </ResponsiveContainer>
                  </CardContent>
                </Card>
              )}

              {heatmap.length > 0 && (
                <Card>
                  <CardHeader><CardTitle className="text-sm">{t("dashboard.heatmapTitle")}</CardTitle></CardHeader>
                  <CardContent>
                    <div className="overflow-x-auto">
                      <div className="min-w-[640px]">
                        <div className="flex">
                          <div className="w-6" />
                          {Array.from({ length: 24 }, (_, h) => (
                            <div key={h} className="flex-1 text-center text-2xs text-muted-foreground">{h % 3 === 0 ? h : ""}</div>
                          ))}
                        </div>
                        {heatmap.map((row, dow) => (
                          <div key={dow} className="mt-0.5 flex items-center">
                            <div className="w-6 text-center text-2xs text-muted-foreground">{dowLabels[dow]}</div>
                            {row.map((count, hour) => (
                              <div
                                key={hour}
                                className="mx-px h-4 flex-1 rounded-sm"
                                style={{ backgroundColor: `hsl(var(--primary) / ${Math.min(1, Math.max(0.04, count / heatMax))})` }}
                                title={`${dowLabels[dow]} ${String(hour).padStart(2, "0")}:00 — ${count}`}
                              />
                            ))}
                          </div>
                        ))}
                      </div>
                    </div>
                  </CardContent>
                </Card>
              )}

              <div className="grid gap-4 lg:grid-cols-2">
                {dist.length > 0 && (
                  <Card>
                    <CardHeader><CardTitle className="text-sm">{t("dashboard.distTitle")}</CardTitle></CardHeader>
                    <CardContent className="h-56">
                      <ResponsiveContainer width="100%" height="100%">
                        <BarChart data={dist}>
                          <CartesianGrid strokeDasharray="3 3" stroke="hsl(var(--border))" />
                          <XAxis dataKey="name" tick={{ fontSize: 10 }} />
                          <YAxis allowDecimals={false} tick={{ fontSize: 10 }} width={28} />
                          <Tooltip />
                          <Bar dataKey="count" fill="hsl(var(--primary))" radius={[3, 3, 0, 0]} />
                        </BarChart>
                      </ResponsiveContainer>
                    </CardContent>
                  </Card>
                )}

                {retention.length > 0 && (
                  <Card>
                    <CardHeader><CardTitle className="text-sm">{t("dashboard.retentionTitle")}</CardTitle></CardHeader>
                    <CardContent className="h-56">
                      <ResponsiveContainer width="100%" height="100%">
                        <BarChart data={retention} layout="vertical">
                          <CartesianGrid strokeDasharray="3 3" stroke="hsl(var(--border))" />
                          <XAxis type="number" tick={{ fontSize: 10 }} />
                          <YAxis type="category" dataKey="cohort" tick={{ fontSize: 10 }} width={80} />
                          <Tooltip />
                          <Bar dataKey="retained_pct" name={t("dashboard.cohortLabel")} fill="hsl(var(--primary))" radius={[0, 3, 3, 0]} />
                        </BarChart>
                      </ResponsiveContainer>
                    </CardContent>
                  </Card>
                )}
              </div>
            </>
          )}
        </div>
      )}
    </div>
  );
}

/* ===================== settings ===================== */

async function uploadAvatar(file: File): Promise<string> {
  const token = useAuthStore.getState().accessToken;
  const headers: Record<string, string> = {};
  if (token) headers["Authorization"] = `Bearer ${token}`;
  const apiKey = localStorage.getItem("aether.api_key");
  if (apiKey) headers["X-API-Key"] = apiKey;
  const fd = new FormData();
  fd.append("file", file);
  const resp = await fetch("/api/v1/me/avatar", { method: "POST", headers, body: fd });
  const data = (await resp.json().catch(() => undefined)) as { avatar_url?: string } | undefined;
  if (!resp.ok || !data?.avatar_url) {
    throw new ApiError(resp.status, "upload_failed", `Avatar upload failed (${resp.status})`);
  }
  return data.avatar_url;
}

export function SettingsPage() {
  const { t } = useTranslation();
  const qc = useQueryClient();
  const apiToast = useApiToast();
  const navigate = useNavigate();
  const setUser = useAuthStore((s) => s.setUser);
  const user = useAuthStore((s) => s.user);
  const [form, setForm] = React.useState<MeProfile>({});
  const [deleteOpen, setDeleteOpen] = React.useState(false);
  const [deletePassword, setDeletePassword] = React.useState("");
  const [avatarUrl, setAvatarUrl] = React.useState<string | null>(null);
  const avatarInput = React.useRef<HTMLInputElement>(null);

  const me = useQuery({ queryKey: ["me"], queryFn: () => get<MeProfile>("/me") });
  useUnauthorizedGuard(me.error);

  React.useEffect(() => {
    if (me.data) setForm({ ...me.data });
  }, [me.data]);

  const set = (k: keyof MeProfile, v: string) => setForm((f) => ({ ...f, [k]: v }));

  const saveProfile = useMutation({
    mutationFn: () =>
      patch("/me", {
        full_name: form.full_name ?? "",
        display_name: form.display_name ?? "",
        bio: form.bio ?? null,
        job_title: form.job_title ?? null,
        company: form.company ?? null,
        phone: form.phone ?? null,
        contact_email: form.contact_email ?? null,
        timezone: form.timezone ?? "UTC",
        language: form.language ?? "en",
        date_format: form.date_format ?? "mdy",
        time_format: form.time_format ?? "24h",
        week_start: form.week_start ?? 1,
        profile_visibility: form.profile_visibility ?? "public",
      }),
    onSuccess: () => {
      toast.success(t("dashboard.profileSavedToast"));
      void qc.invalidateQueries({ queryKey: ["me"] });
      if (user) {
        setUser({
          ...user,
          full_name: form.full_name ?? user.full_name,
          display_name: form.display_name ?? user.display_name,
          language: form.language ?? user.language,
        });
      }
    },
    onError: (err) => apiToast(err),
  });

  const avatar = useMutation({
    mutationFn: (file: File) => uploadAvatar(file),
    onSuccess: (url) => {
      toast.success(t("dashboard.avatarUpdatedToast"));
      setAvatarUrl(url); // render the URL the backend just returned
      void qc.invalidateQueries({ queryKey: ["me"] });
      if (user) setUser({ ...user, has_avatar: true });
    },
    onError: (err) => apiToast(err),
  });

  const deleteAccount = useMutation({
    mutationFn: () => post("/me/delete-account", { password: deletePassword }),
    onSuccess: () => {
      toast.success(t("dashboard.accountDeletedToast"));
      setUser(null);
      navigate("/login", { replace: true });
    },
    onError: (err) => apiToast(err),
  });

  if (me.isLoading) return <Spinner />;

  return (
    <div className="max-w-3xl space-y-5">
      <PageHeader title={t("dashboard.settingsTitle")} />

      <Card>
        <CardHeader>
          <CardTitle className="text-sm">{t("dashboard.profileSection")}</CardTitle>
        </CardHeader>
        <CardContent className="grid gap-4 sm:grid-cols-2">
          <Field label={t("dashboard.fullNameLabel")}>
            <Input value={form.full_name ?? ""} onChange={(e) => set("full_name", e.target.value)} />
          </Field>
          <Field label={t("dashboard.displayNameLabel")}>
            <Input value={form.display_name ?? ""} onChange={(e) => set("display_name", e.target.value)} />
          </Field>
          <Field label={t("dashboard.jobTitleLabel")}>
            <Input value={form.job_title ?? ""} onChange={(e) => set("job_title", e.target.value)} />
          </Field>
          <Field label={t("dashboard.companyLabel")}>
            <Input value={form.company ?? ""} onChange={(e) => set("company", e.target.value)} />
          </Field>
          <Field label={t("dashboard.phoneLabel")}>
            <Input value={form.phone ?? ""} onChange={(e) => set("phone", e.target.value)} />
          </Field>
          <Field label={t("dashboard.contactEmailLabel")}>
            <Input type="email" value={form.contact_email ?? ""} onChange={(e) => set("contact_email", e.target.value)} />
          </Field>
          <div className="sm:col-span-2">
            <Field label={t("dashboard.bioLabel")}>
              <Textarea value={form.bio ?? ""} onChange={(e) => set("bio", e.target.value)} />
            </Field>
          </div>
          <div className="sm:col-span-2">
            <Label>{t("dashboard.avatarSection")}</Label>
            <div className="mt-2 flex items-center gap-3">
              <Avatar name={form.display_name || form.full_name || form.email} size={40} src={avatarUrl} />
              <input
                ref={avatarInput}
                type="file"
                accept="image/*"
                className="hidden"
                onChange={(e) => {
                  const f = e.target.files?.[0];
                  if (f) avatar.mutate(f);
                  e.target.value = "";
                }}
              />
              <Button variant="outline" size="sm" loading={avatar.isPending} onClick={() => avatarInput.current?.click()}>
                <Upload className="h-4 w-4" />{t("dashboard.uploadAvatar")}
              </Button>
            </div>
          </div>
        </CardContent>
      </Card>

      <Card>
        <CardHeader>
          <CardTitle className="text-sm">{t("dashboard.prefSection")}</CardTitle>
        </CardHeader>
        <CardContent className="grid gap-4 sm:grid-cols-2">
          <Field label={t("common.timezone")}>
            <TimezoneSelect value={form.timezone ?? "UTC"} onChange={(v) => set("timezone", v)} />
          </Field>
          <Field label={t("common.language")}>
            <Select value={form.language ?? "en"} onChange={(e) => set("language", e.target.value)}>
              <option value="en">English</option>
              <option value="zh-hans">简体中文</option>
              <option value="es">Español</option>
              <option value="fr">Français</option>
              <option value="de">Deutsch</option>
              <option value="ja">日本語</option>
            </Select>
          </Field>
          <Field label={t("dashboard.dateFormatLabel")}>
            <Select value={form.date_format ?? "mdy"} onChange={(e) => set("date_format", e.target.value)}>
              <option value="mdy">{t("dashboard.fmtMDY")}</option>
              <option value="dmy">{t("dashboard.fmtDMY")}</option>
              <option value="ymd">{t("dashboard.fmtYMD")}</option>
            </Select>
          </Field>
          <Field label={t("dashboard.timeFormatLabel")}>
            <Select value={form.time_format ?? "24h"} onChange={(e) => set("time_format", e.target.value)}>
              <option value="12h">{t("dashboard.fmt12")}</option>
              <option value="24h">{t("dashboard.fmt24")}</option>
            </Select>
          </Field>
          <Field label={t("dashboard.weekStartLabel")}>
            <Select value={String(form.week_start ?? 1)} onChange={(e) => setForm((f) => ({ ...f, week_start: Number.parseInt(e.target.value, 10) }))}>
              <option value="0">{t("dashboard.weekSun")}</option>
              <option value="1">{t("dashboard.weekMon")}</option>
              <option value="6">{t("dashboard.weekSat")}</option>
            </Select>
          </Field>
          <Field label={t("dashboard.profileVisibilityLabel")}>
            <Select value={form.profile_visibility ?? "public"} onChange={(e) => set("profile_visibility", e.target.value)}>
              <option value="public">{t("dashboard.visPublic")}</option>
              <option value="private">{t("dashboard.visPrivate")}</option>
            </Select>
          </Field>
          <div className="sm:col-span-2">
            <Button loading={saveProfile.isPending} onClick={() => saveProfile.mutate()}>
              {t("common.save")}
            </Button>
          </div>
        </CardContent>
      </Card>

      <Card className="border-destructive/40">
        <CardHeader>
          <CardTitle className="text-sm text-destructive">{t("dashboard.dangerSection")}</CardTitle>
        </CardHeader>
        <CardContent>
          <Button variant="destructive" size="sm" onClick={() => setDeleteOpen(true)}>
            <Trash2 className="h-4 w-4" />{t("dashboard.deleteAccountBtn")}
          </Button>
        </CardContent>
      </Card>

      <Dialog open={deleteOpen} onClose={() => setDeleteOpen(false)} className="max-w-sm">
        <DialogHeader>
          <DialogTitle>{t("dashboard.deleteAccountTitle")}</DialogTitle>
          <DialogDescription>{t("dashboard.deleteAccountDesc")}</DialogDescription>
        </DialogHeader>
        <Field label={t("common.password")} required>
          <Input type="password" value={deletePassword} onChange={(e) => setDeletePassword(e.target.value)} />
        </Field>
        <DialogFooter>
          <Button variant="outline" onClick={() => setDeleteOpen(false)}>{t("common.cancel")}</Button>
          <Button
            variant="destructive"
            loading={deleteAccount.isPending}
            disabled={!deletePassword}
            onClick={() => deleteAccount.mutate()}
          >
            {t("dashboard.deleteAccountBtn")}
          </Button>
        </DialogFooter>
      </Dialog>
    </div>
  );
}

/* ===================== security ===================== */

export function SecurityPage() {
  const { t } = useTranslation();
  const qc = useQueryClient();
  const apiToast = useApiToast();
  const setUser = useAuthStore((s) => s.setUser);
  const user = useAuthStore((s) => s.user);

  const [currentPassword, setCurrentPassword] = React.useState("");
  const [newPassword, setNewPassword] = React.useState("");
  const [password2fa, setPassword2fa] = React.useState("");
  const [enrollInfo, setEnrollInfo] = React.useState<{ secret?: string; qr_png_base64?: string } | null>(null);
  const [activateCode, setActivateCode] = React.useState("");
  const [recoveryCodes, setRecoveryCodes] = React.useState<string[] | null>(null);

  const changePassword = useMutation({
    mutationFn: () => post("/me/password", { current_password: currentPassword, new_password: newPassword }),
    onSuccess: () => {
      toast.success(t("dashboard.passwordChangedToast"));
      setCurrentPassword("");
      setNewPassword("");
    },
    onError: (err) => apiToast(err),
  });

  const enroll = useMutation({
    mutationFn: () => post<{ secret?: string; qr_png_base64?: string }>("/me/2fa/enroll"),
    onSuccess: (resp) => setEnrollInfo(resp ?? {}),
    onError: (err) => apiToast(err),
  });

  const activate = useMutation({
    mutationFn: () => post<{ recovery_codes?: string[] }>("/me/2fa/activate", { code: activateCode }),
    onSuccess: (resp) => {
      setEnrollInfo(null);
      setActivateCode("");
      setRecoveryCodes(resp?.recovery_codes ?? []);
      if (user) setUser({ ...user, is_2fa_enabled: true });
      toast.success(t("dashboard.twoFactorEnabledToast"));
    },
    onError: (err) => apiToast(err),
  });

  const disable2fa = useMutation({
    mutationFn: () => post("/me/2fa/disable", { password: password2fa }),
    onSuccess: () => {
      setPassword2fa("");
      if (user) setUser({ ...user, is_2fa_enabled: false });
      toast.success(t("dashboard.twoFactorDisabledToast"));
    },
    onError: (err) => apiToast(err),
  });

  const regenerate = useMutation({
    mutationFn: () => post<{ recovery_codes?: string[] }>("/me/2fa/recovery-codes/regenerate", { password: password2fa }),
    onSuccess: (resp) => {
      setPassword2fa("");
      setRecoveryCodes(resp?.recovery_codes ?? []);
      toast.success(t("dashboard.codesRegeneratedToast"));
    },
    onError: (err) => apiToast(err),
  });

  const sessions = useQuery({
    queryKey: ["me-sessions"],
    queryFn: async () => listOf<SessionRecord>(await get<SessionRecord[] | { items?: SessionRecord[] }>("/me/sessions")),
  });
  useUnauthorizedGuard(sessions.error);

  const loginHistory = useQuery({
    queryKey: ["me-login-history"],
    queryFn: async () => listOf<LoginEvent>(await get<LoginEvent[] | { items?: LoginEvent[] }>("/me/login-history")),
  });

  const revoke = useMutation({
    mutationFn: (id: string) => del(`/me/sessions/${id}`),
    onSuccess: () => {
      toast.success(t("dashboard.revokedToast"));
      void qc.invalidateQueries({ queryKey: ["me-sessions"] });
    },
    onError: (err) => apiToast(err),
  });

  const revokeOthers = useMutation({
    mutationFn: () => post("/me/sessions/revoke-others"),
    onSuccess: () => {
      toast.success(t("dashboard.revokedToast"));
      void qc.invalidateQueries({ queryKey: ["me-sessions"] });
    },
    onError: (err) => apiToast(err),
  });

  const exportData = async () => {
    try {
      const data = await get<unknown>("/me/export");
      downloadFile("my-data.json", JSON.stringify(data, null, 2), "application/json");
      toast.success(t("dashboard.exportReadyToast"));
    } catch (err) {
      apiToast(err, t("dashboard.exportFailed"));
    }
  };

  return (
    <div className="max-w-3xl space-y-5">
      <PageHeader title={t("dashboard.securityTitle")} />

      <Card>
        <CardHeader><CardTitle className="text-sm">{t("dashboard.changePasswordSection")}</CardTitle></CardHeader>
        <CardContent className="grid gap-3 sm:grid-cols-2">
          <Field label={t("dashboard.currentPasswordLabel")} required>
            <Input type="password" value={currentPassword} onChange={(e) => setCurrentPassword(e.target.value)} autoComplete="current-password" />
          </Field>
          <Field label={t("dashboard.newPasswordLabel")} required hint={t("auth.passwordHint")}>
            <Input type="password" value={newPassword} onChange={(e) => setNewPassword(e.target.value)} autoComplete="new-password" />
          </Field>
          <div className="sm:col-span-2">
            <Button
              size="sm"
              loading={changePassword.isPending}
              disabled={!currentPassword || !newPassword}
              onClick={() => changePassword.mutate()}
            >
              {t("dashboard.changePasswordBtn")}
            </Button>
          </div>
        </CardContent>
      </Card>

      <Card>
        <CardHeader><CardTitle className="text-sm">{t("dashboard.twoFactorSection")}</CardTitle></CardHeader>
        <CardContent className="space-y-3">
          <div className="flex items-center gap-2 text-sm">
            <KeyRound className="h-4 w-4 text-muted-foreground" />
            {user?.is_2fa_enabled ? t("dashboard.twoFactorEnabled") : t("dashboard.twoFactorDisabled")}
            <Badge variant={user?.is_2fa_enabled ? "success" : "secondary"}>
              {user?.is_2fa_enabled ? "2FA" : "—"}
            </Badge>
          </div>

          {recoveryCodes && recoveryCodes.length > 0 && (
            <div className="rounded-md border border-amber-500/40 bg-amber-500/10 p-3">
              <div className="text-sm font-semibold">{t("dashboard.recoveryCodesTitle")}</div>
              <p className="mt-1 text-xs text-muted-foreground">{t("dashboard.recoveryCodesNote")}</p>
              <div className="mt-2 grid grid-cols-2 gap-1 font-mono text-xs sm:grid-cols-3">
                {recoveryCodes.map((c) => <span key={c}>{c}</span>)}
              </div>
              <Button
                size="sm"
                variant="outline"
                className="mt-2"
                onClick={() => downloadFile("recovery-codes.txt", recoveryCodes.join("\n"), "text/plain")}
              >
                <Download className="h-4 w-4" />{t("dashboard.downloadCodes")}
              </Button>
              <Button size="sm" variant="ghost" className="mt-2 ml-2" onClick={() => setRecoveryCodes(null)}>
                {t("common.close")}
              </Button>
            </div>
          )}

          {user?.is_2fa_enabled ? (
            <div className="space-y-2">
              <Field label={t("dashboard.confirmPasswordLabel")} required>
                <Input type="password" value={password2fa} onChange={(e) => setPassword2fa(e.target.value)} />
              </Field>
              <div className="flex gap-2">
                <Button size="sm" variant="destructive" loading={disable2fa.isPending} disabled={!password2fa} onClick={() => disable2fa.mutate()}>
                  {t("dashboard.disableBtn")}
                </Button>
                <Button size="sm" variant="outline" loading={regenerate.isPending} disabled={!password2fa} onClick={() => regenerate.mutate()}>
                  <RefreshCw className="h-4 w-4" />{t("dashboard.regenerateBtn")}
                </Button>
              </div>
            </div>
          ) : enrollInfo ? (
            <div className="space-y-3 rounded-md border p-3">
              <p className="text-sm text-muted-foreground">{t("dashboard.scanQr")}</p>
              {enrollInfo.qr_png_base64 && (
                <img
                  src={`data:image/png;base64,${enrollInfo.qr_png_base64}`}
                  alt="2FA QR"
                  className="h-40 w-40 rounded-md border bg-white p-1"
                />
              )}
              {enrollInfo.secret && (
                <Field label={t("dashboard.secretLabel")}>
                  <Input readOnly value={enrollInfo.secret} className="font-mono text-xs" />
                </Field>
              )}
              <Field label={t("dashboard.codeLabel")} required>
                <Input
                  value={activateCode}
                  onChange={(e) => setActivateCode(e.target.value)}
                  inputMode="numeric"
                  maxLength={6}
                  className="w-32 tracking-[0.3em]"
                />
              </Field>
              <Button size="sm" loading={activate.isPending} disabled={!/^\d{6}$/.test(activateCode)} onClick={() => activate.mutate()}>
                {t("dashboard.activateBtn")}
              </Button>
            </div>
          ) : (
            <Button size="sm" loading={enroll.isPending} onClick={() => enroll.mutate()}>
              {t("dashboard.enableBtn")}
            </Button>
          )}
        </CardContent>
      </Card>

      <Card>
        <CardHeader className="flex-row items-center justify-between space-y-0">
          <CardTitle className="text-sm">{t("dashboard.sessionsSection")}</CardTitle>
          <Button size="sm" variant="outline" loading={revokeOthers.isPending} onClick={() => revokeOthers.mutate()}>
            {t("dashboard.revokeOthersBtn")}
          </Button>
        </CardHeader>
        <CardContent>
          {sessions.isLoading ? (
            <Skeleton className="h-24" />
          ) : (sessions.data ?? []).length === 0 ? (
            <p className="text-sm text-muted-foreground">{t("common.none")}</p>
          ) : (
            <ul className="divide-y rounded-md border">
              {(sessions.data ?? []).map((s) => (
                <li key={s.id} className="flex items-center justify-between gap-2 px-2 py-2 text-sm">
                  <div className="flex min-w-0 items-center gap-2">
                    {s.device && /iphone|android|mobile/i.test(s.device)
                      ? <Smartphone className="h-4 w-4 shrink-0 text-muted-foreground" />
                      : <Monitor className="h-4 w-4 shrink-0 text-muted-foreground" />}
                    <div className="min-w-0">
                      <div className="truncate">{s.device || "—"}</div>
                      <div className="text-2xs text-muted-foreground">
                        {s.ip} · {s.last_active ? formatDateTime(s.last_active) : s.created_at ? formatDateTime(s.created_at) : ""}
                      </div>
                    </div>
                    {s.current && <Badge variant="success">{t("dashboard.currentBadge")}</Badge>}
                  </div>
                  {!s.current && (
                    <Button size="sm" variant="ghost" loading={revoke.isPending} onClick={() => revoke.mutate(s.id)}>
                      {t("dashboard.revokeBtn")}
                    </Button>
                  )}
                </li>
              ))}
            </ul>
          )}
        </CardContent>
      </Card>

      <Card>
        <CardHeader><CardTitle className="text-sm">{t("dashboard.loginHistorySection")}</CardTitle></CardHeader>
        <CardContent>
          {loginHistory.isLoading ? (
            <Skeleton className="h-24" />
          ) : (loginHistory.data ?? []).length === 0 ? (
            <p className="text-sm text-muted-foreground">{t("common.none")}</p>
          ) : (
            <Table>
              <THead>
                <tr>
                  <TH>{t("dashboard.colTime")}</TH>
                  <TH>{t("dashboard.colDevice")}</TH>
                  <TH>{t("dashboard.colIp")}</TH>
                  <TH>{t("dashboard.colResult")}</TH>
                </tr>
              </THead>
              <TBody>
                {(loginHistory.data ?? []).map((e, i) => (
                  <TR key={`${e.time}-${i}`}>
                    <TD className="text-sm">{formatDateTime(e.time)}</TD>
                    <TD className="text-sm">{e.device || "—"}</TD>
                    <TD className="text-sm">{e.ip || "—"}</TD>
                    <TD>
                      <Badge variant={e.success === false ? "destructive" : "success"}>
                        {e.success === false ? t("dashboard.resultFailed") : t("dashboard.resultSuccess")}
                      </Badge>
                    </TD>
                  </TR>
                ))}
              </TBody>
            </Table>
          )}
        </CardContent>
      </Card>

      <div className="flex flex-wrap gap-2">
        <Button variant="outline" size="sm" onClick={() => void exportData()}>
          <Download className="h-4 w-4" />{t("dashboard.exportDataBtn")}
        </Button>
        <Link to="/dashboard/settings" className="inline-flex">
          <Button variant="ghost" size="sm" className="text-destructive">
            {t("dashboard.deleteAccountLink")}
          </Button>
        </Link>
      </div>
    </div>
  );
}

/* ===================== notifications ===================== */

const NOTIFICATION_TYPES = ["booking", "system", "team", "billing"];

export function NotificationsPage() {
  const { t } = useTranslation();
  const qc = useQueryClient();
  const apiToast = useApiToast();
  const [type, setType] = React.useState("");

  const notifications = useQuery({
    queryKey: ["notifications", type],
    queryFn: () =>
      get<Page<NotificationRecord>>("/notifications", { type: type || undefined, page: 1, page_size: 100 }),
  });
  useUnauthorizedGuard(notifications.error);

  const markRead = useMutation({
    mutationFn: (id: string) => post(`/notifications/${id}/read`),
    onSuccess: () => void qc.invalidateQueries({ queryKey: ["notifications"] }),
    onError: (err) => apiToast(err),
  });

  const readAll = useMutation({
    mutationFn: () => post("/notifications/read-all"),
    onSuccess: () => void qc.invalidateQueries({ queryKey: ["notifications"] }),
    onError: (err) => apiToast(err),
  });

  const items = notifications.data?.items ?? [];
  const unread = items.filter((n) => !n.read).length;
  const typeKey = (ty: string) =>
    ty === "booking" ? t("dashboard.typeBooking")
      : ty === "system" ? t("dashboard.typeSystem")
        : ty === "team" ? t("dashboard.typeTeam")
          : ty === "billing" ? t("dashboard.typeBilling")
            : ty;

  return (
    <div>
      <PageHeader
        title={t("dashboard.notificationsTitle")}
        description={unread > 0 ? `${unread}` : undefined}
        actions={
          <>
            <Select className="w-44" value={type} onChange={(e) => setType(e.target.value)} aria-label={t("dashboard.typeFilterLabel")}>
              <option value="">{t("dashboard.typeAll")}</option>
              {NOTIFICATION_TYPES.map((ty) => (
                <option key={ty} value={ty}>{typeKey(ty)}</option>
              ))}
            </Select>
            <Button size="sm" variant="outline" loading={readAll.isPending} onClick={() => readAll.mutate()}>
              {t("dashboard.markAllBtn")}
            </Button>
          </>
        }
      />

      {notifications.isLoading ? (
        <div className="space-y-2">
          {Array.from({ length: 5 }).map((_, i) => <Skeleton key={i} className="h-14" />)}
        </div>
      ) : items.length === 0 ? (
        <EmptyState icon={<Bell className="h-8 w-8" />} title={t("dashboard.notificationsEmpty")} description={t("dashboard.notificationsEmptyDesc")} />
      ) : (
        <ul className="space-y-2">
          {items.map((n) => (
            <li
              key={n.id}
              className={cn(
                "flex items-start justify-between gap-3 rounded-md border bg-card p-3",
                !n.read && "border-primary/40",
              )}
            >
              <div className="min-w-0">
                <div className="flex items-center gap-2">
                  {!n.read && <span className="h-2 w-2 shrink-0 rounded-full bg-primary" />}
                  <span className={cn("truncate text-sm", !n.read ? "font-semibold" : "text-muted-foreground")}>
                    {n.title}
                  </span>
                  {n.type && <Badge variant="outline">{typeKey(n.type)}</Badge>}
                </div>
                {n.body && <p className="mt-0.5 line-clamp-2 text-xs text-muted-foreground">{n.body}</p>}
                {n.created_at && <p className="mt-0.5 text-2xs text-muted-foreground">{formatDateTime(n.created_at)}</p>}
              </div>
              {!n.read && (
                <Button size="sm" variant="ghost" loading={markRead.isPending} onClick={() => markRead.mutate(n.id)}>
                  {t("dashboard.markReadBtn")}
                </Button>
              )}
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}
