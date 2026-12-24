/** Integrations Hub — connect calendars, video, CRM, Slack and
 * WhatsApp in one place, plus the one-click Calendly / Cal.com importer. */
import * as React from "react";
import { useSearchParams } from "react-router-dom";
import { useTranslation } from "react-i18next";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import {
  CalendarCheck, CheckCircle2, Cloud, Database, FileVideo, KeyRound,
  Link2, MessageCircle, Plug, RefreshCw, ShieldAlert, Upload, Zap,
} from "lucide-react";

import { ApiError, get, post } from "@/lib/api";
import {
  BRAND_META, GoogleLogo, MicrosoftLogo, ZoomLogo, HubspotLogo,
  SalesforceLogo, SlackLogo, WhatsappLogo,
} from "@/components/brand/logos";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { Skeleton } from "@/components/ui/skeleton";
import { Tabs, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { toast } from "@/components/ui/toast";

/* ---------------- types ---------------- */

interface ConnectedAccount {
  id: string;
  provider: string;
  source?: "direct" | "nango";
  provider_email: string;
  display_name: string;
  status: string;
  is_primary_write: boolean;
  check_conflicts: boolean;
  token_state: string;
  token_expires_at: string | null;
  calendars: { id: string; external_calendar_id: string; name: string; is_primary: boolean; check_conflicts: boolean; last_synced_at: string | null }[];
}

interface Catalog {
  providers: { provider: string; configured: boolean; oauth: boolean }[];
  accounts: ConnectedAccount[];
  org_accounts: ConnectedAccount[];
  nango?: { configured: boolean; providers: string[] };
  notifications?: { novu_configured: boolean; email_provider: string; email_api_configured: boolean; sms_provider: string | null };
}

type Category = "calendar" | "video" | "crm" | "communication";

const PROVIDER_META: Record<string, { label: string; icon: React.ComponentType<{ className?: string }>; blurb: string; category: Category }> = {
  google: { label: "Google", icon: GoogleLogo, blurb: "Google Calendar + Meet — two-way sync", category: "calendar" },
  microsoft: { label: "Microsoft 365", icon: MicrosoftLogo, blurb: "Outlook Calendar + Teams — two-way sync", category: "calendar" },
  caldav: { label: "CalDAV / iCloud", icon: Cloud, blurb: "Apple iCloud & generic CalDAV servers", category: "calendar" },
  zoom: { label: "Zoom", icon: ZoomLogo, blurb: "Auto-created Zoom rooms for bookings", category: "video" },
  hubspot: { label: "HubSpot", icon: HubspotLogo, blurb: "Contacts + meeting logging", category: "crm" },
  salesforce: { label: "Salesforce", icon: SalesforceLogo, blurb: "Lead sync from bookings", category: "crm" },
  slack: { label: "Slack", icon: SlackLogo, blurb: "Instant booking cards in channels", category: "communication" },
  whatsapp: { label: "WhatsApp", icon: WhatsappLogo, blurb: "Conversational booking over WhatsApp", category: "communication" },
};

const CATEGORY_META: { id: Category | "all"; labelKey: string }[] = [
  { id: "all", labelKey: "integrations.catAll" },
  { id: "calendar", labelKey: "integrations.catCalendar" },
  { id: "video", labelKey: "integrations.catVideo" },
  { id: "crm", labelKey: "integrations.catCrm" },
  { id: "communication", labelKey: "integrations.catCommunication" },
];

function ProviderLogo({ provider, className }: { provider: string; className?: string }) {
  const meta = PROVIDER_META[provider];
  const Icon = meta?.icon ?? Plug;
  // Brand marks keep their official colours; on dark themes dark marks
  // (Apple, Notion, GitHub …) sit on a white chip so they stay legible.
  return (
    <span className="inline-flex h-6 w-6 shrink-0 items-center justify-center rounded-md bg-white p-0.5 shadow-sm ring-1 ring-black/5">
      <Icon className={className ?? "h-4 w-4"} />
    </span>
  );
}

/* ---------------- catalog ---------------- */

export function IntegrationsHub() {
  const { t } = useTranslation();
  const [params] = useSearchParams();
  const [search, setSearch] = React.useState("");
  const [category, setCategory] = React.useState<Category | "all">("all");
  const connected = params.get("connected");
  const catalog = useQuery<Catalog>({ queryKey: ["integrations"], queryFn: () => get<Catalog>("/integrations") });

  React.useEffect(() => {
    if (connected) toast.success(t("integrations.connectedToast", { provider: connected }));
  }, [connected, t]);

  if (catalog.isPending) {
    return <div className="grid gap-4 md:grid-cols-2">{[0, 1, 2, 3].map((i) => <Skeleton key={i} className="h-28 rounded-xl" />)}</div>;
  }

  const accounts = [...(catalog.data?.accounts ?? []), ...(catalog.data?.org_accounts ?? [])];
  const connectedByProvider = new Map(accounts.map((a) => [a.provider, a]));
  const matches = (provider: string) => {
    const meta = PROVIDER_META[provider];
    if (category !== "all" && (meta?.category ?? "calendar") !== category) return false;
    if (!search.trim()) return true;
    const label = (meta?.label ?? provider).toLowerCase();
    return label.includes(search.trim().toLowerCase());
  };

  return (
    <div className="space-y-5">
      <div>
        <h1 className="text-xl font-bold tracking-tight">{t("integrations.title")}</h1>
        <p className="mt-1 text-sm text-muted-foreground">{t("integrations.subtitle")}</p>
      </div>

      <div className="flex flex-wrap items-center gap-2">
        <Input
          className="max-w-xs"
          placeholder={t("integrations.searchPlaceholder")}
          value={search}
          onChange={(e) => setSearch(e.target.value)}
          aria-label={t("integrations.searchPlaceholder")}
        />
        <Tabs value={category} onValueChange={(v) => setCategory(v as Category | "all")}>
          <TabsList>
            {CATEGORY_META.map((c) => (
              <TabsTrigger key={c.id} value={c.id}>{t(c.labelKey)}</TabsTrigger>
            ))}
          </TabsList>
        </Tabs>
      </div>

      <div className="mx-auto flex w-full max-w-5xl flex-wrap items-stretch justify-center gap-4">
        {(catalog.data?.providers ?? []).filter((p) => matches(p.provider)).map((p) => {
          const meta = PROVIDER_META[p.provider] ?? { label: p.provider, icon: Plug, blurb: "", category: "calendar" as Category };
          const account = connectedByProvider.get(p.provider);
          const status = account
            ? account.status === "error"
              ? "syncError" as const
              : account.token_state === "expired"
                ? "reconnect" as const
                : "connected" as const
            : p.configured ? ("available" as const) : ("needsConfig" as const);
          return (
            <Card key={p.provider} className="flex w-full max-w-sm flex-1 basis-[260px] flex-col">
              <CardHeader className="pb-2">
                <div className="flex items-center gap-2">
                  <ProviderLogo provider={p.provider} />
                  <CardTitle className="text-base">{meta.label}</CardTitle>
                  <StatusChip status={status} label={t(`integrations.status_${status}`)} />
                </div>
                <CardDescription>{meta.blurb}</CardDescription>
              </CardHeader>
              <CardContent className="mt-auto space-y-2">
                {account ? (
                  <AccountActions account={account} />
                ) : (
                  <>
                    {p.oauth && (
                      <Button
                        size="sm"
                        disabled={!p.configured}
                        onClick={async () => {
                          const data = await post<{ authorize_url: string }>(`/integrations/${p.provider}/authorize`, {});
                          window.location.href = data.authorize_url;
                        }}
                      >
                        <Link2 className="mr-1.5 h-3.5 w-3.5" /> {t("integrations.connect")}
                      </Button>
                    )}
                    {p.provider === "caldav" && <CalDavForm />}
                    {!p.configured && (
                      <p className="text-2xs text-muted-foreground">
                        {p.provider === "whatsapp" ? t("integrations.whatsappEnvHint") : t("integrations.envRequired")}
                      </p>
                    )}
                  </>
                )}
              </CardContent>
            </Card>
          );
        })}
      </div>

      {/* Nango — one-click connect for extra providers */}
      {catalog.data?.nango?.configured && (
        <NangoConnect nango={catalog.data.nango} hasAccount={(p: string) => connectedByProvider.has(p)} />
      )}

      {/* connection details */}
      {accounts.length > 0 && (
        <div className="mx-auto w-full max-w-5xl">
          <h2 className="mb-3 text-lg font-semibold">{t("integrations.yourConnections")}</h2>
          <div className="space-y-3">
            {accounts.map((a) => (
              <Card key={a.id}>
                <CardContent className="p-4">
                  <div className="flex flex-wrap items-center gap-2 text-sm">
                    <ProviderLogo provider={a.provider} />
                    <span className="font-medium">{PROVIDER_META[a.provider]?.label ?? a.provider}</span>
                    {a.provider_email && <span className="text-muted-foreground">· {a.provider_email}</span>}
                    {a.source === "nango" && (
                      <span className="rounded-full bg-violet-100 px-2 py-0.5 text-2xs font-semibold text-violet-700 dark:bg-violet-950 dark:text-violet-400">Nango</span>
                    )}
                    {a.is_primary_write && (
                      <span className="rounded-full bg-primary/10 px-2 py-0.5 text-2xs font-semibold text-primary">{t("integrations.primaryWrite")}</span>
                    )}
                    {a.check_conflicts && (
                      <span className="rounded-full bg-sky-100 px-2 py-0.5 text-2xs font-semibold text-sky-700 dark:bg-sky-950 dark:text-sky-400">{t("integrations.blocksTime")}</span>
                    )}
                    {a.token_state === "expired" && (
                      <span className="inline-flex items-center gap-1 rounded-full bg-rose-100 px-2 py-0.5 text-2xs font-semibold text-rose-700 dark:bg-rose-950 dark:text-rose-400">
                        <ShieldAlert className="h-3 w-3" /> {t("integrations.expired")}
                      </span>
                    )}
                  </div>
                  {a.calendars.length > 0 && (
                    <div className="mt-2 flex flex-wrap gap-1.5">
                      {a.calendars.map((c) => (
                        <span key={c.id} className="rounded-md border px-2 py-0.5 text-2xs text-muted-foreground">
                          {c.name || c.external_calendar_id.slice(0, 28)}
                        </span>
                      ))}
                    </div>
                  )}
                  <div className="mt-3"><AccountActions account={a} expanded /></div>
                </CardContent>
              </Card>
            ))}
          </div>
        </div>
      )}

      <MigrationImporter />
    </div>
  );
}

function StatusChip({ status, label }: { status: "available" | "connected" | "needsConfig" | "reconnect" | "syncError"; label: string }) {
  const cls = {
    available: "bg-muted text-muted-foreground",
    connected: "bg-emerald-100 text-emerald-700 dark:bg-emerald-950 dark:text-emerald-400",
    needsConfig: "bg-amber-100 text-amber-700 dark:bg-amber-950 dark:text-amber-400",
    reconnect: "bg-rose-100 text-rose-700 dark:bg-rose-950 dark:text-rose-400",
    syncError: "bg-rose-100 text-rose-700 dark:bg-rose-950 dark:text-rose-400",
  }[status];
  return (
    <span className={`ml-auto inline-flex items-center gap-1 rounded-full px-2 py-0.5 text-2xs font-semibold ${cls}`}>
      {status === "connected" && <CheckCircle2 className="h-3 w-3" />}
      {(status === "reconnect" || status === "syncError") && <ShieldAlert className="h-3 w-3" />}
      {label}
    </span>
  );
}

function NangoConnect({ nango, hasAccount }: { nango: { configured: boolean; providers: string[] }; hasAccount: (p: string) => boolean }) {
  const { t } = useTranslation();
  const [busy, setBusy] = React.useState(false);
  const qc = useQueryClient();

  const openConnect = async () => {
    setBusy(true);
    try {
      const data = await post<{ session_token: string; host: string }>("/integrations/nango/session", {});
      const { ConnectUI } = await import("@nangohq/frontend");
      const connect = new ConnectUI({
        apiURL: data.host,
        sessionToken: data.session_token,
        onEvent: (event) => {
          if (event.type === "connect" || event.type === "close") {
            qc.invalidateQueries({ queryKey: ["integrations"] });
          }
        },
      });
      connect.open();
    } catch (e) {
      toast.error(e instanceof ApiError ? e.message : String(e));
    } finally {
      setBusy(false);
    }
  };

  return (
    <Card className="mx-auto w-full max-w-5xl border-dashed">
      <CardHeader className="pb-2">
        <CardTitle className="text-base">{t("integrations.nangoTitle")}</CardTitle>
        <CardDescription>{t("integrations.nangoSubtitle")}</CardDescription>
      </CardHeader>
      <CardContent className="flex flex-wrap items-center gap-3">
        <Button size="sm" onClick={openConnect} disabled={busy}>
          <Plug className="mr-1.5 h-3.5 w-3.5" /> {t("integrations.nangoConnect")}
        </Button>
        <div className="flex flex-wrap gap-1.5">
          {nango.providers.filter((p) => !hasAccount(p)).map((p) => (
            <span key={p} className="rounded-md border px-2 py-0.5 text-2xs capitalize text-muted-foreground">{p}</span>
          ))}
        </div>
      </CardContent>
    </Card>
  );
}

function AccountActions({ account, expanded = false }: { account: ConnectedAccount; expanded?: boolean }) {
  const { t } = useTranslation();
  const qc = useQueryClient();
  const act = async (fn: () => Promise<unknown>, ok: string) => {
    try {
      await fn();
      toast.success(ok);
      qc.invalidateQueries({ queryKey: ["integrations"] });
    } catch (e) {
      toast.error(e instanceof ApiError ? e.message : String(e));
    }
  };

  return (
    <div className="flex flex-wrap gap-2">
      <Button size="sm" variant="outline" onClick={() => act(() => post(`/integrations/${account.id}/sync`, {}), t("integrations.synced"))}>
        <RefreshCw className="mr-1.5 h-3.5 w-3.5" /> {t("integrations.syncNow")}
      </Button>
      {!account.is_primary_write && (
        <Button size="sm" variant="outline" onClick={() => act(() => post(`/integrations/${account.id}/primary`, {}), t("integrations.primarySet"))}>
          {t("integrations.makePrimary")}
        </Button>
      )}
      <Button size="sm" variant="outline"
              onClick={() => act(() => post(`/integrations/${account.id}/conflicts`, { check_conflicts: !account.check_conflicts }), t("integrations.updated"))}>
        {account.check_conflicts ? t("integrations.stopBlocking") : t("integrations.blockTime")}
      </Button>
      <Button size="sm" variant="ghost" className="text-destructive hover:text-destructive"
              onClick={() => act(() => post(`/integrations/${account.id}/disconnect`, {}), t("integrations.disconnected"))}>
        {t("integrations.disconnect")}
      </Button>
    </div>
  );
}

function CalDavForm() {
  const { t } = useTranslation();
  const qc = useQueryClient();
  const [username, setUsername] = React.useState("");
  const [password, setPassword] = React.useState("");
  const [busy, setBusy] = React.useState(false);
  return (
    <div className="space-y-2">
      <Input placeholder={t("integrations.caldavUser")} value={username} onChange={(e) => setUsername(e.target.value)} />
      <Input type="password" placeholder={t("integrations.caldavPass")} value={password} onChange={(e) => setPassword(e.target.value)} />
      <Button size="sm" disabled={!username || !password || busy}
              onClick={async () => {
                setBusy(true);
                try {
                  await post("/integrations/caldav", { username, password });
                  toast.success(t("integrations.connected"));
                  qc.invalidateQueries({ queryKey: ["integrations"] });
                } catch (e) {
                  toast.error(e instanceof ApiError ? e.message : String(e));
                } finally {
                  setBusy(false);
                }
              }}>
        <KeyRound className="mr-1.5 h-3.5 w-3.5" /> {t("integrations.connect")}
      </Button>
    </div>
  );
}

/* ---------------- migration importer ---------------- */

function MigrationImporter() {
  const { t } = useTranslation();
  const [tab, setTab] = React.useState<"calendly" | "cal_com">("calendly");
  const [url, setUrl] = React.useState("");
  const [token, setToken] = React.useState("");
  const [busy, setBusy] = React.useState(false);
  const [result, setResult] = React.useState<{ event_types: number; questions: number; warnings: string[] } | null>(null);

  const run = async () => {
    setBusy(true);
    setResult(null);
    try {
      const data = await post<{ event_types: number; questions: number; warnings: string[] }>("/migrations/import", {
        source: tab, url, token: token || undefined,
      });
      setResult(data);
    } catch (e) {
      toast.error(e instanceof ApiError ? e.message : String(e));
    } finally {
      setBusy(false);
    }
  };

  return (
    <Card className="mx-auto w-full max-w-5xl">
      <CardHeader>
        <div className="flex items-center gap-2">
          <Upload className="h-5 w-5 text-primary" />
          <CardTitle className="text-base">{t("integrations.importerTitle")}</CardTitle>
        </div>
        <CardDescription>{t("integrations.importerSubtitle")}</CardDescription>
      </CardHeader>
      <CardContent className="space-y-3">
        <Tabs value={tab} onValueChange={(v) => setTab(v as "calendly" | "cal_com")}>
          <TabsList>
            <TabsTrigger value="calendly">Calendly</TabsTrigger>
            <TabsTrigger value="cal_com">Cal.com</TabsTrigger>
          </TabsList>
        </Tabs>
        <div className="grid gap-2 md:grid-cols-[2fr_1fr_auto]">
          <Input placeholder={tab === "calendly" ? "https://calendly.com/your-handle" : "https://cal.com/your-handle"}
                 value={url} onChange={(e) => setUrl(e.target.value)} />
          <Input type="password" placeholder={t("integrations.apiTokenOptional")} value={token} onChange={(e) => setToken(e.target.value)} />
          <Button disabled={!url || busy} onClick={run}>
            <Zap className="mr-1.5 h-4 w-4" /> {t("integrations.importNow")}
          </Button>
        </div>
        {result && (
          <div className="rounded-lg border bg-emerald-50 p-3 text-sm dark:bg-emerald-950/40">
            <p className="font-medium text-emerald-700 dark:text-emerald-400">
              {t("integrations.importDone", { eventTypes: result.event_types, questions: result.questions })}
            </p>
            {result.warnings.map((w, i) => (
              <p key={i} className="mt-1 text-2xs text-muted-foreground">{w}</p>
            ))}
          </div>
        )}
        <p className="text-2xs text-muted-foreground">{t("integrations.importerNote")}</p>
      </CardContent>
    </Card>
  );
}
