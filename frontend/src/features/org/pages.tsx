import * as React from "react";
import { Link, Navigate, Outlet, useLocation, useNavigate, useParams, useSearchParams } from "react-router-dom";
import { useTranslation } from "react-i18next";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  AlertTriangle, Building2, CheckCircle2, ChevronLeft, ChevronRight, Crown, Download, FileJson,
  Plus, RefreshCw, Trash2, UserPlus, X,
} from "lucide-react";
import { ApiError, del, get, patch, post, type Page } from "@/lib/api";
import { setActiveOrgSlug, useAuthStore } from "@/lib/auth";
import { cn, downloadFile, formatDateTime } from "@/lib/utils";
import { AppShell, NAV_ICONS, type NavSection } from "@/components/layout/AppShell";
import { CalendarGrid, type CalBooking } from "@/components/layout/CalendarGrid";
import { MoveBookingDialog, movedStartsAt, type MoveTarget } from "@/components/layout/MoveBookingDialog";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Field, Input, Select, Switch, Textarea } from "@/components/ui/input";
import { ConfirmDialog, Dialog, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { EmptyState } from "@/components/ui/empty";
import { KpiCard } from "@/components/ui/kpi";
import { Skeleton, Spinner } from "@/components/ui/skeleton";
import { DataTable } from "@/components/ui/table";
import { toast } from "@/components/ui/toast";

/* ===================== shared helpers (feature-local) ===================== */

function errMessage(err: unknown, fallback: string): string {
  return err instanceof Error && err.message ? err.message : fallback;
}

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

function timezoneList(): string[] {
  const supported = (Intl as unknown as { supportedValuesOf?: (key: string) => string[] }).supportedValuesOf;
  if (typeof supported === "function") {
    try {
      return supported("timeZone");
    } catch { /* fall through */ }
  }
  return ["UTC", "America/New_York", "Europe/London", "Europe/Paris", "Asia/Shanghai", "Asia/Tokyo"];
}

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

async function downloadRaw(
  path: string,
  params: Record<string, string | number | undefined | null>,
  filename: string,
  mime = "application/json",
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
  downloadFile(filename, text, mime);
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

const HEX_RE = /^#[0-9a-fA-F]{6}$/;

/* ===================== types ===================== */

interface OrgRecord {
  id?: string;
  name: string;
  slug: string;
  description?: string | null;
  logo_url?: string | null;
  brand_color?: string | null;
  secondary_color?: string | null;
  favicon_url?: string | null;
  custom_domain?: string | null;
  timezone?: string | null;
  locale?: string | null;
  week_start?: number | null;
  currency?: string | null;
  member_count?: number | null;
  team_count?: number | null;
  my_role?: string | null;
}

interface OrgSecurityPolicy {
  require_2fa: boolean;
  ip_allowlist?: string[] | null;
  session_max_days: number;
  audit_retention_days: number;
  data_retention_days: number;
}

interface OrgSummary {
  id: string;
  name: string;
  slug: string;
  role?: string | null;
}

interface OrgMember {
  id: string;
  user_id?: string | null;
  email: string;
  full_name?: string | null;
  role: string;
  joined_at?: string | null;
}

interface InvitationRecord {
  id: string;
  email: string;
  role?: string | null;
  status?: string | null;
  created_at?: string | null;
  expires_at?: string | null;
}

interface TeamMember {
  user_id: string;
  full_name?: string | null;
  email?: string | null;
  weight?: number | null;
}

interface RoundRobinConfig {
  window_days?: number | null;
  max_per_period?: number | null;
  weights?: Record<string, number> | null;
}

interface TeamRecord {
  id: string;
  name: string;
  description?: string | null;
  color?: string | null;
  manager_id?: string | null;
  manager_name?: string | null;
  member_count?: number | null;
  event_type_count?: number | null;
  members?: TeamMember[] | null;
  round_robin?: RoundRobinConfig | null;
}

interface OrgAnalytics {
  bookings_30d?: number | null;
  members?: number | null;
  teams?: number | null;
  growth_pct?: number | null;
  org_health?: { score?: number | null } | null;
  recent_audit?: { id: string; action?: string | null; actor_email?: string | null; created_at?: string | null }[] | null;
}

interface OnboardingStep {
  key: string;
  label: string;
  done?: boolean | null;
  action_url?: string | null;
}

interface AuditEntry {
  id: string;
  action: string;
  actor_email?: string | null;
  target?: string | null;
  created_at: string;
  metadata?: unknown;
}

interface GeneratedReport {
  id: string;
  kind?: string | null;
  status?: string | null;
  created_at?: string | null;
  file_url?: string | null;
}

interface InviteAcceptResponse {
  org?: { name?: string; slug?: string } | null;
  role?: string | null;
}

/* ===================== layout ===================== */

function OrgSwitcherBar({ orgSlug }: { orgSlug: string }) {
  const { t } = useTranslation();
  const navigate = useNavigate();
  const { pathname } = useLocation();
  const orgs = useQuery({
    queryKey: ["orgs"],
    queryFn: async () => listOf<OrgSummary>(await get<OrgSummary[] | { items?: OrgSummary[] }>("/orgs")),
  });
  useUnauthorizedGuard(orgs.error);

  const items = orgs.data ?? [];
  const current = items.find((o) => o.slug === orgSlug);
  const sub = pathname.split("/").slice(3).join("/"); // path after /org/:slug

  // Persist the active (or first) org slug so pages outside /org/:slug —
  // e.g. the group-polls host page — can resolve the org without asking again.
  React.useEffect(() => {
    if (items.length === 0) return;
    setActiveOrgSlug(items.some((o) => o.slug === orgSlug) ? orgSlug : items[0].slug);
  }, [items, orgSlug]);

  return (
    <div className="mb-4 flex flex-wrap items-center gap-2">
      <Building2 className="h-4 w-4 shrink-0 text-muted-foreground" />
      <span className="text-sm font-semibold">{current?.name ?? orgSlug}</span>
      <Select
        className="h-8 w-auto max-w-[14rem] text-xs"
        aria-label={t("org.switcherLabel")}
        value={orgSlug}
        onChange={(e) => navigate(`/org/${e.target.value}${sub ? `/${sub}` : ""}`)}
      >
        {items.length === 0 && <option value={orgSlug}>{orgSlug}</option>}
        {items.map((o) => (
          <option key={o.id} value={o.slug}>{o.name}</option>
        ))}
      </Select>
      <Link
        to="/dashboard/business/new"
        className="inline-flex items-center gap-1 rounded-md border px-2 py-1 text-xs text-muted-foreground hover:bg-accent hover:text-foreground"
      >
        <Plus className="h-3 w-3" />
        {t("org.newBusinessShort")}
      </Link>
    </div>
  );
}

export function OrgLayoutRoute() {
  const { t } = useTranslation();
  const accessToken = useAuthStore((s) => s.accessToken);
  const user = useAuthStore((s) => s.user);
  const impersonation = useAuthStore((s) => s.impersonation);
  const { orgSlug } = useParams<{ orgSlug: string }>();

  const sections: NavSection[] = [
    {
      items: [
        { to: `/org/${orgSlug}`, labelKey: "nav.overview", icon: NAV_ICONS.overview, end: true },
        { to: `/org/${orgSlug}/members`, labelKey: "org.navMembers", icon: NAV_ICONS.customers },
        { to: `/org/${orgSlug}/invitations`, labelKey: "org.navInvitations", icon: NAV_ICONS.customers },
        { to: `/org/${orgSlug}/teams`, labelKey: "nav.teams", icon: NAV_ICONS.teams },
        { to: `/org/${orgSlug}/calendar`, labelKey: "org.navSharedCalendar", icon: NAV_ICONS.calendar },
      ],
    },
    {
      items: [
        { to: `/org/${orgSlug}/branding`, labelKey: "org.navBranding", icon: NAV_ICONS.organization },
        { to: `/org/${orgSlug}/settings`, labelKey: "nav.settings", icon: NAV_ICONS.settings },
        { to: `/org/${orgSlug}/audit`, labelKey: "org.navAuditLog", icon: NAV_ICONS.security },
      ],
    },
    {
      items: [
        { to: `/org/${orgSlug}/export`, labelKey: "org.navExport", icon: NAV_ICONS.analytics },
      ],
    },
  ];

  if (!accessToken) return <Navigate to="/login" replace />;
  if (!orgSlug) return <Navigate to="/dashboard" replace />;

  const banner = impersonation && user
    ? (
      <div className="flex items-center justify-center gap-2 bg-amber-400/90 px-4 py-1.5 text-xs font-medium text-amber-950">
        <AlertTriangle className="h-3.5 w-3.5 shrink-0" />
        {t("org.impersonationBanner", { email: user.email })}
      </div>
    )
    : undefined;

  return (
    <AppShell sections={sections} banner={banner}>
      <OrgSwitcherBar orgSlug={orgSlug} />
      <Outlet />
    </AppShell>
  );
}

/* ===================== overview ===================== */

export function OrgOverview() {
  const { t } = useTranslation();
  const { orgSlug } = useParams<{ orgSlug: string }>();

  const org = useQuery({ queryKey: ["org", orgSlug], queryFn: () => get<OrgRecord>(`/orgs/${orgSlug}`) });
  useUnauthorizedGuard(org.error);

  const analytics = useQuery({
    queryKey: ["org-analytics", orgSlug],
    queryFn: () => get<OrgAnalytics>(`/analytics/org/${orgSlug}`, { range: "30d" }),
  });
  useUnauthorizedGuard(analytics.error);

  if (org.isLoading || analytics.isLoading) {
    return (
      <div className="space-y-4">
        <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
          {Array.from({ length: 4 }).map((_, i) => <Skeleton key={i} className="h-24" />)}
        </div>
        <Skeleton className="h-40" />
      </div>
    );
  }

  const a = analytics.data ?? {};
  const health = Math.max(0, Math.min(100, a.org_health?.score ?? 0));
  const recent = a.recent_audit ?? [];

  return (
    <div>
      <PageHeader title={t("org.overviewTitle")} description={org.data?.name} />

      <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
        <KpiCard label={t("org.kpiBookings30")} value={a.bookings_30d ?? 0} change={a.growth_pct ?? null} />
        <KpiCard label={t("org.kpiMembers")} value={a.members ?? org.data?.member_count ?? 0} />
        <KpiCard label={t("org.kpiTeams")} value={a.teams ?? org.data?.team_count ?? 0} />
        <KpiCard label={t("org.kpiGrowth")} value={`${a.growth_pct ?? 0}%`} />
      </div>

      <div className="mt-4 grid gap-4 lg:grid-cols-2">
        <Card>
          <CardHeader>
            <CardTitle className="text-sm">{t("org.orgHealth")}</CardTitle>
            <CardDescription>{t("org.healthScore")}</CardDescription>
          </CardHeader>
          <CardContent>
            <div className="flex items-center gap-3">
              <div className="h-3 flex-1 rounded-full bg-muted">
                <div
                  className={cn("h-3 rounded-full", health >= 70 ? "bg-success" : health >= 40 ? "bg-warning" : "bg-destructive")}
                  style={{ width: `${health}%` }}
                />
              </div>
              <span className="text-lg font-semibold tabular-nums">{health}</span>
            </div>
          </CardContent>
        </Card>

        <Card>
          <CardHeader>
            <CardTitle className="text-sm">{t("org.recentAudit")}</CardTitle>
          </CardHeader>
          <CardContent>
            {recent.length === 0 ? (
              <p className="text-sm text-muted-foreground">{t("org.noRecentAudit")}</p>
            ) : (
              <ul className="divide-y">
                {recent.map((e) => (
                  <li key={e.id} className="flex items-center justify-between gap-2 py-1.5 text-sm">
                    <span className="truncate font-medium">{e.action || "—"}</span>
                    <span className="shrink-0 text-2xs text-muted-foreground">
                      {e.actor_email} · {e.created_at ? formatDateTime(e.created_at) : ""}
                    </span>
                  </li>
                ))}
              </ul>
            )}
            <Link to={`/org/${orgSlug}/audit`} className="mt-2 inline-block text-xs text-primary hover:underline">
              {t("nav.overview")} →
            </Link>
          </CardContent>
        </Card>
      </div>
    </div>
  );
}

/* ===================== members ===================== */

function roleKey(role: string | null | undefined, t: (k: string) => string): string {
  if (role === "owner") return t("org.roleOwner");
  if (role === "admin") return t("org.roleAdmin");
  return t("org.roleMember");
}

export function OrgMembers() {
  const { t } = useTranslation();
  const { orgSlug } = useParams<{ orgSlug: string }>();
  const qc = useQueryClient();
  const apiToast = useApiToast();
  const me = useAuthStore((s) => s.user);
  const [inviteOpen, setInviteOpen] = React.useState(false);
  const [inviteEmail, setInviteEmail] = React.useState("");
  const [inviteRole, setInviteRole] = React.useState("member");
  const [pendingRemove, setPendingRemove] = React.useState<OrgMember | null>(null);
  const [transferOpen, setTransferOpen] = React.useState(false);
  const [transferTo, setTransferTo] = React.useState("");

  const members = useQuery({
    queryKey: ["org-members", orgSlug],
    queryFn: async () => listOf<OrgMember>(await get<OrgMember[] | { items?: OrgMember[] }>(`/orgs/${orgSlug}/members`)),
  });
  useUnauthorizedGuard(members.error);

  const org = useQuery({ queryKey: ["org", orgSlug], queryFn: () => get<OrgRecord>(`/orgs/${orgSlug}`) });
  useUnauthorizedGuard(org.error);

  const isOwner = org.data?.my_role === "owner" || (members.data ?? []).some((m) => m.email === me?.email && m.role === "owner");

  const invalidate = () => {
    void qc.invalidateQueries({ queryKey: ["org-members", orgSlug] });
    void qc.invalidateQueries({ queryKey: ["org", orgSlug] });
  };

  const setRole = useMutation({
    mutationFn: ({ memberId, role }: { memberId: string; role: string }) =>
      patch(`/orgs/${orgSlug}/members/${memberId}`, { role }),
    onSuccess: () => {
      toast.success(t("org.roleUpdatedToast"));
      invalidate();
    },
    onError: (err) => apiToast(err),
  });

  const remove = useMutation({
    mutationFn: (memberId: string) => del(`/orgs/${orgSlug}/members/${memberId}`),
    onSuccess: () => {
      toast.success(t("org.memberRemovedToast"));
      setPendingRemove(null);
      invalidate();
    },
    onError: (err) => apiToast(err),
  });

  const invite = useMutation({
    mutationFn: () => post(`/orgs/${orgSlug}/invitations`, { email: inviteEmail, role: inviteRole }),
    onSuccess: () => {
      toast.success(t("org.invitedToast"));
      setInviteOpen(false);
      setInviteEmail("");
      invalidate();
    },
    onError: (err) => apiToast(err),
  });

  const transfer = useMutation({
    mutationFn: () => post(`/orgs/${orgSlug}/transfer-ownership`, { user_id: transferTo }),
    onSuccess: () => {
      toast.success(t("org.ownershipTransferredToast"));
      setTransferOpen(false);
      setTransferTo("");
      invalidate();
    },
    onError: (err) => apiToast(err),
  });

  const removable = (members.data ?? []).filter((m) => m.role !== "owner" && m.email !== me?.email);

  return (
    <div>
      <PageHeader
        title={t("org.membersTitle")}
        actions={
          <>
            <Button size="sm" variant="outline" onClick={() => setInviteOpen(true)}>
              <UserPlus className="h-4 w-4" />{t("org.inviteBtn")}
            </Button>
            {isOwner && (
              <Button size="sm" variant="outline" onClick={() => setTransferOpen(true)}>
                <Crown className="h-4 w-4" />{t("org.transferBtn")}
              </Button>
            )}
          </>
        }
      />

      <DataTable<OrgMember>
        columns={[
          {
            key: "who",
            header: t("common.name"),
            render: (m) => (
              <div className="flex items-center gap-2">
                <span className="text-sm font-medium">{m.full_name || m.email}</span>
                {m.email === me?.email && <Badge variant="secondary">{t("org.youBadge")}</Badge>}
                {m.role === "owner" && (
                  <Badge variant="warning"><Crown className="mr-1 inline h-3 w-3" />{t("org.roleOwner")}</Badge>
                )}
              </div>
            ),
          },
          { key: "email", header: t("common.email"), render: (m) => <span className="text-sm text-muted-foreground">{m.email}</span> },
          {
            key: "role",
            header: t("org.inviteRoleLabel"),
            render: (m) =>
              m.role === "owner" ? (
                <span className="text-sm">{roleKey(m.role, t)}</span>
              ) : (
                <Select
                  className="h-8 w-32 text-xs"
                  value={m.role}
                  aria-label={t("org.inviteRoleLabel")}
                  onChange={(e) => setRole.mutate({ memberId: m.id, role: e.target.value })}
                >
                  <option value="admin">{t("org.roleAdmin")}</option>
                  <option value="member">{t("org.roleMember")}</option>
                </Select>
              ),
          },
          {
            key: "joined",
            header: t("org.joinedLabel"),
            render: (m) => <span className="text-2xs text-muted-foreground">{m.joined_at ? formatDateTime(m.joined_at) : "—"}</span>,
          },
          {
            key: "actions",
            header: "",
            render: (m) =>
              m.role !== "owner" && m.email !== me?.email ? (
                <Button size="sm" variant="ghost" className="text-destructive" onClick={() => setPendingRemove(m)}>
                  <Trash2 className="h-3.5 w-3.5" />{t("org.removeMemberBtn")}
                </Button>
              ) : null,
          },
        ]}
        rows={members.data}
        loading={members.isLoading}
        rowKey={(m) => m.id}
        empty={<EmptyState icon={<Building2 className="h-8 w-8" />} title={t("org.membersEmpty")} />}
      />

      <Dialog open={inviteOpen} onClose={() => setInviteOpen(false)} className="max-w-sm">
        <DialogHeader>
          <DialogTitle>{t("org.inviteTitle")}</DialogTitle>
        </DialogHeader>
        <div className="space-y-3">
          <Field label={t("org.inviteEmailLabel")} required>
            <Input type="email" value={inviteEmail} onChange={(e) => setInviteEmail(e.target.value)} />
          </Field>
          <Field label={t("org.inviteRoleLabel")}>
            <Select value={inviteRole} onChange={(e) => setInviteRole(e.target.value)}>
              <option value="admin">{t("org.roleAdmin")}</option>
              <option value="member">{t("org.roleMember")}</option>
            </Select>
          </Field>
        </div>
        <DialogFooter>
          <Button variant="outline" onClick={() => setInviteOpen(false)}>{t("common.cancel")}</Button>
          <Button loading={invite.isPending} disabled={!inviteEmail.trim()} onClick={() => invite.mutate()}>
            {t("org.inviteBtn")}
          </Button>
        </DialogFooter>
      </Dialog>

      <ConfirmDialog
        open={pendingRemove !== null}
        onClose={() => setPendingRemove(null)}
        title={t("org.removeMemberTitle")}
        description={t("org.removeMemberDesc", { name: pendingRemove?.full_name || pendingRemove?.email || "" })}
        confirmLabel={t("org.removeMemberBtn")}
        destructive
        loading={remove.isPending}
        onConfirm={() => {
          if (pendingRemove) remove.mutate(pendingRemove.id);
        }}
      />

      <Dialog open={transferOpen} onClose={() => setTransferOpen(false)} className="max-w-sm">
        <DialogHeader>
          <DialogTitle>{t("org.transferTitle")}</DialogTitle>
          <DialogDescription>{t("org.transferDesc", { name: "" })}</DialogDescription>
        </DialogHeader>
        <Field label={t("org.transferSelect")}>
          <Select value={transferTo} onChange={(e) => setTransferTo(e.target.value)}>
            <option value="">—</option>
            {removable.map((m) => (
              <option key={m.user_id ?? m.id} value={m.user_id ?? m.id}>{m.full_name || m.email}</option>
            ))}
          </Select>
        </Field>
        <DialogFooter>
          <Button variant="outline" onClick={() => setTransferOpen(false)}>{t("common.cancel")}</Button>
          <Button loading={transfer.isPending} disabled={!transferTo} onClick={() => transfer.mutate()}>
            {t("org.transferBtn")}
          </Button>
        </DialogFooter>
      </Dialog>
    </div>
  );
}

/* ===================== invitations ===================== */

function invitationStatusVariant(status: string | null | undefined): "warning" | "success" | "destructive" | "secondary" {
  switch (status) {
    case "accepted": return "success";
    case "revoked": return "destructive";
    case "expired": return "secondary";
    default: return "warning";
  }
}

function invitationStatusKey(status: string | null | undefined, t: (k: string) => string): string {
  switch (status) {
    case "accepted": return t("org.invStatusAccepted");
    case "revoked": return t("org.invStatusRevoked");
    case "expired": return t("org.invStatusExpired");
    default: return t("org.invStatusPending");
  }
}

export function OrgInvitations() {
  const { t } = useTranslation();
  const { orgSlug } = useParams<{ orgSlug: string }>();
  const qc = useQueryClient();
  const apiToast = useApiToast();

  const invitations = useQuery({
    queryKey: ["org-invitations", orgSlug],
    queryFn: async () => listOf<InvitationRecord>(await get<InvitationRecord[] | { items?: InvitationRecord[] }>(`/orgs/${orgSlug}/invitations`)),
  });
  useUnauthorizedGuard(invitations.error);

  const resend = useMutation({
    mutationFn: (id: string) => post(`/orgs/${orgSlug}/invitations/${id}/resend`),
    onSuccess: () => {
      toast.success(t("org.resentToast"));
      void qc.invalidateQueries({ queryKey: ["org-invitations", orgSlug] });
    },
    onError: (err) => apiToast(err),
  });

  const revoke = useMutation({
    mutationFn: (id: string) => post(`/orgs/${orgSlug}/invitations/${id}/revoke`),
    onSuccess: () => {
      toast.success(t("org.revokedToast"));
      void qc.invalidateQueries({ queryKey: ["org-invitations", orgSlug] });
    },
    onError: (err) => apiToast(err),
  });

  const items = invitations.data ?? [];

  return (
    <div>
      <PageHeader title={t("org.invitationsTitle")} />

      {invitations.isLoading ? (
        <Skeleton className="h-56" />
      ) : items.length === 0 ? (
        <EmptyState icon={<UserPlus className="h-8 w-8" />} title={t("org.invitationsEmpty")} />
      ) : (
        <ul className="space-y-2">
          {items.map((i) => (
            <li key={i.id} className="flex flex-wrap items-center justify-between gap-2 rounded-md border bg-card p-3">
              <div className="min-w-0">
                <div className="truncate text-sm font-medium">{i.email}</div>
                <div className="text-2xs text-muted-foreground">
                  {roleKey(i.role, t)}
                  {i.expires_at ? ` · ${t("org.invExpires")}: ${formatDateTime(i.expires_at)}` : ""}
                </div>
              </div>
              <div className="flex items-center gap-2">
                <Badge variant={invitationStatusVariant(i.status)}>{invitationStatusKey(i.status, t)}</Badge>
                {i.status === "pending" && (
                  <>
                    <Button size="sm" variant="outline" loading={resend.isPending} onClick={() => resend.mutate(i.id)}>
                      {t("org.resendBtn")}
                    </Button>
                    <Button size="sm" variant="ghost" className="text-destructive" loading={revoke.isPending} onClick={() => revoke.mutate(i.id)}>
                      {t("org.revokeBtn")}
                    </Button>
                  </>
                )}
              </div>
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}

/* ===================== teams ===================== */

const TEAM_COLORS = ["#2563eb", "#7c3aed", "#db2777", "#dc2626", "#ea580c", "#ca8a04", "#16a34a", "#0891b2"];

function TeamDialog({ orgSlug, team, onClose }: {
  orgSlug: string;
  team: TeamRecord | "new" | null;
  onClose: () => void;
}) {
  const { t } = useTranslation();
  const qc = useQueryClient();
  const apiToast = useApiToast();
  const isNew = team === "new";
  const data = team && team !== "new" ? team : null;

  const [name, setName] = React.useState(data?.name ?? "");
  const [description, setDescription] = React.useState(data?.description ?? "");
  const [color, setColor] = React.useState(data?.color ?? TEAM_COLORS[0]);
  const [managerId, setManagerId] = React.useState(data?.manager_id ?? "");
  const [windowDays, setWindowDays] = React.useState(String(data?.round_robin?.window_days ?? 14));
  const [maxPerPeriod, setMaxPerPeriod] = React.useState(data?.round_robin?.max_per_period != null ? String(data.round_robin.max_per_period) : "");
  const [weights, setWeights] = React.useState<Record<string, number>>(() => {
    const w: Record<string, number> = {};
    for (const m of data?.members ?? []) w[m.user_id] = m.weight ?? 1;
    return w;
  });

  const members = useQuery({
    queryKey: ["org-members", orgSlug],
    queryFn: async () => listOf<OrgMember>(await get<OrgMember[] | { items?: OrgMember[] }>(`/orgs/${orgSlug}/members`)),
    enabled: Boolean(orgSlug),
  });
  useUnauthorizedGuard(members.error);

  const invalidate = () => {
    void qc.invalidateQueries({ queryKey: ["org-teams", orgSlug] });
  };

  const save = useMutation({
    mutationFn: () => {
      const body = {
        name: name.trim(),
        description: description || null,
        color,
        manager_id: managerId || null,
        round_robin: {
          window_days: Number.parseInt(windowDays, 10) || 14,
          max_per_period: maxPerPeriod ? Number.parseInt(maxPerPeriod, 10) : null,
          weights,
        },
      };
      return isNew
        ? post<{ id?: string }>(`/orgs/${orgSlug}/teams`, body)
        : patch(`/orgs/${orgSlug}/teams/${(team as TeamRecord).id}`, body);
    },
    onSuccess: () => {
      toast.success(isNew ? t("org.teamCreatedToast") : t("org.teamSavedToast"));
      invalidate();
      onClose();
    },
    onError: (err) => apiToast(err),
  });

  const addMember = useMutation({
    mutationFn: (userId: string) => post(`/orgs/${orgSlug}/teams/${(team as TeamRecord).id}/members`, { user_id: userId }),
    onSuccess: () => {
      toast.success(t("common.saved"));
      invalidate();
    },
    onError: (err) => apiToast(err),
  });

  const removeTeamMember = useMutation({
    mutationFn: (userId: string) => del(`/orgs/${orgSlug}/teams/${(team as TeamRecord).id}/members/${userId}`),
    onSuccess: () => {
      toast.success(t("common.deleted"));
      invalidate();
    },
    onError: (err) => apiToast(err),
  });

  const currentMembers = data?.members ?? [];
  const memberIds = new Set(currentMembers.map((m) => m.user_id));
  const addable = (members.data ?? []).filter((m) => !memberIds.has(m.user_id ?? m.id) && m.role !== "owner");

  return (
    <Dialog open onClose={onClose} className="max-w-xl">
      <DialogHeader>
        <DialogTitle>{isNew ? t("org.createTeamTitle") : t("org.editTeamTitle")}</DialogTitle>
      </DialogHeader>
      <div className="grid gap-3">
        <Field label={t("org.teamNameLabel")} required>
          <Input value={name} onChange={(e) => setName(e.target.value)} />
        </Field>
        <Field label={t("org.teamDescLabel")}>
          <Textarea value={description} onChange={(e) => setDescription(e.target.value)} />
        </Field>
        <Field label={t("org.teamColorLabel")}>
          <div className="flex flex-wrap gap-1.5">
            {TEAM_COLORS.map((c) => (
              <button
                key={c}
                type="button"
                aria-label={c}
                onClick={() => setColor(c)}
                className={cn("h-6 w-6 rounded-full border-2", color === c ? "scale-110 border-foreground" : "border-transparent")}
                style={{ backgroundColor: c }}
              />
            ))}
          </div>
        </Field>
        <Field label={t("org.teamManagerLabel")}>
          <Select value={managerId} onChange={(e) => setManagerId(e.target.value)}>
            <option value="">{t("org.noManager")}</option>
            {(members.data ?? []).map((m) => (
              <option key={m.user_id ?? m.id} value={m.user_id ?? m.id}>{m.full_name || m.email}</option>
            ))}
          </Select>
        </Field>

        {!isNew && data && (
          <div className="space-y-2 rounded-md border p-3">
            <div className="flex items-center justify-between">
              <span className="text-xs font-semibold">{t("dashboard.membersLabel")}</span>
              <Badge variant="secondary">{t("org.membersCountLabel", { n: data.member_count ?? currentMembers.length })}</Badge>
            </div>
            <ul className="divide-y rounded-md border">
              {currentMembers.map((m) => (
                <li key={m.user_id} className="flex items-center justify-between px-2 py-1.5 text-sm">
                  <span className="min-w-0 truncate">{m.full_name || m.email}</span>
                  <button
                    type="button"
                    aria-label={t("org.removeMemberBtn")}
                    className="rounded p-1 text-muted-foreground hover:bg-accent hover:text-destructive"
                    disabled={removeTeamMember.isPending}
                    onClick={() => removeTeamMember.mutate(m.user_id)}
                  >
                    <X className="h-3.5 w-3.5" />
                  </button>
                </li>
              ))}
              {currentMembers.length === 0 && <li className="px-2 py-2 text-sm text-muted-foreground">{t("common.none")}</li>}
            </ul>
            <div className="flex items-end gap-2">
              <div className="flex-1">
                <Field label={t("org.addMemberLabel")}>
                  <Select id="team-add-member" value="" disabled={addable.length === 0} onChange={(e) => e.target.value && addMember.mutate(e.target.value)}>
                    <option value="">{t("org.addMemberLabel")}</option>
                    {addable.map((m) => (
                      <option key={m.user_id ?? m.id} value={m.user_id ?? m.id}>{m.full_name || m.email}</option>
                    ))}
                  </Select>
                </Field>
              </div>
            </div>
          </div>
        )}

        <div className="space-y-3 rounded-md border p-3">
          <span className="text-xs font-semibold">{t("org.rrConfigLabel")}</span>
          <div className="grid gap-3 sm:grid-cols-2">
            <Field label={t("org.rrWindowLabel")}>
              <Input type="number" min={1} value={windowDays} onChange={(e) => setWindowDays(e.target.value)} />
            </Field>
            <Field label={t("org.rrMaxLabel")}>
              <Input type="number" min={1} value={maxPerPeriod} onChange={(e) => setMaxPerPeriod(e.target.value)} placeholder="—" />
            </Field>
          </div>
          {!isNew && currentMembers.length > 0 && (
            <div>
              <span className="text-xs font-medium text-muted-foreground">{t("org.rrWeightsLabel")}</span>
              <div className="mt-2 grid gap-2 sm:grid-cols-2">
                {currentMembers.map((m) => (
                  <div key={m.user_id} className="flex items-center gap-2">
                    <span className="min-w-0 flex-1 truncate text-sm">{m.full_name || m.email}</span>
                    <Input
                      type="number"
                      min={0}
                      className="h-8 w-20"
                      aria-label={`${t("org.weightLabel")} — ${m.full_name || m.email}`}
                      value={weights[m.user_id] ?? 1}
                      onChange={(e) => setWeights({ ...weights, [m.user_id]: Number.parseInt(e.target.value, 10) || 0 })}
                    />
                  </div>
                ))}
              </div>
            </div>
          )}
        </div>
      </div>
      <DialogFooter>
        <Button variant="outline" onClick={onClose}>{t("common.cancel")}</Button>
        <Button loading={save.isPending} disabled={!name.trim()} onClick={() => save.mutate()}>
          {t("common.save")}
        </Button>
      </DialogFooter>
    </Dialog>
  );
}

export function OrgTeams() {
  const { t } = useTranslation();
  const { orgSlug } = useParams<{ orgSlug: string }>();
  const qc = useQueryClient();
  const apiToast = useApiToast();
  const [dialogTeam, setDialogTeam] = React.useState<TeamRecord | "new" | null>(null);
  const [pendingDelete, setPendingDelete] = React.useState<TeamRecord | null>(null);

  const teams = useQuery({
    queryKey: ["org-teams", orgSlug],
    queryFn: async () => listOf<TeamRecord>(await get<TeamRecord[] | { items?: TeamRecord[] }>(`/orgs/${orgSlug}/teams`)),
  });
  useUnauthorizedGuard(teams.error);

  const remove = useMutation({
    mutationFn: (id: string) => del(`/orgs/${orgSlug}/teams/${id}`),
    onSuccess: () => {
      toast.success(t("org.teamDeletedToast"));
      setPendingDelete(null);
      void qc.invalidateQueries({ queryKey: ["org-teams", orgSlug] });
    },
    onError: (err) => apiToast(err),
  });

  const items = teams.data ?? [];

  return (
    <div>
      <PageHeader
        title={t("org.teamsTitle")}
        actions={
          <Button size="sm" onClick={() => setDialogTeam("new")}>
            <Plus className="h-4 w-4" />{t("org.createTeamBtn")}
          </Button>
        }
      />

      {teams.isLoading ? (
        <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-3">
          {Array.from({ length: 3 }).map((_, i) => <Skeleton key={i} className="h-32" />)}
        </div>
      ) : items.length === 0 ? (
        <EmptyState
          icon={<Building2 className="h-8 w-8" />}
          title={t("org.teamsEmpty")}
          action={<Button size="sm" onClick={() => setDialogTeam("new")}><Plus className="h-4 w-4" />{t("org.createTeamBtn")}</Button>}
        />
      ) : (
        <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-3">
          {items.map((team) => (
            <Card key={team.id}>
              <CardHeader className="pb-2">
                <div className="flex items-start justify-between gap-2">
                  <div className="flex min-w-0 items-center gap-2">
                    <span
                      className="h-3 w-3 shrink-0 rounded-full"
                      style={{ backgroundColor: team.color && HEX_RE.test(team.color) ? team.color : "hsl(var(--primary))" }}
                    />
                    <CardTitle className="truncate text-sm">{team.name}</CardTitle>
                  </div>
                  <Button size="sm" variant="ghost" aria-label={t("common.edit")} onClick={() => setDialogTeam(team)}>
                    {t("common.edit")}
                  </Button>
                </div>
                {team.description && <CardDescription className="line-clamp-2">{team.description}</CardDescription>}
              </CardHeader>
              <CardContent className="flex flex-wrap items-center gap-2 text-xs text-muted-foreground">
                <Badge variant="secondary">{t("org.membersCountLabel", { n: team.member_count ?? (team.members?.length ?? 0) })}</Badge>
                <span>{t("org.teamManagerLabel")}: {team.manager_name || t("org.noManager")}</span>
                <span className="ml-auto">
                  {t("org.eventTypesCount", { n: team.event_type_count ?? 0 })}
                </span>
              </CardContent>
            </Card>
          ))}
        </div>
      )}

      {dialogTeam && <TeamDialog orgSlug={orgSlug ?? ""} team={dialogTeam} onClose={() => setDialogTeam(null)} />}

      <ConfirmDialog
        open={pendingDelete !== null}
        onClose={() => setPendingDelete(null)}
        title={t("org.deleteTeamTitle")}
        description={t("org.deleteTeamDesc", { name: pendingDelete?.name ?? "" })}
        confirmLabel={t("common.delete")}
        destructive
        loading={remove.isPending}
        onConfirm={() => pendingDelete && remove.mutate(pendingDelete.id)}
      />
    </div>
  );
}

/* ===================== shared calendar ===================== */

export function OrgCalendar() {
  const { t } = useTranslation();
  const qc = useQueryClient();
  const apiToast = useApiToast();
  const { orgSlug } = useParams<{ orgSlug: string }>();
  const [month, setMonth] = React.useState(() => new Date());
  const [host, setHost] = React.useState("");
  const [selectedDay, setSelectedDay] = React.useState<Date | null>(null);
  const [moveTarget, setMoveTarget] = React.useState<MoveTarget | null>(null);

  const move = useMutation({
    mutationFn: ({ id, newStart }: { id: string; newStart: string }) =>
      post(`/bookings/${id}/reschedule`, { new_start: newStart }),
    onSuccess: () => {
      toast.success(t("dashboard.rescheduledToast"));
      void qc.invalidateQueries({ queryKey: ["org-calendar"] });
      void qc.invalidateQueries({ queryKey: ["calendar"] });
    },
    onError: (err) => apiToast(err),
  });

  const cal = useQuery({
    queryKey: ["org-calendar", orgSlug, monthParam(month)],
    queryFn: () => get<{ bookings?: CalBooking[] | null }>("/calendar", { org_slug: orgSlug, month: monthParam(month) }),
  });
  useUnauthorizedGuard(cal.error);

  const members = useQuery({
    queryKey: ["org-members", orgSlug],
    queryFn: async () => listOf<OrgMember>(await get<OrgMember[] | { items?: OrgMember[] }>(`/orgs/${orgSlug}/members`)),
  });
  useUnauthorizedGuard(members.error);

  const allBookings = cal.data?.bookings ?? [];
  const bookings = host ? allBookings.filter((b) => b.host_id === host) : allBookings;

  const hostName = (id: string | null | undefined): string => {
    if (!id) return "—";
    const m = (members.data ?? []).find((x) => (x.user_id ?? x.id) === id);
    return m ? m.full_name || m.email : t("org.fallbackHost", { id: id.slice(0, 8) });
  };

  const selectedBookings = selectedDay
    ? bookings.filter((b) => {
        const d = new Date(b.starts_at);
        return d.getFullYear() === selectedDay.getFullYear() && d.getMonth() === selectedDay.getMonth() && d.getDate() === selectedDay.getDate();
      })
    : [];

  const dayFmt = new Intl.DateTimeFormat(undefined, { weekday: "long", month: "long", day: "numeric" });

  if (cal.isLoading) {
    return (
      <div>
        <PageHeader title={t("org.calendarTitle")} />
        <Skeleton className="h-[480px]" />
      </div>
    );
  }

  return (
    <div>
      <PageHeader
        title={t("org.calendarTitle")}
        actions={
          <>
            <Select className="w-52" value={host} onChange={(e) => setHost(e.target.value)} aria-label={t("org.hostFilterAll")}>
              <option value="">{t("org.hostFilterAll")}</option>
              {(members.data ?? []).map((m) => (
                <option key={m.user_id ?? m.id} value={m.user_id ?? m.id}>{m.full_name || m.email}</option>
              ))}
            </Select>
            <Button variant="outline" size="icon" aria-label={t("dashboard.calPrev")} onClick={() => setMonth((m) => monthParamShift(m, -1))}>
              <ChevronLeft className="h-4 w-4" />
            </Button>
            <Button variant="outline" size="sm" onClick={() => setMonth(new Date())}>{t("dashboard.calToday")}</Button>
            <Button variant="outline" size="icon" aria-label={t("dashboard.calNext")} onClick={() => setMonth((m) => monthParamShift(m, 1))}>
              <ChevronRight className="h-4 w-4" />
            </Button>
          </>
        }
      />

      <CalendarGrid
        month={month}
        bookings={bookings}
        selectedDay={selectedDay}
        onDayClick={(d) => setSelectedDay(d)}
        onMoveBooking={(b, day) => setMoveTarget({ booking: b, day })}
      />

      <MoveBookingDialog
        target={moveTarget}
        pending={move.isPending}
        onClose={() => setMoveTarget(null)}
        onConfirm={(target) =>
          move.mutate(
            { id: target.booking.id, newStart: movedStartsAt(target.booking, target.day) },
            { onSettled: () => setMoveTarget(null) },
          )
        }
      />

      {selectedDay && (
        <Card className="mt-4">
          <CardHeader className="flex-row items-center justify-between space-y-0">
            <CardTitle className="text-sm">{t("dashboard.calDaySchedule", { date: dayFmt.format(selectedDay) })}</CardTitle>
            <Button size="sm" variant="ghost" onClick={() => setSelectedDay(null)}><X className="h-3.5 w-3.5" /></Button>
          </CardHeader>
          <CardContent>
            {selectedBookings.length === 0 ? (
              <p className="py-2 text-center text-sm text-muted-foreground">{t("dashboard.calDayEmpty")}</p>
            ) : (
              <ul className="space-y-2">
                {selectedBookings
                  .slice()
                  .sort((a, b) => a.starts_at.localeCompare(b.starts_at))
                  .map((b) => (
                    <li key={b.id} className="flex items-center justify-between gap-2 rounded-md border p-2 text-sm">
                      <div className="min-w-0">
                        <div className="truncate font-medium">{b.title}</div>
                        <div className="text-xs text-muted-foreground">
                          {new Date(b.starts_at).toLocaleTimeString(undefined, { hour: "2-digit", minute: "2-digit" })} · {hostName(b.host_id)}
                        </div>
                      </div>
                    </li>
                  ))}
              </ul>
            )}
          </CardContent>
        </Card>
      )}
    </div>
  );
}

function monthParamShift(d: Date, delta: number): Date {
  return new Date(d.getFullYear(), d.getMonth() + delta, 1);
}

/* ===================== branding ===================== */

export function OrgBranding() {
  const { t } = useTranslation();
  const { orgSlug } = useParams<{ orgSlug: string }>();
  const qc = useQueryClient();
  const apiToast = useApiToast();
  const [form, setForm] = React.useState<Partial<OrgRecord>>({});

  const org = useQuery({ queryKey: ["org", orgSlug], queryFn: () => get<OrgRecord>(`/orgs/${orgSlug}`) });
  useUnauthorizedGuard(org.error);

  React.useEffect(() => {
    if (org.data) setForm({ ...org.data });
  }, [org.data]);

  const set = (k: keyof OrgRecord, v: string) => setForm((f) => ({ ...f, [k]: v }));

  const save = useMutation({
    mutationFn: () =>
      patch(`/orgs/${orgSlug}`, {
        name: form.name ?? "",
        description: form.description ?? null,
        logo_url: form.logo_url ?? null,
        brand_color: form.brand_color ?? null,
        secondary_color: form.secondary_color ?? null,
        favicon_url: form.favicon_url ?? null,
        custom_domain: form.custom_domain ?? null,
      }),
    onSuccess: () => {
      toast.success(t("org.brandingSavedToast"));
      void qc.invalidateQueries({ queryKey: ["org", orgSlug] });
    },
    onError: (err) => apiToast(err),
  });

  if (org.isLoading) return <Spinner />;

  const primary = form.brand_color && HEX_RE.test(form.brand_color) ? form.brand_color : "hsl(var(--primary))";

  return (
    <div className="max-w-3xl space-y-5">
      <PageHeader
        title={t("org.brandingTitle")}
        actions={<Button size="sm" loading={save.isPending} onClick={() => save.mutate()}>{t("common.save")}</Button>}
      />

      <Card>
        <CardContent className="grid gap-4 pt-5 sm:grid-cols-2">
          <Field label={t("org.orgNameLabel")} required>
            <Input value={form.name ?? ""} onChange={(e) => set("name", e.target.value)} />
          </Field>
          <Field label={t("org.customDomainLabel")}>
            <Input value={form.custom_domain ?? ""} onChange={(e) => set("custom_domain", e.target.value)} placeholder="book.example.com" />
          </Field>
          <div className="sm:col-span-2">
            <Field label={t("org.orgDescLabel")}>
              <Textarea value={form.description ?? ""} onChange={(e) => set("description", e.target.value)} />
            </Field>
          </div>
          <Field label={t("org.logoUrlLabel")}>
            <Input value={form.logo_url ?? ""} onChange={(e) => set("logo_url", e.target.value)} placeholder="https://…" />
          </Field>
          <Field label={t("org.faviconUrlLabel")}>
            <Input value={form.favicon_url ?? ""} onChange={(e) => set("favicon_url", e.target.value)} placeholder="https://…" />
          </Field>
          <Field label={t("org.primaryColorLabel")}>
            <Input type="color" className="h-9 w-24 p-1" value={form.brand_color ?? "#4f46e5"} onChange={(e) => set("brand_color", e.target.value)} />
          </Field>
          <Field label={t("org.secondaryColorLabel")}>
            <Input type="color" className="h-9 w-24 p-1" value={form.secondary_color ?? "#0f172a"} onChange={(e) => set("secondary_color", e.target.value)} />
          </Field>
        </CardContent>
      </Card>

      <Card>
        <CardHeader><CardTitle className="text-sm">{t("org.previewTitle")}</CardTitle></CardHeader>
        <CardContent>
          <div className="overflow-hidden rounded-lg border">
            <div className="flex h-12 items-center gap-2 border-b px-4" style={{ borderBottomColor: primary }}>
              <div className="flex h-7 w-7 items-center justify-center rounded-md text-xs font-bold text-white" style={{ backgroundColor: primary }}>
                {(form.name ?? "A").slice(0, 1).toUpperCase()}
              </div>
              <span className="font-semibold">{form.name || "Organization"}</span>
              <span className="ml-auto text-2xs" style={{ color: form.secondary_color ?? "hsl(var(--muted-foreground))" }}>
                {form.custom_domain || "aetherschedule.app"}
              </span>
            </div>
            <div className="p-4">
              <div className="h-2 w-24 rounded" style={{ backgroundColor: primary }} />
              <div className="mt-2 h-2 w-40 rounded bg-muted" />
              <div className="mt-4 h-8 w-28 rounded-md text-center text-xs leading-8 text-white" style={{ backgroundColor: primary }}>
                09:00
              </div>
            </div>
          </div>
        </CardContent>
      </Card>
    </div>
  );
}

/* ===================== settings ===================== */

export function OrgSettings() {
  const { t } = useTranslation();
  const { orgSlug } = useParams<{ orgSlug: string }>();
  const qc = useQueryClient();
  const apiToast = useApiToast();
  const navigate = useNavigate();
  const [form, setForm] = React.useState<Partial<OrgRecord>>({});
  const [deleteOpen, setDeleteOpen] = React.useState(false);
  const [confirmSlug, setConfirmSlug] = React.useState("");
  const [secDraft, setSecDraft] = React.useState<{
    require_2fa: boolean;
    ip_allowlist: string;
    session_max_days: string;
    audit_retention_days: string;
    data_retention_days: string;
  } | null>(null);

  const org = useQuery({ queryKey: ["org", orgSlug], queryFn: () => get<OrgRecord>(`/orgs/${orgSlug}`) });
  useUnauthorizedGuard(org.error);

  const onboarding = useQuery({
    queryKey: ["org-onboarding", orgSlug],
    queryFn: async () => listOf<OnboardingStep>(await get<OnboardingStep[] | { items?: OnboardingStep[] }>(`/orgs/${orgSlug}/onboarding`)),
  });
  useUnauthorizedGuard(onboarding.error);

  // Org security policy (GET/PATCH /orgs/<slug>/security) — owner + org_admin.
  const security = useQuery({
    queryKey: ["org-security", orgSlug],
    queryFn: () => get<OrgSecurityPolicy>(`/orgs/${orgSlug}/security`),
    retry: false,
  });
  useUnauthorizedGuard(security.error);
  const securityDenied = security.error instanceof ApiError && security.error.status === 403;

  React.useEffect(() => {
    const s = security.data;
    if (!s) return;
    setSecDraft({
      require_2fa: s.require_2fa,
      ip_allowlist: (s.ip_allowlist ?? []).join("\n"),
      session_max_days: String(s.session_max_days),
      audit_retention_days: String(s.audit_retention_days),
      data_retention_days: String(s.data_retention_days),
    });
  }, [security.data]);

  React.useEffect(() => {
    if (org.data) setForm({ ...org.data });
  }, [org.data]);

  const save = useMutation({
    mutationFn: () =>
      patch(`/orgs/${orgSlug}`, {
        timezone: form.timezone ?? "UTC",
        locale: form.locale ?? "en",
        week_start: form.week_start ?? 1,
        currency: form.currency ?? "USD",
      }),
    onSuccess: () => {
      toast.success(t("org.settingsSavedToast"));
      void qc.invalidateQueries({ queryKey: ["org", orgSlug] });
    },
    onError: (err) => apiToast(err),
  });

  const myRole = org.data?.my_role ?? null;
  const canToggle2fa = myRole === "owner" || myRole === "org_admin";

  const saveSecurity = useMutation({
    mutationFn: async () => {
      const draft = secDraft;
      if (!draft) throw new Error(t("common.error"));
      const sessionDays = Number.parseInt(draft.session_max_days, 10);
      if (!Number.isInteger(sessionDays) || sessionDays < 1 || sessionDays > 365) {
        throw new Error(t("org.securitySessionRange"));
      }
      const auditDays = Number.parseInt(draft.audit_retention_days, 10);
      if (!Number.isInteger(auditDays) || auditDays < 1 || auditDays > 3650) {
        throw new Error(t("org.securityAuditRange"));
      }
      const dataDays = Number.parseInt(draft.data_retention_days, 10);
      if (!Number.isInteger(dataDays) || dataDays < 0 || dataDays > 3650) {
        throw new Error(t("org.securityDataRange"));
      }
      const body: Record<string, unknown> = {
        session_max_days: sessionDays,
        audit_retention_days: auditDays,
        data_retention_days: dataDays,
        ip_allowlist: draft.ip_allowlist.split("\n").map((c) => c.trim()).filter(Boolean),
      };
      // require_2fa is 403-restricted server-side to owner/org_admin — never
      // send it from a weaker role or the whole PATCH would be rejected.
      if (canToggle2fa) body.require_2fa = draft.require_2fa;
      return patch<OrgSecurityPolicy>(`/orgs/${orgSlug}/security`, body);
    },
    onSuccess: () => {
      toast.success(t("org.securitySavedToast"));
      void qc.invalidateQueries({ queryKey: ["org-security", orgSlug] });
    },
    onError: (err) => apiToast(err),
  });

  const exportAudit = async (format: "csv" | "json") => {
    try {
      await downloadRaw(
        `/orgs/${orgSlug}/audit/export`,
        { format },
        `org-${orgSlug}-audit.${format}`,
        format === "csv" ? "text/csv" : "application/json",
      );
    } catch (err) {
      apiToast(err, t("org.exportFailed"));
    }
  };

  const removeOrg = useMutation({
    mutationFn: () => del(`/orgs/${orgSlug}`),
    onSuccess: () => {
      toast.success(t("org.orgDeletedToast"));
      void qc.invalidateQueries({ queryKey: ["orgs"] });
      navigate("/dashboard");
    },
    onError: (err) => apiToast(err),
  });

  if (org.isLoading) return <Spinner />;

  const isOwner = org.data?.my_role === "owner";
  const steps = onboarding.data ?? [];
  const zones = timezoneList();

  return (
    <div className="max-w-3xl space-y-5">
      <PageHeader title={t("org.orgSettingsTitle")} description={org.data?.name} />

      <Card>
        <CardContent className="grid gap-4 pt-5 sm:grid-cols-2">
          <Field label={t("common.timezone")}>
            <Select value={form.timezone ?? "UTC"} onChange={(e) => setForm((f) => ({ ...f, timezone: e.target.value }))}>
              {zones.map((z) => <option key={z} value={z}>{z}</option>)}
            </Select>
          </Field>
          <Field label={t("common.language")}>
            <Select value={form.locale ?? "en"} onChange={(e) => setForm((f) => ({ ...f, locale: e.target.value }))}>
              <option value="en">English</option>
              <option value="zh-hans">简体中文</option>
              <option value="es">Español</option>
              <option value="fr">Français</option>
              <option value="de">Deutsch</option>
              <option value="ja">日本語</option>
            </Select>
          </Field>
          <Field label={t("dashboard.weekStartLabel")}>
            <Select
              value={String(form.week_start ?? 1)}
              onChange={(e) => setForm((f) => ({ ...f, week_start: Number.parseInt(e.target.value, 10) }))}
            >
              <option value="0">{t("dashboard.weekSun")}</option>
              <option value="1">{t("dashboard.weekMon")}</option>
              <option value="6">{t("dashboard.weekSat")}</option>
            </Select>
          </Field>
          <Field label="Currency">
            <Select value={form.currency ?? "USD"} onChange={(e) => setForm((f) => ({ ...f, currency: e.target.value }))}>
              {["USD", "EUR", "GBP", "CNY", "JPY", "AUD", "CAD"].map((c) => <option key={c} value={c}>{c}</option>)}
            </Select>
          </Field>
          <div className="sm:col-span-2">
            <Button loading={save.isPending} onClick={() => save.mutate()}>{t("common.save")}</Button>
          </div>
        </CardContent>
      </Card>

      <Card>
        <CardHeader>
          <CardTitle className="text-sm">{t("org.securityTitle")}</CardTitle>
          <CardDescription>{t("org.securityDesc")}</CardDescription>
        </CardHeader>
        <CardContent className="space-y-4">
          {security.isLoading ? (
            <Spinner />
          ) : security.error && !securityDenied ? (
            <p className="text-sm text-destructive">{security.error instanceof Error ? security.error.message : t("common.error")}</p>
          ) : securityDenied || !secDraft ? (
            <p className="text-sm text-muted-foreground">{t("org.securityNoPermission")}</p>
          ) : (
            <>
              <div className="flex items-center justify-between gap-3">
                <div>
                  <p className="text-sm font-medium">{t("org.securityRequire2fa")}</p>
                  <p className="text-2xs text-muted-foreground">{t("org.securityRequire2faHint")}</p>
                </div>
                <Switch
                  checked={secDraft.require_2fa}
                  disabled={!canToggle2fa || saveSecurity.isPending}
                  onChange={(v) => setSecDraft({ ...secDraft, require_2fa: v })}
                />
              </div>
              {!canToggle2fa && (
                <p className="text-2xs text-muted-foreground">{t("org.securityRoleHint")}</p>
              )}
              <div className="grid gap-4 sm:grid-cols-3">
                <Field label={t("org.securitySessionDays")} hint={t("org.securitySessionDaysHint")}>
                  <Input
                    type="number"
                    min={1}
                    max={365}
                    value={secDraft.session_max_days}
                    onChange={(e) => setSecDraft({ ...secDraft, session_max_days: e.target.value })}
                  />
                </Field>
                <Field label={t("org.securityAuditRetention")} hint={t("org.securityAuditRetentionHint")}>
                  <Input
                    type="number"
                    min={1}
                    max={3650}
                    value={secDraft.audit_retention_days}
                    onChange={(e) => setSecDraft({ ...secDraft, audit_retention_days: e.target.value })}
                  />
                </Field>
                <Field label={t("org.securityDataRetention")} hint={t("org.securityDataRetentionHint")}>
                  <Input
                    type="number"
                    min={0}
                    max={3650}
                    value={secDraft.data_retention_days}
                    onChange={(e) => setSecDraft({ ...secDraft, data_retention_days: e.target.value })}
                  />
                </Field>
              </div>
              <Field label={t("org.securityAllowlist")} hint={t("org.securityAllowlistHint")}>
                <Textarea
                  rows={4}
                  className="font-mono text-xs"
                  placeholder={"203.0.113.0/24\n198.51.100.7/32"}
                  value={secDraft.ip_allowlist}
                  onChange={(e) => setSecDraft({ ...secDraft, ip_allowlist: e.target.value })}
                />
              </Field>
              <div className="flex flex-wrap items-center gap-2">
                <Button size="sm" loading={saveSecurity.isPending} onClick={() => saveSecurity.mutate()}>
                  {t("common.save")}
                </Button>
                <span className="mx-1 h-5 w-px bg-border" aria-hidden />
                <Button size="sm" variant="outline" onClick={() => void exportAudit("csv")}>
                  <Download className="h-4 w-4" />{t("org.auditExportCsv")}
                </Button>
                <Button size="sm" variant="outline" onClick={() => void exportAudit("json")}>
                  <FileJson className="h-4 w-4" />{t("org.auditExportJson")}
                </Button>
              </div>
            </>
          )}
        </CardContent>
      </Card>

      <Card>
        <CardHeader className="flex-row items-center justify-between space-y-0">
          <CardTitle className="text-sm">{t("org.onboardingTitle")}</CardTitle>
          <Button size="sm" variant="ghost" loading={onboarding.isFetching} onClick={() => onboarding.refetch()}>
            <RefreshCw className="h-3.5 w-3.5" />{t("org.onboardingRefresh")}
          </Button>
        </CardHeader>
        <CardContent>
          {steps.length === 0 ? (
            <p className="text-sm text-muted-foreground">{t("org.onboardingEmpty")}</p>
          ) : (
            <ul className="space-y-2">
              {steps.map((s) => (
                <li key={s.key} className="flex items-center justify-between gap-2 text-sm">
                  <span className="flex min-w-0 items-center gap-2">
                    {s.done
                      ? <CheckCircle2 className="h-4 w-4 shrink-0 text-emerald-500" />
                      : <span className="h-4 w-4 shrink-0 rounded-full border border-muted-foreground/40" />}
                    <span className={cn("truncate", s.done && "text-muted-foreground line-through")}>{s.label}</span>
                  </span>
                  {!s.done && s.action_url && (
                    <Link to={s.action_url} className="shrink-0 text-xs text-primary hover:underline">
                      {t("org.goStepBtn")} →
                    </Link>
                  )}
                </li>
              ))}
            </ul>
          )}
          {steps.length > 0 && steps.every((s) => s.done) && (
            <Badge variant="success" className="mt-3">{t("org.onboardingDone")}</Badge>
          )}
        </CardContent>
      </Card>

      <Card className="border-destructive/40">
        <CardHeader>
          <CardTitle className="text-sm text-destructive">{t("org.dangerTitle")}</CardTitle>
        </CardHeader>
        <CardContent>
          <Button variant="destructive" size="sm" disabled={!isOwner} onClick={() => setDeleteOpen(true)}>
            <Trash2 className="h-4 w-4" />{t("org.deleteOrgBtn")}
          </Button>
          {!isOwner && <p className="mt-2 text-2xs text-muted-foreground">{t("org.roleOwner")} only</p>}
        </CardContent>
      </Card>

      <Dialog open={deleteOpen} onClose={() => setDeleteOpen(false)} className="max-w-sm">
        <DialogHeader>
          <DialogTitle>{t("org.deleteOrgTitle")}</DialogTitle>
          <DialogDescription>{t("org.deleteOrgDesc", { slug: orgSlug ?? "" })}</DialogDescription>
        </DialogHeader>
        <Field label={t("org.deleteOrgInputLabel")} required>
          <Input value={confirmSlug} onChange={(e) => setConfirmSlug(e.target.value)} placeholder={orgSlug} />
        </Field>
        <DialogFooter>
          <Button variant="outline" onClick={() => setDeleteOpen(false)}>{t("common.cancel")}</Button>
          <Button
            variant="destructive"
            loading={removeOrg.isPending}
            disabled={confirmSlug !== orgSlug}
            onClick={() => removeOrg.mutate()}
          >
            {t("org.deleteOrgConfirmBtn")}
          </Button>
        </DialogFooter>
      </Dialog>
    </div>
  );
}

/* ===================== audit log ===================== */

export function OrgAudit() {
  const { t } = useTranslation();
  const { orgSlug } = useParams<{ orgSlug: string }>();
  const apiToast = useApiToast();
  const [filters, setFilters] = React.useState({ action: "", q: "", from: "", to: "", page: 1 });
  const [qInput, setQInput] = React.useState("");
  const [selected, setSelected] = React.useState<AuditEntry | null>(null);

  React.useEffect(() => {
    const id = window.setTimeout(() => setFilters((f) => (f.q === qInput ? f : { ...f, q: qInput, page: 1 })), 300);
    return () => window.clearTimeout(id);
  }, [qInput]);

  const audit = useQuery({
    queryKey: ["org-audit", orgSlug, filters],
    queryFn: () =>
      get<Page<AuditEntry>>(`/orgs/${orgSlug}/audit`, {
        action: filters.action || undefined,
        q: filters.q || undefined,
        date_from: filters.from || undefined,
        date_to: filters.to || undefined,
        page: filters.page,
        page_size: 25,
      }),
  });
  useUnauthorizedGuard(audit.error);

  const items = audit.data?.items ?? [];
  const actions = Array.from(new Set(items.map((e) => e.action))).sort();

  const exportCsv = async () => {
    try {
      // Streaming export endpoint (capped at 50k rows) — the list endpoint
      // only returns the current page as JSON, it cannot produce a file.
      await downloadRaw(`/orgs/${orgSlug}/audit/export`, { format: "csv" }, "org-audit.csv", "text/csv");
      toast.success(t("dashboard.exportReadyToast"));
    } catch (err) {
      apiToast(err, t("org.exportFailed"));
    }
  };

  return (
    <div>
      <PageHeader
        title={t("org.auditTitle")}
        actions={
          <Button variant="outline" size="sm" onClick={() => void exportCsv()}>
            <Download className="h-4 w-4" />{t("org.auditExportCsv")}
          </Button>
        }
      />

      <div className="mb-3 grid gap-2 sm:grid-cols-2 lg:grid-cols-4">
        <Select value={filters.action} onChange={(e) => setFilters((f) => ({ ...f, action: e.target.value, page: 1 }))} aria-label={t("org.auditColAction")}>
          <option value="">{t("org.auditActionAll")}</option>
          {actions.map((a) => <option key={a} value={a}>{a}</option>)}
        </Select>
        <Input type="search" placeholder={t("org.auditActorSearch")} value={qInput} onChange={(e) => setQInput(e.target.value)} />
        <Input type="date" aria-label={t("dashboard.filterFrom")} value={filters.from} onChange={(e) => setFilters((f) => ({ ...f, from: e.target.value, page: 1 }))} />
        <Input type="date" aria-label={t("dashboard.filterTo")} value={filters.to} onChange={(e) => setFilters((f) => ({ ...f, to: e.target.value, page: 1 }))} />
      </div>

      <DataTable<AuditEntry>
        columns={[
          { key: "time", header: t("org.auditColTime"), render: (e) => <span className="text-sm text-muted-foreground">{formatDateTime(e.created_at)}</span> },
          { key: "action", header: t("org.auditColAction"), render: (e) => <Badge variant="outline">{e.action}</Badge> },
          { key: "actor", header: t("org.auditColActor"), render: (e) => <span className="text-sm">{e.actor_email || "—"}</span> },
          { key: "target", header: t("org.auditColTarget"), render: (e) => <span className="text-sm text-muted-foreground">{e.target || "—"}</span> },
        ]}
        rows={items}
        loading={audit.isLoading}
        rowKey={(e) => e.id}
        onRowClick={(e) => setSelected(e)}
        page={audit.data?.page}
        pages={audit.data?.pages}
        total={audit.data?.total}
        onPageChange={(p) => setFilters((f) => ({ ...f, page: p }))}
        empty={<EmptyState icon={<FileJson className="h-8 w-8" />} title={t("org.auditEmpty")} />}
      />

      {selected && (
        <Card className="mt-4">
          <CardHeader className="flex-row items-center justify-between space-y-0">
            <CardTitle className="text-sm">{t("org.auditMetadata")} — {selected.action}</CardTitle>
            <Button size="sm" variant="ghost" onClick={() => setSelected(null)}><X className="h-3.5 w-3.5" /></Button>
          </CardHeader>
          <CardContent>
            <pre className="max-h-64 overflow-auto rounded-md bg-muted p-3 text-xs">
              {JSON.stringify(selected.metadata ?? {}, null, 2)}
            </pre>
          </CardContent>
        </Card>
      )}
    </div>
  );
}

/* ===================== export ===================== */

export function OrgExport() {
  const { t } = useTranslation();
  const { orgSlug } = useParams<{ orgSlug: string }>();
  const apiToast = useApiToast();

  const exportOrg = useMutation({
    mutationFn: async () => {
      const data = await get<unknown>(`/orgs/${orgSlug}/export`);
      downloadFile(`${orgSlug}-export.json`, JSON.stringify(data, null, 2), "application/json");
    },
    onSuccess: () => toast.success(t("org.exportReadyToast")),
    onError: (err) => apiToast(err, t("org.exportFailed")),
  });

  const reports = useQuery({
    queryKey: ["org-reports", orgSlug],
    queryFn: () => get<Page<GeneratedReport>>("/reports/generated", { org_slug: orgSlug, page: 1, page_size: 50 }),
  });
  useUnauthorizedGuard(reports.error);

  const downloadReport = async (r: GeneratedReport) => {
    try {
      if (r.file_url) {
        window.open(r.file_url, "_blank");
        return;
      }
      await downloadRaw(`/reports/generated/${r.id}/download`, {}, `${r.kind ?? "report"}-${r.id}.json`);
      toast.success(t("org.exportReadyToast"));
    } catch (err) {
      apiToast(err, t("org.exportFailed"));
    }
  };

  return (
    <div className="space-y-5">
      <PageHeader
        title={t("org.exportTitle")}
        description={t("org.exportDesc")}
        actions={
          <Button size="sm" loading={exportOrg.isPending} onClick={() => exportOrg.mutate()}>
            <Download className="h-4 w-4" />{t("org.exportBtn")}
          </Button>
        }
      />

      <Card>
        <CardHeader><CardTitle className="text-sm">{t("org.reportsTitle")}</CardTitle></CardHeader>
        <CardContent>
          {reports.isLoading ? (
            <Skeleton className="h-32" />
          ) : (reports.data?.items ?? []).length === 0 ? (
            <p className="py-4 text-center text-sm text-muted-foreground">{t("org.reportsEmpty")}</p>
          ) : (
            <ul className="divide-y rounded-md border">
              {(reports.data?.items ?? []).map((r) => (
                <li key={r.id} className="flex items-center justify-between gap-2 px-3 py-2 text-sm">
                  <div className="min-w-0">
                    <div className="truncate font-medium">{r.kind || r.id}</div>
                    <div className="text-2xs text-muted-foreground">
                      {r.created_at ? formatDateTime(r.created_at) : ""}
                    </div>
                  </div>
                  <div className="flex items-center gap-2">
                    {r.status && <Badge variant={r.status === "ready" || r.status === "complete" ? "success" : "secondary"}>{r.status}</Badge>}
                    <Button size="sm" variant="outline" onClick={() => void downloadReport(r)}>
                      <Download className="h-3.5 w-3.5" />{t("common.download")}
                    </Button>
                  </div>
                </li>
              ))}
            </ul>
          )}
        </CardContent>
      </Card>
    </div>
  );
}

/* ===================== billing routes are not part of this workspace SPA ===================== */

/* ===================== business onboarding wizard ===================== */

interface CreatedOrg {
  id?: string;
  name?: string;
  slug?: string;
  description?: string;
}

const BRAND_COLORS = ["#4F46E5", "#0EA5E9", "#10B981", "#F59E0B", "#EF4444", "#8B5CF6", "#EC4899", "#14B8A6"];
const LOCALES = ["en", "zh-hans", "es", "fr", "de", "ja"];

function browserTimezones(): string[] {
  try {
    const list = (Intl as unknown as { supportedValuesOf?: (k: string) => string[] }).supportedValuesOf;
    if (typeof list === "function") return list("timeZone");
  } catch { /* older engines */ }
  return ["UTC"];
}

/** Guided "create a business workspace" flow: details -> brand -> team ->
 *  done. */
export function BusinessNew() {
  const { t } = useTranslation();
  const qc = useQueryClient();
  const apiToast = useApiToast();
  const navigate = useNavigate();

  const [step, setStep] = React.useState(1);
  const [name, setName] = React.useState("");
  const [description, setDescription] = React.useState("");
  const [primaryColor, setPrimaryColor] = React.useState("#4F46E5");
  const [timezone, setTimezone] = React.useState<string>(() => {
    try { return Intl.DateTimeFormat().resolvedOptions().timeZone || "UTC"; } catch { return "UTC"; }
  });
  const [locale, setLocale] = React.useState("en");
  const [invites, setInvites] = React.useState<{ email: string; role: string }[]>([]);
  const [inviteEmail, setInviteEmail] = React.useState("");
  const [inviteRole, setInviteRole] = React.useState("member");
  const [org, setOrg] = React.useState<CreatedOrg | null>(null);
  const [busy, setBusy] = React.useState(false);

  const timezones = React.useMemo(() => browserTimezones(), []);

  const createOrg = useMutation({
    mutationFn: async () => {
      const created = await post<CreatedOrg>("/orgs", { name, description });
      // brand + locale ride on immediately after creation
      await patch(`/orgs/${created.slug}`, {
        primary_color: primaryColor,
        secondary_color: "#0EA5E9",
        default_timezone: timezone,
        default_locale: locale,
      });
      return created;
    },
    onSuccess: (created) => {
      setOrg(created);
      void qc.invalidateQueries({ queryKey: ["orgs"] });
      setStep(3);
    },
    onError: (err) => apiToast(err, t("common.error")),
  });

  const sendInvite = useMutation({
    mutationFn: (target: { email: string; role: string }) =>
      post(`/orgs/${org?.slug}/invitations`, target),
    onSuccess: () => toast.success(t("org.wizardInviteSent")),
    onError: (err) => apiToast(err, t("common.error")),
  });

  const finish = useMutation({
    mutationFn: () => post(`/orgs/${org?.slug}/onboarding/complete`, {}),
    onSuccess: () => navigate(`/org/${org?.slug}`),
    onError: () => navigate(`/org/${org?.slug}`), // finishing is best-effort
  });

  const addInvite = () => {
    const email = inviteEmail.trim().toLowerCase();
    if (!email || !email.includes("@")) return;
    if (invites.some((i) => i.email === email)) return;
    setInvites((prev) => [...prev, { email, role: inviteRole }]);
    setInviteEmail("");
  };

  const stepTitle = [t("org.wizardStep1Title"), t("org.wizardStep2Title"), t("org.wizardStep3Title"), t("org.wizardStep4Title")][step - 1];
  const progress = Math.round(((step - (org ? 1 : 0)) / 3) * 100);

  return (
    <div className="mx-auto max-w-2xl">
      <PageHeader
        title={t("org.wizardTitle")}
        description={t("org.wizardSubtitle")}
      />

      {/* progress */}
      <div className="mb-5">
        <div className="flex items-center justify-between text-xs text-muted-foreground">
          <span>{step}/4 · {stepTitle}</span>
          <span className="inline-flex items-center gap-1 font-medium text-emerald-600 dark:text-emerald-400">
            {t("org.wizardContextLabel")}
          </span>
        </div>
        <div className="mt-1.5 h-1.5 w-full overflow-hidden rounded-full bg-muted">
          <div className="h-full rounded-full bg-primary transition-all" style={{ width: `${Math.max(12, progress)}%` }} />
        </div>
      </div>

      <Card>
        <CardHeader>
          <CardTitle className="text-base">{stepTitle}</CardTitle>
          <CardDescription>
            {step === 1 && t("org.wizardStep1Desc")}
            {step === 2 && t("org.wizardStep2Desc")}
            {step === 3 && t("org.wizardStep3Desc")}
            {step === 4 && t("org.wizardStep4Desc")}
          </CardDescription>
        </CardHeader>
        <CardContent className="space-y-5">
          {step === 1 && (
            <>
              <Field label={t("org.wizardBizName")} required>
                <Input value={name} onChange={(e) => setName(e.target.value)} placeholder={t("org.wizardBizNamePh")} required />
              </Field>
              <Field label={t("org.wizardBizDesc")}>
                <Textarea value={description} onChange={(e) => setDescription(e.target.value)} placeholder={t("org.wizardBizDescPh")} rows={3} />
              </Field>
              <DialogFooter className="flex justify-end gap-2">
                <Button variant="outline" onClick={() => navigate("/dashboard")}>{t("common.cancel")}</Button>
                <Button disabled={!name.trim() || busy} loading={busy} onClick={() => setStep(2)}>
                  {t("common.next")}
                </Button>
              </DialogFooter>
            </>
          )}

          {step === 2 && (
            <>
              <Field label={t("org.wizardBrandColor")}>
                <div className="flex flex-wrap gap-2">
                  {BRAND_COLORS.map((c) => (
                    <button
                      key={c}
                      type="button"
                      aria-label={c}
                      onClick={() => setPrimaryColor(c)}
                      className={cn(
                        "h-8 w-8 rounded-full border-2 transition-transform",
                        primaryColor === c ? "scale-110 border-foreground" : "border-transparent hover:scale-105",
                      )}
                      style={{ backgroundColor: c }}
                    />
                  ))}
                </div>
              </Field>
              <Field label={t("org.wizardTimezone")}>
                <Select value={timezone} onChange={(e) => setTimezone(e.target.value)}>
                  {timezones.map((tz) => <option key={tz} value={tz}>{tz}</option>)}
                </Select>
              </Field>
              <Field label={t("org.wizardLocale")}>
                <Select value={locale} onChange={(e) => setLocale(e.target.value)}>
                  {LOCALES.map((l) => <option key={l} value={l}>{l}</option>)}
                </Select>
              </Field>
              <DialogFooter className="flex justify-between gap-2">
                <Button variant="outline" onClick={() => setStep(1)}>{t("common.back")}</Button>
                <Button
                  loading={createOrg.isPending}
                  onClick={() => { setBusy(true); createOrg.mutate(); }}
                >
                  {t("org.wizardCreateBtn")}
                </Button>
              </DialogFooter>
            </>
          )}

          {step === 3 && org && (
            <>
              <div className="rounded-lg border bg-muted/40 p-3 text-sm">
                <span className="font-medium">{org.name}</span>
                <span className="text-muted-foreground"> · /org/{org.slug}</span>
              </div>
              <Field label={t("org.wizardInviteEmail")}>
                <div className="flex gap-2">
                  <Input
                    type="email"
                    value={inviteEmail}
                    onChange={(e) => setInviteEmail(e.target.value)}
                    placeholder={t("org.wizardInviteEmailPh")}
                    onKeyDown={(e) => { if (e.key === "Enter") { e.preventDefault(); addInvite(); } }}
                  />
                  <Select className="w-44" value={inviteRole} onChange={(e) => setInviteRole(e.target.value)}>
                    <option value="org_admin">{t("org.roleAdmin")}</option>
                    <option value="team_manager">{t("org.roleManager")}</option>
                    <option value="member">{t("org.roleMember")}</option>
                  </Select>
                  <Button variant="outline" type="button" onClick={addInvite}><Plus className="h-4 w-4" /></Button>
                </div>
              </Field>
              {invites.length > 0 && (
                <ul className="space-y-1.5">
                  {invites.map((inv) => (
                    <li key={inv.email} className="flex items-center justify-between rounded-md border px-3 py-2 text-sm">
                      <span>{inv.email}</span>
                      <span className="flex items-center gap-2 text-xs text-muted-foreground">
                        {inv.role.replaceAll("_", " ")}
                        <button
                          type="button"
                          aria-label={t("common.delete")}
                          onClick={() => setInvites((prev) => prev.filter((x) => x.email !== inv.email))}
                        >
                          <X className="h-3.5 w-3.5" />
                        </button>
                      </span>
                    </li>
                  ))}
                </ul>
              )}
              <DialogFooter className="flex justify-between gap-2">
                <Button variant="outline" onClick={() => setStep(4)}>{t("org.wizardSkipBtn")}</Button>
                <Button
                  disabled={invites.length === 0 || sendInvite.isPending}
                  loading={sendInvite.isPending}
                  onClick={async () => {
                    for (const inv of invites) {
                      try { await sendInvite.mutateAsync(inv); } catch { /* keep going */ }
                    }
                    setInvites([]);
                    setStep(4);
                  }}
                >
                  {t("org.wizardSendInvitesBtn", { count: invites.length })}
                </Button>
              </DialogFooter>
            </>
          )}

          {step === 4 && org && (
            <>
              <div className="flex items-start gap-3 rounded-lg border border-emerald-500/40 bg-emerald-500/10 p-4">
                <CheckCircle2 className="mt-0.5 h-5 w-5 shrink-0 text-emerald-600 dark:text-emerald-400" />
                <div className="text-sm">
                  <p className="font-medium">{t("org.wizardDoneTitle", { name: org.name })}</p>
                  <p className="mt-1 text-muted-foreground">{t("org.wizardDoneDesc")}</p>
                </div>
              </div>
              <ul className="space-y-2 text-sm">
                <li className="flex items-center gap-2">
                  <CheckCircle2 className="h-4 w-4 text-emerald-500" />
                  {t("org.wizardNext1")}
                </li>
                <li className="flex items-center gap-2">
                  <CheckCircle2 className="h-4 w-4 text-emerald-500" />
                  {t("org.wizardNext2")}
                </li>
                <li className="flex items-center gap-2">
                  <CheckCircle2 className="h-4 w-4 text-emerald-500" />
                  {t("org.wizardNext3")}
                </li>
              </ul>
              <DialogFooter className="flex justify-end gap-2">
                <Button variant="outline" onClick={() => navigate("/dashboard/event-types")}>
                  {t("org.wizardGoEventTypes")}
                </Button>
                <Button loading={finish.isPending} onClick={() => finish.mutate()}>
                  {t("org.wizardGoOrgBtn")}
                </Button>
              </DialogFooter>
            </>
          )}
        </CardContent>
      </Card>
    </div>
  );
}

/* ===================== invite accept (public) ===================== */

export function InviteAccept() {
  const { t } = useTranslation();
  const [sp] = useSearchParams();
  const token = sp.get("token") ?? "";
  const [accepted, setAccepted] = React.useState<InviteAcceptResponse | null>(null);

  const accept = useMutation({
    mutationFn: () => post<InviteAcceptResponse>("/invitations/accept", { token }),
    onSuccess: (resp) => setAccepted(resp ?? {}),
    onError: () => undefined, // handled via isError below
  });

  if (!token) {
    return (
      <Card className="w-full max-w-md">
        <CardContent className="pt-6 text-center text-sm text-muted-foreground">
          {t("org.noToken")}
        </CardContent>
      </Card>
    );
  }

  if (accepted) {
    return (
      <Card className="w-full max-w-md text-center">
        <CardContent className="space-y-3 pt-6">
          <CheckCircle2 className="mx-auto h-10 w-10 text-emerald-500" />
          <h1 className="text-lg font-semibold">{t("org.acceptedTitle")}</h1>
          <p className="text-sm text-muted-foreground">
            {t("org.acceptedDesc", { org: accepted.org?.name ?? "—" })}
          </p>
          {accepted.org?.slug && (
            <Link to={`/org/${accepted.org.slug}`} className="inline-flex">
              <Button size="sm">{t("org.goOrgBtn")}</Button>
            </Link>
          )}
        </CardContent>
      </Card>
    );
  }

  return (
    <Card className="w-full max-w-md">
      <CardContent className="space-y-4 pt-6">
        <div className="text-center">
          <h1 className="text-lg font-semibold">{t("org.inviteAcceptTitle")}</h1>
          <p className="mt-1 text-sm text-muted-foreground">
            {accept.isError ? t("org.invalidToken") : t("org.inviteAcceptDesc", { org: "…", role: roleKey(null, t) })}
          </p>
        </div>
        {!accept.isError && (
          <Button className="w-full" loading={accept.isPending} onClick={() => accept.mutate()}>
            {t("org.acceptBtn")}
          </Button>
        )}
      </CardContent>
    </Card>
  );
}
