/** Developer Platform pages: keys, webhooks, MCP connectors, usage,
 *  marketplace apps, API reference with a live try-it console.
 *
 *  All calls go through /api/v1/dev/**: resource endpoints authenticate with
 *  developer credentials, management endpoints use the logged-in user's JWT
 *  (RBAC: api_keys.manage / webhooks.manage / org_admin). */

import * as React from "react";
import { useTranslation } from "react-i18next";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  BadgeCheck, Copy, ExternalLink, KeyRound, PlugZap, RefreshCw, Send, ShieldAlert, Webhook, Zap,
} from "lucide-react";
import {
  ResponsiveContainer, AreaChart, Area, CartesianGrid, Tooltip, XAxis, YAxis,
} from "recharts";

import { ApiError, del, get, post, type Page } from "@/lib/api";
import { cn } from "@/lib/utils";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Checkbox, Field, Input, Label, Select, Textarea } from "@/components/ui/input";
import { ConfirmDialog } from "@/components/ui/dialog";
import { EmptyState } from "@/components/ui/empty";
import { KpiCard } from "@/components/ui/kpi";
import { Skeleton } from "@/components/ui/skeleton";
import { toast } from "@/components/ui/toast";

const DEV = "/api/v1/dev";

/* Shared: org slug resolution (management endpoints take ?org_slug=). */

function useOrgSlug(): string | null {
  const q = useQuery({
    queryKey: ["dev-orgs"],
    queryFn: () => get<Array<{ id: string; slug: string }>>("/orgs"),
    staleTime: 5 * 60_000,
  });
  const slug = q.data?.[0]?.slug ?? null;
  return slug;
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

function errorText(e: unknown): string {
  if (e instanceof ApiError) return e.message;
  return String(e);
}

/* ===================== overview ===================== */

interface ChecklistResponse {
  steps: { step: number; id: string; title: string; done: boolean; hint: string }[];
  completed: number;
  total: number;
  percent: number;
}

export function DevOverviewPage() {
  const { t } = useTranslation();
  const orgSlug = useOrgSlug();
  const checklist = useQuery({
    queryKey: ["dev-onboarding", orgSlug],
    queryFn: () => get<ChecklistResponse>(`${DEV}/management/onboarding`, { org_slug: orgSlug ?? undefined }),
    enabled: Boolean(orgSlug),
  });
  const openapi = useQuery({
    queryKey: ["dev-openapi-summary"],
    queryFn: () => get<{ info: { version: string }; paths: Record<string, unknown> }>(`${DEV}/openapi.json`),
  });

  const steps = checklist.data?.steps ?? [];
  const endpointCount = openapi.data ? Object.keys(openapi.data.paths).length : 0;

  return (
    <div>
      <PageHeader
        title={t("dev.overviewTitle")}
        description={t("dev.overviewDescription")}
        actions={<Badge variant="secondary">API {openapi.data?.info.version ?? ""}</Badge>}
      />
      <Card>
        <CardHeader>
          <CardTitle className="text-sm">{t("dev.checklistTitle")}</CardTitle>
          <CardDescription>{t("dev.checklistHint")}</CardDescription>
        </CardHeader>
        <CardContent>
          {checklist.isLoading ? (
            <Skeleton className="h-40" />
          ) : (
            <ol className="space-y-2">
              {steps.map((s) => (
                <li key={s.id} className="flex items-center gap-2 text-sm">
                  <span className={cn("grid h-5 w-5 place-items-center rounded-full text-2xs font-bold",
                    s.done ? "bg-emerald-500/15 text-emerald-600 dark:text-emerald-400" : "bg-muted text-muted-foreground")}>
                    {s.done ? "✓" : s.step}
                  </span>
                  <span className={s.done ? "text-muted-foreground line-through" : ""}>{s.title}</span>
                  {!s.done && <span className="ml-auto hidden text-xs text-muted-foreground sm:block">{s.hint}</span>}
                </li>
              ))}
            </ol>
          )}
        </CardContent>
      </Card>

      <div className="mt-4 grid gap-4 lg:grid-cols-2">
        <Card>
          <CardHeader>
            <CardTitle className="text-sm">{t("dev.quickstartTitle")}</CardTitle>
          </CardHeader>
          <CardContent className="space-y-2 text-sm">
            <pre className="overflow-x-auto rounded-md bg-muted p-3 text-xs leading-relaxed"><code>{`curl ${window.location.origin}/api/v1/dev/me \\
  -H "Authorization: Bearer sk_test_…"`}</code></pre>
            <p className="text-muted-foreground">
              {endpointCount} endpoints · OpenAPI at <code>/api/v1/dev/openapi.json</code> ·{" "}
              <a className="underline" href={`${DEV}/openapi.json`} target="_blank" rel="noreferrer">
                <ExternalLink className="mr-1 inline h-3 w-3" />spec
              </a>
            </p>
          </CardContent>
        </Card>
        <Card>
          <CardHeader>
            <CardTitle className="text-sm">SDKs &amp; CLI</CardTitle>
          </CardHeader>
          <CardContent className="space-y-1 text-sm text-muted-foreground">
            <p><code>npm i @aetherschedule/sdk</code> — TypeScript/JS</p>
            <p><code>pip install aether-sdk</code> — Python</p>
            <p><code>aether slots &lt;event-type&gt; --days 7</code> — CLI</p>
            <p>MCP: <code>POST /api/v1/dev/mcp</code> (tools/list, tools/call)</p>
          </CardContent>
        </Card>
      </div>
    </div>
  );
}

/* ===================== API keys ===================== */

interface DevKey {
  id: string; name: string; prefix: string; kind: string; mode: string; scopes: string[];
  last_used_at: string | null; revoked_at: string | null; is_trial: boolean; created_at: string;
}

export function DevKeysPage() {
  const { t } = useTranslation();
  const qc = useQueryClient();
  const orgSlug = useOrgSlug();
  const [showCreate, setShowCreate] = React.useState(false);
  const [name, setName] = React.useState("");
  const [kind, setKind] = React.useState("secret");
  const [mode, setMode] = React.useState("test");
  const [scopes, setScopes] = React.useState("read:event_types,read:bookings,read:availability,read:usage");
  const [trial, setTrial] = React.useState(false);
  const [secretOnce, setSecretOnce] = React.useState<string | null>(null);
  const [revokeTarget, setRevokeTarget] = React.useState<DevKey | null>(null);

  const keys = useQuery({
    queryKey: ["dev-keys", orgSlug],
    queryFn: () => get<Page<DevKey>>(`${DEV}/management/keys`, { org_slug: orgSlug ?? undefined }),
    enabled: Boolean(orgSlug),
  });

  const create = useMutation({
    mutationFn: () => post<{ key: DevKey & { secret: string } }>(
      `${DEV}/management/keys?org_slug=${orgSlug}`,
      { name, kind, mode, scopes: scopes.split(",").map((s) => s.trim()).filter(Boolean), trial }),
    onSuccess: (data) => {
      setSecretOnce(data.key?.secret ?? null);
      setShowCreate(false);
      void qc.invalidateQueries({ queryKey: ["dev-keys"] });
    },
    onError: (e) => toast.error(errorText(e)),
  });

  const rotate = useMutation({
    mutationFn: (id: string) => post<{ key: { secret: string } }>(`${DEV}/management/keys/${id}/rotate?org_slug=${orgSlug}`, {}),
    onSuccess: (data) => {
      setSecretOnce(data.key?.secret ?? null);
      void qc.invalidateQueries({ queryKey: ["dev-keys"] });
    },
    onError: (e) => toast.error(errorText(e)),
  });

  const revoke = useMutation({
    mutationFn: (id: string) => del(`${DEV}/management/keys/${id}?org_slug=${orgSlug}`),
    onSuccess: () => void qc.invalidateQueries({ queryKey: ["dev-keys"] }),
    onError: (e) => toast.error(errorText(e)),
  });

  return (
    <div>
      <PageHeader
        title={t("dev.keysTitle")}
        description={t("dev.keysDescription")}
        actions={<Button onClick={() => setShowCreate(true)}><KeyRound className="mr-2 h-4 w-4" />{t("dev.createKey")}</Button>}
      />
      {secretOnce && (
        <Card className="mb-4 border-amber-500/40">
          <CardContent className="flex items-center gap-3 p-3 text-sm">
            <ShieldAlert className="h-4 w-4 text-amber-500" />
            <code className="flex-1 break-all">{secretOnce}</code>
            <Button variant="outline" size="sm" onClick={() => { void navigator.clipboard.writeText(secretOnce); toast.success(t("dev.copyHint")); }}>
              <Copy className="h-3.5 w-3.5" />
            </Button>
            <Button variant="ghost" size="sm" onClick={() => setSecretOnce(null)}>✕</Button>
          </CardContent>
          <p className="px-4 pb-3 text-xs text-muted-foreground">{t("dev.keySecretOnce")}</p>
        </Card>
      )}
      {keys.isLoading ? <Skeleton className="h-40" /> : (keys.data?.items ?? []).length === 0 ? (
        <EmptyState icon={<KeyRound className="h-8 w-8" />} title={t("dev.noKeys")} />
      ) : (
        <div className="space-y-2">
          {(keys.data?.items ?? []).map((k) => (
            <Card key={k.id} className="p-4">
              <div className="flex flex-wrap items-center gap-2">
                <span className="font-mono text-sm font-semibold">{k.prefix}…</span>
                <span className="text-sm">{k.name}</span>
                <Badge variant={k.kind === "publishable" ? "secondary" : "default"}>{k.kind}</Badge>
                <Badge variant={k.mode === "test" ? "warning" : "success"}>{k.mode}</Badge>
                {k.is_trial && <Badge variant="outline">{t("dev.trialKey")}</Badge>}
                {k.revoked_at ? <Badge variant="destructive">revoked</Badge> : null}
                <div className="ml-auto flex gap-1">
                  {!k.revoked_at && (
                    <>
                      <Button variant="outline" size="sm" onClick={() => rotate.mutate(k.id)} disabled={rotate.isPending}>
                        <RefreshCw className="mr-1 h-3.5 w-3.5" />{t("dev.rotateKey")}
                      </Button>
                      <Button variant="destructive" size="sm" onClick={() => setRevokeTarget(k)}>
                        {t("dev.revokeKey")}
                      </Button>
                      <ConfirmDialog
                        open={revokeTarget?.id === k.id}
                        onClose={() => setRevokeTarget(null)}
                        onConfirm={() => { revoke.mutate(k.id); setRevokeTarget(null); }}
                        title={t("dev.revokeKey")}
                        description={`${k.prefix}… — ${k.name}`}
                        confirmLabel={t("dev.revokeKey")}
                        destructive
                      />
                    </>
                  )}
                </div>
              </div>
              <p className="mt-1 text-xs text-muted-foreground">{(k.scopes ?? []).join(" · ")}</p>
            </Card>
          ))}
        </div>
      )}

      {showCreate && (
        <div className="fixed inset-0 z-50 grid place-items-center bg-black/40 p-4" onClick={() => setShowCreate(false)}>
          <Card className="w-full max-w-md" onClick={(e) => e.stopPropagation()}>
            <CardHeader><CardTitle className="text-sm">{t("dev.createKey")}</CardTitle></CardHeader>
            <CardContent className="space-y-3">
              <Field label={t("dev.keyName")}><Input value={name} onChange={(e) => setName(e.target.value)} /></Field>
              <div className="grid grid-cols-2 gap-3">
                <Field label={t("dev.keyKind")}>
                  <Select value={kind} onChange={(e) => setKind(e.target.value)}>
                    <option value="secret">secret</option><option value="publishable">publishable</option>
                  </Select>
                </Field>
                <Field label={t("dev.keyMode")}>
                  <Select value={mode} onChange={(e) => setMode(e.target.value)}>
                    <option value="test">test</option><option value="live">live</option>
                  </Select>
                </Field>
              </div>
              {kind === "secret" && (
                <Field label={t("dev.keyScopes")}><Input value={scopes} onChange={(e) => setScopes(e.target.value)} /></Field>
              )}
              <label className="flex items-center gap-2 text-sm">
                <Checkbox checked={trial} onChange={(e) => setTrial(e.target.checked)} /> {t("dev.trialKey")}
              </label>
              <div className="flex justify-end gap-2">
                <Button variant="ghost" onClick={() => setShowCreate(false)}>Cancel</Button>
                <Button onClick={() => create.mutate()} disabled={!name || create.isPending}>{t("dev.createKey")}</Button>
              </div>
            </CardContent>
          </Card>
        </div>
      )}
    </div>
  );
}

/* ===================== webhooks ===================== */

interface DevWebhook {
  id: string; url: string; events: string[]; is_active: boolean; mode: string;
  last_delivery_at: string | null; created_at: string;
}

interface DevDelivery {
  id: string; event_type: string; status: string; response_status: number | null;
  attempts: number; next_retry_at: string | null; delivered_at: string | null; last_error: string | null;
}

const EVENT_CHOICES = [
  "booking.created", "booking.confirmed", "booking.rescheduled", "booking.cancelled",
  "booking.completed", "booking.no_show", "waitlist.promoted", "payment.succeeded",
  "quota.exceeded", "quota.warning", "app.installed", "app.uninstalled", "handoff.requested",
  "booking.created_by_agent", "sandbox.booking.created",
];

export function DevWebhooksPage() {
  const { t } = useTranslation();
  const qc = useQueryClient();
  const orgSlug = useOrgSlug();
  const [url, setUrl] = React.useState("");
  const [events, setEvents] = React.useState<string[]>(["booking.created", "booking.cancelled"]);
  const [secretOnce, setSecretOnce] = React.useState<string | null>(null);
  const [openId, setOpenId] = React.useState<string | null>(null);

  const hooks = useQuery({
    queryKey: ["dev-webhooks", orgSlug],
    queryFn: () => get<Page<DevWebhook>>(`${DEV}/management/webhooks`, { org_slug: orgSlug ?? undefined }),
    enabled: Boolean(orgSlug),
  });
  const deliveries = useQuery({
    queryKey: ["dev-webhook-deliveries", openId],
    queryFn: () => get<Page<DevDelivery>>(`${DEV}/management/webhooks/${openId}/deliveries?org_slug=${orgSlug}`),
    enabled: Boolean(openId && orgSlug),
  });

  const create = useMutation({
    mutationFn: () => post<{ secret: string }>(`${DEV}/management/webhooks?org_slug=${orgSlug}`,
      { url, events, mode: "live" }),
    onSuccess: (data) => { setSecretOnce(data.secret ?? null); setUrl(""); void qc.invalidateQueries({ queryKey: ["dev-webhooks"] }); },
    onError: (e) => toast.error(errorText(e)),
  });
  const ping = useMutation({
    mutationFn: (id: string) => post(`${DEV}/management/webhooks/${id}/ping?org_slug=${orgSlug}`, {}),
    onSuccess: () => toast.success("ping sent"),
    onError: (e) => toast.error(errorText(e)),
  });
  const resend = useMutation({
    mutationFn: (d: DevDelivery) => post(`${DEV}/management/webhooks/${openId}/deliveries/${d.id}/resend?org_slug=${orgSlug}`, {}),
    onSuccess: () => void qc.invalidateQueries({ queryKey: ["dev-webhook-deliveries", openId] }),
    onError: (e) => toast.error(errorText(e)),
  });

  return (
    <div>
      <PageHeader title={t("dev.webhooksTitle")} description={t("dev.webhooksDescription")} />
      {secretOnce && (
        <Card className="mb-4 border-amber-500/40">
          <CardContent className="flex items-center gap-3 p-3 text-sm">
            <ShieldAlert className="h-4 w-4 text-amber-500" />
            <code className="flex-1 break-all">{secretOnce}</code>
            <Button variant="outline" size="sm" onClick={() => { void navigator.clipboard.writeText(secretOnce); toast.success(t("dev.copyHint")); }}>
              <Copy className="h-3.5 w-3.5" />
            </Button>
          </CardContent>
        </Card>
      )}
      <Card className="mb-4">
        <CardContent className="flex flex-wrap items-end gap-3 p-4">
          <div className="min-w-64 flex-1"><Field label={t("dev.webhookUrl")}>
            <Input placeholder="https://example.com/hooks/aether" value={url} onChange={(e) => setUrl(e.target.value)} />
          </Field></div>
          <Button onClick={() => create.mutate()} disabled={!url.startsWith("http") || create.isPending}>
            <Webhook className="mr-2 h-4 w-4" />Add
          </Button>
        </CardContent>
        <CardContent className="flex flex-wrap gap-2 pt-0">
          {EVENT_CHOICES.map((e) => (
            <label key={e} className="flex items-center gap-1.5 rounded-md border px-2 py-1 text-xs">
              <Checkbox checked={events.includes(e)} onChange={(ev) => {
                const checked = (ev.target as HTMLInputElement).checked;
                setEvents((prev) => (checked ? [...prev, e] : prev.filter((x) => x !== e)));
              }} />{e}
            </label>
          ))}
        </CardContent>
      </Card>

      {hooks.isLoading ? <Skeleton className="h-32" /> : (hooks.data?.items ?? []).length === 0 ? (
        <EmptyState icon={<Webhook className="h-8 w-8" />} title={t("dev.noWebhooks")} />
      ) : (
        <div className="space-y-2">
          {(hooks.data?.items ?? []).map((w) => (
            <Card key={w.id} className="p-4">
              <div className="flex flex-wrap items-center gap-2">
                <span className="break-all font-mono text-xs">{w.url}</span>
                <Badge variant={w.is_active ? "success" : "destructive"}>{w.is_active ? "active" : "off"}</Badge>
                <Badge variant="outline">{w.mode}</Badge>
                <div className="ml-auto flex gap-1">
                  <Button variant="outline" size="sm" onClick={() => ping.mutate(w.id)}>{t("dev.ping")}</Button>
                  <Button variant="ghost" size="sm" onClick={() => setOpenId(openId === w.id ? null : w.id)}>
                    {t("dev.deliveries")}
                  </Button>
                </div>
              </div>
              <p className="mt-1 text-xs text-muted-foreground">{(w.events ?? []).join(" · ")}</p>
              {openId === w.id && (
                <div className="mt-3 rounded-md border p-3">
                  {deliveries.isLoading ? <Skeleton className="h-20" /> : (
                    <table className="w-full text-xs">
                      <thead><tr className="text-left text-muted-foreground">
                        <th className="py-1">event</th><th>status</th><th>HTTP</th><th>attempts</th><th />
                      </tr></thead>
                      <tbody>
                        {(deliveries.data?.items ?? []).map((d) => (
                          <tr key={d.id} className="border-t">
                            <td className="py-1.5 font-mono">{d.event_type}</td>
                            <td><Badge variant={d.status === "delivered" ? "success" : d.status === "dead" ? "destructive" : "warning"}>{d.status}</Badge></td>
                            <td>{d.response_status ?? "—"}</td>
                            <td>{d.attempts}</td>
                            <td className="text-right">
                              <Button variant="ghost" size="sm" onClick={() => resend.mutate(d)}>{t("dev.resend")}</Button>
                            </td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  )}
                </div>
              )}
            </Card>
          ))}
        </div>
      )}
    </div>
  );
}

/* ===================== MCP connectors ===================== */

interface DevConnector {
  id: string; name: string; slug: string; token_prefix: string; vendor: string; agent_kind: string;
  status: string; mode: string; scopes: string[]; require_confirmation: boolean;
  bookings_created: number; last_used_at: string | null;
}

interface DevAction { id: string; action: string; booking_id: string | null; result_status: string; created_at: string; }

export function DevConnectorsPage() {
  const { t } = useTranslation();
  const qc = useQueryClient();
  const orgSlug = useOrgSlug();
  const [name, setName] = React.useState("");
  const [vendor, setVendor] = React.useState("claude-desktop");
  const [confirmPolicy, setConfirmPolicy] = React.useState(true);
  const [tokenOnce, setTokenOnce] = React.useState<string | null>(null);
  const [openId, setOpenId] = React.useState<string | null>(null);
  const [killTarget, setKillTarget] = React.useState<DevConnector | null>(null);

  const connectors = useQuery({
    queryKey: ["dev-connectors", orgSlug],
    queryFn: () => get<Page<DevConnector>>(`${DEV}/management/connectors`, { org_slug: orgSlug ?? undefined }),
    enabled: Boolean(orgSlug),
  });
  const actions = useQuery({
    queryKey: ["dev-connector-actions", openId],
    queryFn: () => get<Page<DevAction>>(`${DEV}/management/connectors/${openId}/actions?org_slug=${orgSlug}`),
    enabled: Boolean(openId && orgSlug),
  });

  const create = useMutation({
    mutationFn: () => post<{ token: string }>(`${DEV}/management/connectors?org_slug=${orgSlug}`,
      { name, vendor, agent_kind: "assistant", require_confirmation: confirmPolicy, mode: "live" }),
    onSuccess: (data) => { setTokenOnce(data.token ?? null); setName(""); void qc.invalidateQueries({ queryKey: ["dev-connectors"] }); },
    onError: (e) => toast.error(errorText(e)),
  });
  const kill = useMutation({
    mutationFn: (id: string) => del(`${DEV}/management/connectors/${id}?org_slug=${orgSlug}`),
    onSuccess: () => void qc.invalidateQueries({ queryKey: ["dev-connectors"] }),
    onError: (e) => toast.error(errorText(e)),
  });
  const regenerate = useMutation({
    mutationFn: (id: string) => post<{ token: string }>(`${DEV}/management/connectors/${id}/regenerate?org_slug=${orgSlug}`, {}),
    onSuccess: (data) => { setTokenOnce(data.token ?? null); void qc.invalidateQueries({ queryKey: ["dev-connectors"] }); },
    onError: (e) => toast.error(errorText(e)),
  });

  return (
    <div>
      <PageHeader title={t("dev.connectorsTitle")} description={t("dev.connectorsDescription")} />
      {tokenOnce && (
        <Card className="mb-4 border-amber-500/40">
          <CardContent className="flex items-center gap-3 p-3 text-sm">
            <ShieldAlert className="h-4 w-4 text-amber-500" />
            <code className="flex-1 break-all">{tokenOnce}</code>
            <Button variant="outline" size="sm" onClick={() => { void navigator.clipboard.writeText(tokenOnce); toast.success(t("dev.copyHint")); }}>
              <Copy className="h-3.5 w-3.5" />
            </Button>
          </CardContent>
          <p className="px-4 pb-3 text-xs text-muted-foreground">{t("dev.connectorTokenOnce")} — MCP endpoint: <code>POST /api/v1/dev/mcp</code></p>
        </Card>
      )}
      <Card className="mb-4">
        <CardContent className="flex flex-wrap items-end gap-3 p-4">
          <div className="min-w-52 flex-1"><Field label={t("dev.connectorName")}>
            <Input value={name} onChange={(e) => setName(e.target.value)} placeholder="Claude for the sales team" />
          </Field></div>
          <div className="min-w-40"><Field label={t("dev.connectorVendor")}>
            <Select value={vendor} onChange={(e) => setVendor(e.target.value)}>
              <option value="claude-desktop">Claude</option><option value="openai-gpt">OpenAI GPT</option>
              <option value="gemini">Gemini</option><option value="custom">Custom agent</option>
              <option value="slack">Slack bot</option>
            </Select>
          </Field></div>
          <label className="flex items-center gap-2 pb-2 text-sm">
            <Checkbox checked={confirmPolicy} onChange={(e) => setConfirmPolicy(e.target.checked)} />
            {t("dev.connectorPolicy")}
          </label>
          <Button onClick={() => create.mutate()} disabled={!name || create.isPending}>
            <PlugZap className="mr-2 h-4 w-4" />Create
          </Button>
        </CardContent>
      </Card>

      {connectors.isLoading ? <Skeleton className="h-32" /> : (connectors.data?.items ?? []).length === 0 ? (
        <EmptyState icon={<PlugZap className="h-8 w-8" />} title={t("dev.noConnectors")} />
      ) : (
        <div className="space-y-2">
          {(connectors.data?.items ?? []).map((c) => (
            <Card key={c.id} className="p-4">
              <div className="flex flex-wrap items-center gap-2">
                <span className="text-sm font-semibold">{c.name}</span>
                <code className="text-xs text-muted-foreground">{c.token_prefix}…</code>
                <Badge variant={c.status === "active" ? "success" : "destructive"}>{c.status}</Badge>
                <Badge variant="outline">{c.mode}</Badge>
                <span className="text-xs text-muted-foreground">{c.bookings_created} bookings</span>
                <div className="ml-auto flex gap-1">
                  <Button variant="outline" size="sm" onClick={() => regenerate.mutate(c.id)}>{t("dev.regenerate")}</Button>
                  <ConfirmDialog
                    open={killTarget?.id === c.id}
                    onClose={() => setKillTarget(null)}
                    onConfirm={() => { kill.mutate(c.id); setKillTarget(null); }}
                    title={t("dev.killSwitch")}
                    description={c.name}
                    confirmLabel={t("dev.killSwitch")}
                    destructive
                  />
                  <Button variant="ghost" size="sm" onClick={() => setOpenId(openId === c.id ? null : c.id)}>
                    {t("dev.connectorActions")}
                  </Button>
                </div>
              </div>
              {openId === c.id && (
                <div className="mt-3 rounded-md border p-3">
                  {actions.isLoading ? <Skeleton className="h-16" /> : (
                    <ul className="space-y-1 text-xs">
                      {(actions.data?.items ?? []).slice(0, 10).map((a) => (
                        <li key={a.id} className="flex gap-2">
                          <Badge variant={a.result_status === "ok" ? "success" : "destructive"}>{a.result_status}</Badge>
                          <span className="font-mono">{a.action}</span>
                          <span className="text-muted-foreground">{new Date(a.created_at).toLocaleString()}</span>
                        </li>
                      ))}
                    </ul>
                  )}
                </div>
              )}
            </Card>
          ))}
        </div>
      )}
    </div>
  );
}

/* ===================== usage ===================== */

interface UsageResponse {
  totals: { requests: number; errors: number; error_rate_pct: number };
  latency_p95_ms: number | null;
  daily: { day: string; calls: number; errors: number }[];
  by_key: { key_prefix: string; calls: number; errors: number }[];
  by_connector: { connector: string; actions: number; bookings: number }[];
}

export function DevUsagePage() {
  const { t } = useTranslation();
  const orgSlug = useOrgSlug();
  const usage = useQuery({
    queryKey: ["dev-usage-dash", orgSlug],
    queryFn: () => get<UsageResponse>(`${DEV}/management/usage`, { org_slug: orgSlug ?? undefined, days: 30 }),
    enabled: Boolean(orgSlug),
  });
  const data = usage.data;
  const chart = (data?.daily ?? []).map((d) => ({ day: d.day.slice(5), calls: d.calls, errors: d.errors }));

  return (
    <div>
      <PageHeader title={t("dev.usageTitle")} />
      <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
        <KpiCard label={t("dev.usageRequests")} value={data?.totals.requests ?? 0} loading={usage.isLoading} icon={<Zap className="h-4 w-4" />} />
        <KpiCard label={t("dev.usageErrors")} value={data?.totals.errors ?? 0} loading={usage.isLoading} />
        <KpiCard label={t("dev.usageErrorRate")} value={`${data?.totals.error_rate_pct ?? 0}%`} loading={usage.isLoading} />
        <KpiCard label={t("dev.usageP95")} value={`${data?.latency_p95_ms ?? 0} ms`} loading={usage.isLoading} />
      </div>
      <Card className="mt-4">
        <CardHeader><CardTitle className="text-sm">{t("dev.usageDaily")}</CardTitle></CardHeader>
        <CardContent className="h-64">
          <ResponsiveContainer width="100%" height="100%">
            <AreaChart data={chart}>
              <CartesianGrid strokeDasharray="3 3" opacity={0.3} />
              <XAxis dataKey="day" fontSize={11} />
              <YAxis fontSize={11} allowDecimals={false} />
              <Tooltip />
              <Area type="monotone" dataKey="calls" stroke="#6366f1" fill="#6366f1" fillOpacity={0.18} />
              <Area type="monotone" dataKey="errors" stroke="#ef4444" fill="#ef4444" fillOpacity={0.14} />
            </AreaChart>
          </ResponsiveContainer>
        </CardContent>
      </Card>
      <div className="mt-4 grid gap-4 lg:grid-cols-2">
        <Card>
          <CardHeader><CardTitle className="text-sm">{t("dev.usagePerKey")}</CardTitle></CardHeader>
          <CardContent>
            <ul className="space-y-1 text-sm">
              {(data?.by_key ?? []).map((k) => (
                <li key={k.key_prefix} className="flex justify-between">
                  <code>{k.key_prefix}…</code><span>{k.calls} calls · {k.errors} errors</span>
                </li>
              ))}
              {(data?.by_key ?? []).length === 0 && <li className="text-muted-foreground">—</li>}
            </ul>
          </CardContent>
        </Card>
        <Card>
          <CardHeader><CardTitle className="text-sm">{t("dev.connectorsTitle")}</CardTitle></CardHeader>
          <CardContent>
            <ul className="space-y-1 text-sm">
              {(data?.by_connector ?? []).map((c) => (
                <li key={c.connector} className="flex justify-between">
                  <span>{c.connector}</span><span>{c.actions} actions · {c.bookings} bookings</span>
                </li>
              ))}
              {(data?.by_connector ?? []).length === 0 && <li className="text-muted-foreground">—</li>}
            </ul>
          </CardContent>
        </Card>
      </div>
    </div>
  );
}

/* ===================== marketplace apps ===================== */

interface DevApp {
  id: string; slug: string; name: string; status: string; scopes: string[];
  install_count: number; is_verified: boolean; created_at: string;
}

export function DevAppsPage() {
  const { t } = useTranslation();
  const qc = useQueryClient();
  const orgSlug = useOrgSlug();
  const [name, setName] = React.useState("");
  const [redirectUris, setRedirectUris] = React.useState("");
  const [secretOnce, setSecretOnce] = React.useState<string | null>(null);

  const apps = useQuery({
    queryKey: ["dev-apps", orgSlug],
    queryFn: () => get<Page<DevApp>>(`${DEV}/management/apps`, { org_slug: orgSlug ?? undefined }),
    enabled: Boolean(orgSlug),
  });
  const create = useMutation({
    mutationFn: () => post<{ client_secret: string }>(`${DEV}/management/apps?org_slug=${orgSlug}`,
      { name, redirect_uris: redirectUris.split(",").map((s) => s.trim()).filter(Boolean),
        scopes: ["read:bookings", "read:event_types", "read:availability"] }),
    onSuccess: (data) => { setSecretOnce(data.client_secret ?? null); setName(""); void qc.invalidateQueries({ queryKey: ["dev-apps"] }); },
    onError: (e) => toast.error(errorText(e)),
  });
  const submit = useMutation({
    mutationFn: (id: string) => post(`${DEV}/management/apps/${id}?org_slug=${orgSlug}`, { action: "submit_review" }),
    onSuccess: () => void qc.invalidateQueries({ queryKey: ["dev-apps"] }),
    onError: (e) => toast.error(errorText(e)),
  });

  return (
    <div>
      <PageHeader title={t("dev.appsTitle")} description={t("dev.appsDescription")} />
      {secretOnce && (
        <Card className="mb-4 border-amber-500/40">
          <CardContent className="flex items-center gap-3 p-3 text-sm">
            <ShieldAlert className="h-4 w-4 text-amber-500" />
            <code className="flex-1 break-all">{secretOnce}</code>
            <Button variant="outline" size="sm" onClick={() => { void navigator.clipboard.writeText(secretOnce); toast.success(t("dev.copyHint")); }}>
              <Copy className="h-3.5 w-3.5" />
            </Button>
          </CardContent>
          <p className="px-4 pb-3 text-xs text-muted-foreground">{t("dev.appSecretOnce")}</p>
        </Card>
      )}
      <Card className="mb-4">
        <CardContent className="flex flex-wrap items-end gap-3 p-4">
          <div className="min-w-52 flex-1"><Field label={t("dev.appName")}>
            <Input value={name} onChange={(e) => setName(e.target.value)} />
          </Field></div>
          <div className="min-w-64 flex-1"><Field label={t("dev.appRedirectUris")}>
            <Input value={redirectUris} onChange={(e) => setRedirectUris(e.target.value)}
              placeholder="https://yourapp.com/callback" />
          </Field></div>
          <Button onClick={() => create.mutate()} disabled={!name || !redirectUris || create.isPending}>Register</Button>
        </CardContent>
      </Card>
      {apps.isLoading ? <Skeleton className="h-24" /> : (apps.data?.items ?? []).length === 0 ? (
        <EmptyState title={t("dev.noApps")} />
      ) : (
        <div className="space-y-2">
          {(apps.data?.items ?? []).map((a) => (
            <Card key={a.id} className="flex flex-wrap items-center gap-2 p-4">
              <span className="text-sm font-semibold">{a.name}</span>
              <Badge variant="outline">{a.slug}</Badge>
              <Badge variant={a.status === "approved" ? "success" : a.status === "pending" ? "warning" : "destructive"}>
                {a.status}
              </Badge>
              {a.is_verified && <BadgeCheck className="h-4 w-4 text-sky-500" />}
              <span className="text-xs text-muted-foreground">{a.install_count} {t("dev.appInstalls")}</span>
              {a.status !== "approved" && (
                <Button variant="outline" size="sm" className="ml-auto"
                  onClick={() => submit.mutate(a.id)} disabled={submit.isPending}>
                  <Send className="mr-1 h-3.5 w-3.5" />{t("dev.appSubmitReview")}
                </Button>
              )}
            </Card>
          ))}
        </div>
      )}
    </div>
  );
}

/* ===================== API reference (try-it console) ===================== */

interface OpenApiPathEntry { [method: string]: { summary?: string; "x-required-scopes"?: string[] } }

// The try-it key is an sk_ secret: keep it in a module variable, NEVER in
// localStorage. A page refresh loses it by design — re-paste to try again.
let devTryItKey = "";
// Purge legacy copies older builds may have left on disk.
if (typeof localStorage !== "undefined") localStorage.removeItem("aether.dev_key");

export function DevDocsPage() {
  const { t } = useTranslation();
  const spec = useQuery({ queryKey: ["dev-openapi"], queryFn: () => get<{ paths: Record<string, OpenApiPathEntry> }>(`${DEV}/openapi.json`) });
  const [selected, setSelected] = React.useState<{ path: string; method: string } | null>(null);
  const [body, setBody] = React.useState("{}");
  const [response, setResponse] = React.useState<string>("");
  const [busy, setBusy] = React.useState(false);

  const entries = React.useMemo(() => {
    const rows: { path: string; method: string; summary: string }[] = [];
    for (const [path, methods] of Object.entries(spec.data?.paths ?? {})) {
      for (const [method, op] of Object.entries(methods)) {
        if (["get", "post", "patch", "delete"].includes(method)) {
          rows.push({ path: `/api/v1/dev${path}`, method: method.toUpperCase(), summary: op.summary ?? "" });
        }
      }
    }
    return rows;
  }, [spec.data]);

  const send = async () => {
    if (!selected) return;
    setBusy(true);
    try {
      const headers: Record<string, string> = { "Content-Type": "application/json", Authorization: `Bearer ${devTryItKey}` };
      const resp = await fetch(selected.path, { method: selected.method, headers, body: selected.method === "GET" ? undefined : body });
      const text = await resp.text();
      setResponse(`HTTP ${resp.status}\n\n${text.slice(0, 4000)}`);
    } catch (e) {
      setResponse(String(e));
    } finally {
      setBusy(false);
    }
  };

  return (
    <div>
      <PageHeader title={t("dev.docsTitle")} description={t("dev.endpointsHint")}
        actions={<a href={`${DEV}/openapi.json`} target="_blank" rel="noreferrer">
          <Button variant="outline" size="sm"><ExternalLink className="mr-1 h-3.5 w-3.5" />openapi.json</Button>
        </a>} />
      <div className="grid gap-4 lg:grid-cols-2">
        <Card className="max-h-[70vh] overflow-y-auto p-2">
          {entries.map((e) => (
            <button key={`${e.method} ${e.path}`} onClick={() => setSelected({ path: e.path, method: e.method })}
              className={cn("flex w-full items-center gap-2 rounded-md px-2 py-1.5 text-left text-xs hover:bg-accent",
                selected?.path === e.path && selected?.method === e.method && "bg-primary/10")}>
              <Badge variant={e.method === "GET" ? "secondary" : e.method === "DELETE" ? "destructive" : "default"}>{e.method}</Badge>
              <span className="font-mono">{e.path}</span>
              <span className="ml-auto truncate text-muted-foreground">{e.summary}</span>
            </button>
          ))}
        </Card>
        <Card>
          <CardHeader><CardTitle className="text-sm">{t("dev.docsTryIt")}</CardTitle></CardHeader>
          <CardContent className="space-y-3">
            <p className="font-mono text-xs">{selected ? `${selected.method} ${selected.path}` : "—"}</p>
            {selected && selected.method !== "GET" && (
              <Field label={t("dev.docsRequestBody")}>
                <Textarea rows={6} value={body} onChange={(e) => setBody(e.target.value)} className="font-mono text-xs" />
              </Field>
            )}
            <div className="flex items-center gap-2">
              <Button onClick={() => void send()} disabled={!selected || busy}>
                <Send className="mr-1 h-3.5 w-3.5" />{t("dev.docsSend")}
              </Button>
              <Input
                type="password"
                placeholder="sk_test_… (kept in memory only — a refresh clears it)"
                className="max-w-xs font-mono text-xs"
                autoComplete="off"
                onChange={(e) => { devTryItKey = e.target.value.trim(); }}
              />
            </div>
            {response && (
              <div>
                <Label>{t("dev.docsResponse")}</Label>
                <pre className="max-h-72 overflow-auto rounded-md bg-muted p-3 text-xs">{response}</pre>
              </div>
            )}
          </CardContent>
        </Card>
      </div>
    </div>
  );
}
