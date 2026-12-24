/** Aether X — the conversational scheduling workspace.
 *
 * Design rules (deliberately enforced here):
 *  - warm, human prose — never a terminal or raw-JSON view;
 *  - rich inline cards (confirmation cards, quota meter, suggestion chips);
 *  - the AetherSchedule logo is Aether X's avatar, wrapped in a soft
 *    indigo/violet pulsing aura while thinking, with live reasoning pills
 *    ("Scanning your availability…") streamed over SSE;
 *  - a persistent history sidebar: new threads, search, rename, pin, resume.
 */
import * as React from "react";
import { Link } from "react-router-dom";
import { useTranslation } from "react-i18next";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import {
  Check, MessageSquare, Pin, PinOff, Plus, Search, Send, Sparkles, Trash2, X,
} from "lucide-react";

import { ApiError, get, patch, post, del } from "@/lib/api";
import { Button } from "@/components/ui/button";
import { Card, CardContent } from "@/components/ui/card";
import { Skeleton } from "@/components/ui/skeleton";
import { cn } from "@/lib/utils";
import { useAuthStore } from "@/lib/auth";

/* ---------------- types ---------------- */

interface AetherStatus {
  tier: "guidance" | "full" | "org";
  autonomous: boolean;
  tools: string[];
  quota: { limit: number; used: number; remaining: number | null };
}

interface SessionRow {
  id: string;
  title: string;
  pinned: boolean;
  updated_at: string;
}

interface ChatMessage {
  id: string;
  role: "user" | "assistant" | "system";
  content: string;
  steps?: string[];
  tool_calls?: { name: string; args?: Record<string, unknown> }[];
  confirmation?: ConfirmationCard | null;
}

interface ConfirmationCard {
  tool: string;
  question: string;
  args: Record<string, unknown>;
  confirm_label?: string;
  cancel_label?: string;
}

interface StreamEvent {
  type: string;
  text?: string;
  card?: ConfirmationCard;
  message_id?: string;
  content?: string;
  steps?: string[];
  quota?: AetherStatus["quota"];
  code?: string;
  message?: string;
  details?: { entitlement?: string; required_plan?: string };
}

const SUGGESTIONS = [
  "What's on my schedule this week?",
  "Summarize today",
  "Create a 45-minute intro call",
  "Show my team utilization",
  "Any no-shows this month?",
];

/* ---------------- SSE plumbing ---------------- */

function useChatStream() {
  const [messages, setMessages] = React.useState<ChatMessage[]>([]);
  const [streaming, setStreaming] = React.useState(false);
  const [steps, setSteps] = React.useState<string[]>([]);
  const [quota, setQuota] = React.useState<AetherStatus["quota"] | null>(null);
  const [error, setError] = React.useState<StreamEvent | null>(null);
  const abortRef = React.useRef<AbortController | null>(null);

  const stop = React.useCallback(() => {
    abortRef.current?.abort();
    setStreaming(false);
  }, []);

  const send = React.useCallback(
    async (session: SessionRow | null, input: string, confirmAction?: ConfirmationCard | null) => {
      if (!session || streaming) return;
      setError(null);
      setSteps([]);
      if (input) {
        setMessages((m) => [...m, { id: `local-${Date.now()}`, role: "user", content: input }]);
      } else if (confirmAction) {
        setMessages((m) => [...m, { id: `local-${Date.now()}`, role: "user", content: "Confirm" }]);
      }
      setStreaming(true);
      const controller = new AbortController();
      abortRef.current = controller;
      const token = useAuthStore.getState().accessToken;

      try {
        const resp = await fetch("/api/v1/aether-x/chat", {
          method: "POST",
          headers: {
            "Content-Type": "application/json",
            ...(token ? { Authorization: `Bearer ${token}` } : {}),
          },
          body: JSON.stringify({
            session_id: session.id,
            message: input || undefined,
            confirm_action: confirmAction || undefined,
          }),
          signal: controller.signal,
        });
        if (!resp.ok || !resp.body) {
          const data = await resp.json().catch(() => undefined);
          const err = (data && data.error) || {};
          setError({ type: "error", code: err.code || "error", message: err.message || resp.statusText, details: err.details });
          setStreaming(false);
          return;
        }
        const reader = resp.body.getReader();
        const decoder = new TextDecoder();
        let buffer = "";
        let assistantText = "";
        for (;;) {
          const { done, value } = await reader.read();
          if (done) break;
          buffer += decoder.decode(value, { stream: true });
          const frames = buffer.split("\n\n");
          buffer = frames.pop() ?? "";
          for (const frame of frames) {
            const eventMatch = frame.match(/^event: (.+)$/m);
            const dataMatch = frame.match(/^data: (.+)$/m);
            if (!eventMatch || !dataMatch) continue;
            const type = eventMatch[1];
            let payload: StreamEvent;
            try {
              payload = JSON.parse(dataMatch[1]);
            } catch {
              continue;
            }
            if (type === "step") {
              setSteps((s) => [...s, payload.text ?? ""]);
            } else if (type === "delta") {
              assistantText += payload.text ?? "";
              setMessages((m) => {
                const last = m[m.length - 1];
                if (last && last.id.startsWith("stream-")) {
                  return [...m.slice(0, -1), { ...last, content: assistantText }];
                }
                return [...m, { id: "stream-1", role: "assistant", content: assistantText }];
              });
            } else if (type === "confirmation") {
              setMessages((m) => [
                ...m,
                { id: `conf-${Date.now()}`, role: "assistant", content: payload.card?.question ?? "", confirmation: payload.card ?? null },
              ]);
            } else if (type === "result") {
              const finalContent = payload.content ?? assistantText;
              setMessages((m) => {
                const withoutStream = m.filter((x) => !x.id.startsWith("stream-"));
                return [...withoutStream, {
                  id: payload.message_id ?? `res-${Date.now()}`,
                  role: "assistant",
                  content: finalContent,
                  steps: payload.steps,
                }];
              });
              if (payload.quota) setQuota(payload.quota);
            } else if (type === "error") {
              setError(payload);
            }
          }
        }
      } catch (e) {
        if ((e as Error).name !== "AbortError") {
          setError({ type: "error", code: "stream_failed", message: String((e as Error).message || e) });
        }
      } finally {
        setStreaming(false);
        setSteps([]);
        abortRef.current = null;
      }
    },
    [streaming],
  );

  return { messages, setMessages, send, stop, streaming, steps, quota, error, setError };
}

/* ---------------- thinking animation ---------------- */

function ThinkingIndicator({ steps }: { steps: string[] }) {
  return (
    <div className="flex items-start gap-3">
      <AetherAvatar thinking />
      <div className="mt-1 space-y-2">
        <div className="flex items-center gap-2 text-sm text-muted-foreground">
          <span className="relative flex h-2 w-2">
            <span className="absolute inline-flex h-full w-full animate-ping rounded-full bg-indigo-400 opacity-75" />
            <span className="relative inline-flex h-2 w-2 rounded-full bg-indigo-500" />
          </span>
          Aether X {steps.length ? "" : "is thinking…"}
        </div>
        {steps.map((s, i) => (
          <div key={i} className="flex items-center gap-2 text-xs text-muted-foreground">
            <span className="h-1 w-1 rounded-full bg-violet-400" />
            {s}
          </div>
        ))}
      </div>
    </div>
  );
}

function AetherAvatar({ thinking = false, size = 36 }: { thinking?: boolean; size?: number }) {
  return (
    <span className={cn("relative inline-flex shrink-0 items-center justify-center rounded-full", thinking && "aether-x-aura")} style={{ width: size, height: size }}>
      <img src="/logo-symbol.png" alt="Aether X" className="rounded-full" style={{ width: size - 6, height: size - 6 }} />
    </span>
  );
}

/* ---------------- confirmation card ---------------- */

function ConfirmationCardView({ card, onConfirm, onCancel, disabled }: {
  card: ConfirmationCard;
  onConfirm: () => void;
  onCancel: () => void;
  disabled?: boolean;
}) {
  const { t } = useTranslation();
  return (
    <Card className="border-amber-300/70 bg-amber-50/60 dark:border-amber-500/40 dark:bg-amber-950/30">
      <CardContent className="p-4">
        <div className="flex items-center gap-2 text-sm font-semibold">
          <Sparkles className="h-4 w-4 text-amber-600" />
          {card.question}
        </div>
        <div className="mt-3 flex gap-2">
          <Button size="sm" onClick={onConfirm} disabled={disabled}>{card.confirm_label ?? t("common.confirm")}</Button>
          <Button size="sm" variant="outline" onClick={onCancel} disabled={disabled}>{card.cancel_label ?? t("common.cancel")}</Button>
        </div>
      </CardContent>
    </Card>
  );
}

/* ---------------- history sidebar ---------------- */

function HistorySidebar({
  sessions, active, onSelect, onNew, collapsed, onToggle, status,
}: {
  sessions: SessionRow[];
  active: string | null;
  onSelect: (s: SessionRow) => void;
  onNew: () => void;
  collapsed: boolean;
  onToggle: () => void;
  status?: AetherStatus | null;
}) {
  const { t } = useTranslation();
  const qc = useQueryClient();
  const [q, setQ] = React.useState("");
  const [renaming, setRenaming] = React.useState<string | null>(null);
  const [renameValue, setRenameValue] = React.useState("");

  const filtered = sessions.filter((s) => s.title.toLowerCase().includes(q.toLowerCase()));

  const togglePin = async (s: SessionRow) => {
    await patch(`/aether-x/sessions/${s.id}`, { pinned: !s.pinned });
    qc.invalidateQueries({ queryKey: ["aether-sessions"] });
  };
  const rename = async (s: SessionRow) => {
    if (renameValue.trim()) {
      await patch(`/aether-x/sessions/${s.id}`, { title: renameValue.trim() });
      qc.invalidateQueries({ queryKey: ["aether-sessions"] });
    }
    setRenaming(null);
  };
  const remove = async (s: SessionRow) => {
    await del(`/aether-x/sessions/${s.id}`);
    qc.invalidateQueries({ queryKey: ["aether-sessions"] });
    if (active === s.id) onNew();
  };

  return (
    <aside className={cn("flex h-full flex-col border-r bg-card", collapsed ? "w-12" : "w-64")}>
      <div className="flex h-12 items-center gap-2 border-b px-2">
        <AetherAvatar size={28} />
        {!collapsed && <span className="text-sm font-semibold">Aether X</span>}
        <button className="ml-auto rounded p-1 text-muted-foreground hover:bg-accent" onClick={onToggle} aria-label="collapse history">
          {collapsed ? <MessageSquare className="h-4 w-4" /> : <X className="h-4 w-4" />}
        </button>
      </div>
      {!collapsed && (
        <>
          <div className="p-2">
            <Button className="w-full justify-start gap-2" size="sm" onClick={onNew}>
              <Plus className="h-4 w-4" /> {t("aether.newChat")}
            </Button>
          </div>
          <div className="px-2 pb-2">
            <div className="flex items-center gap-1.5 rounded-md border border-input px-2">
              <Search className="h-3.5 w-3.5 text-muted-foreground" />
              <input
                value={q}
                onChange={(e) => setQ(e.target.value)}
                placeholder={t("aether.search")}
                className="h-8 w-full bg-transparent text-sm outline-none"
              />
            </div>
          </div>
          <nav className="flex-1 space-y-0.5 overflow-y-auto px-2 pb-2 scrollbar-thin">
            {filtered.map((s) => (
              <div key={s.id} className={cn("group flex items-center rounded-md px-2", active === s.id ? "bg-primary/10" : "hover:bg-accent")}>
                {renaming === s.id ? (
                  <input
                    autoFocus
                    value={renameValue}
                    onChange={(e) => setRenameValue(e.target.value)}
                    onKeyDown={(e) => e.key === "Enter" && rename(s)}
                    onBlur={() => rename(s)}
                    className="h-9 w-full bg-transparent text-sm outline-none"
                  />
                ) : (
                  <button className="flex h-9 min-w-0 flex-1 items-center text-left" onClick={() => onSelect(s)}>
                    {s.pinned && <Pin className="mr-1.5 h-3 w-3 shrink-0 text-primary" />}
                    <span className="truncate text-sm">{s.title}</span>
                  </button>
                )}
                <span className="ml-1 hidden shrink-0 gap-0.5 group-hover:flex">
                  <button className="rounded p-1 text-muted-foreground hover:text-foreground"
                          onClick={() => togglePin(s)} title={s.pinned ? t("aether.unpin") : t("aether.pin")}>
                    {s.pinned ? <PinOff className="h-3.5 w-3.5" /> : <Pin className="h-3.5 w-3.5" />}
                  </button>
                  <button className="rounded p-1 text-muted-foreground hover:text-destructive" onClick={() => remove(s)} title={t("common.delete")}>
                    <Trash2 className="h-3.5 w-3.5" />
                  </button>
                </span>
              </div>
            ))}
            {filtered.length === 0 && <p className="px-2 py-4 text-xs text-muted-foreground">{t("aether.noHistory")}</p>}
          </nav>
          {status && (
            <div className="border-t px-3 py-2 text-2xs text-muted-foreground">
              {t("aether.tierLabel")}: <span className="font-medium text-foreground">{status.tier}</span>
              {status.quota.limit >= 0 && (
                <span className="ml-1">· {Math.max(0, status.quota.limit - status.quota.used)}/{status.quota.limit} {t("aether.remaining")}</span>
              )}
            </div>
          )}
        </>
      )}
    </aside>
  );
}

/* ---------------- main workspace ---------------- */

export function AetherXWorkspace() {
  const { t } = useTranslation();
  const qc = useQueryClient();
  const [active, setActive] = React.useState<SessionRow | null>(null);
  const [collapsed, setCollapsed] = React.useState(false);
  const [input, setInput] = React.useState("");
  const [justCreated, setJustCreated] = React.useState(false);
  const bottomRef = React.useRef<HTMLDivElement>(null);

  const status = useQuery<AetherStatus>({
    queryKey: ["aether-status"],
    queryFn: () => get<AetherStatus>("/aether-x/status"),
  });
  const sessions = useQuery<{ sessions: SessionRow[] }>({
    queryKey: ["aether-sessions"],
    queryFn: () => get<{ sessions: SessionRow[] }>("/aether-x/sessions"),
  });

  const { messages, setMessages, send, stop, streaming, steps, quota, error, setError } = useChatStream();

  const history = useQuery<{ messages: ChatMessage[] }>({
    queryKey: ["aether-messages", active?.id],
    queryFn: () => get<{ messages: ChatMessage[] }>(`/aether-x/sessions/${active!.id}/messages`),
    enabled: Boolean(active?.id) && !justCreated,
  });

  React.useEffect(() => {
    if (history.data?.messages && active) setMessages(history.data.messages);
  }, [history.data, active, setMessages]);

  React.useEffect(() => {
    bottomRef.current?.scrollIntoView({ behavior: "smooth" });
  }, [messages, steps, streaming]);

  const newChat = async (): Promise<SessionRow | null> => {
    try {
      const created = await post<{ session: SessionRow }>("/aether-x/sessions/new", {});
      qc.invalidateQueries({ queryKey: ["aether-sessions"] });
      setJustCreated(true);
      setMessages([]);
      setActive(created.session);
      return created.session;
    } catch {
      return null;
    }
  };

  const selectSession = (s: SessionRow) => {
    setActive(s);
    setJustCreated(false);
  };

  const submit = async (text?: string) => {
    const value = (text ?? input).trim();
    if (!value && !streaming) return;
    // Thread the freshly created session straight into send() — reading the
    // `active` state here would still be the pre-creation null and the first
    // message would land in a stale/old session (or vanish).
    const target = active ?? (await newChat());
    if (!target) return;
    setInput("");
    setJustCreated(false);
    await send(target, value);
    qc.invalidateQueries({ queryKey: ["aether-sessions"] });
  };

  const confirmCard = (card: ConfirmationCard) => {
    void send(active, "", card);
  };

  const errorIsEntitlement = error?.code === "entitlement_required";

  return (
    <div className="flex h-[calc(100vh-8.5rem)] overflow-hidden rounded-xl border bg-background">
      <HistorySidebar
        sessions={sessions.data?.sessions ?? []}
        active={active?.id ?? null}
        onSelect={selectSession}
        onNew={newChat}
        collapsed={collapsed}
        onToggle={() => setCollapsed((v) => !v)}
        status={status.data}
      />
      <div className="flex min-w-0 flex-1 flex-col">
        {/* header */}
        <div className="flex h-12 items-center gap-2 border-b px-4">
          <AetherAvatar size={28} />
          <span className="text-sm font-semibold">Aether X</span>
          <span className="rounded-full bg-primary/10 px-2 py-0.5 text-2xs font-medium text-primary">
            {status.data ? t(`aetherX.tier.${status.data.tier}`) : ""}
          </span>
        </div>

        {/* stream */}
        <div className="flex-1 space-y-4 overflow-y-auto px-4 py-5">
          {messages.length === 0 && !streaming && (
            <div className="mx-auto max-w-lg pt-8 text-center">
              <AetherAvatar size={64} thinking />
              <h2 className="mt-4 text-lg font-semibold">{t("aether.hello")}</h2>
              <p className="mt-1 text-sm text-muted-foreground">{t("aether.intro")}</p>
              <div className="mt-5 flex flex-wrap justify-center gap-2">
                {SUGGESTIONS.map((s) => (
                  <button key={s}
                    className="rounded-full border px-3 py-1.5 text-xs text-muted-foreground transition-colors hover:border-primary hover:text-primary"
                    onClick={() => submit(s)}>
                    {s}
                  </button>
                ))}
              </div>
            </div>
          )}

          {messages.map((m) => (
            <div key={m.id} className={cn("flex items-start gap-3", m.role === "user" && "justify-end")}>
              {m.role === "assistant" && <AetherAvatar size={32} />}
              <div className={cn("max-w-[75%] rounded-2xl px-4 py-2.5 text-sm leading-relaxed",
                m.role === "user" ? "bg-primary text-primary-foreground" : "bg-muted/70")}>
                <p className="whitespace-pre-wrap">{m.content}</p>
                {m.confirmation && (
                  <div className="mt-2">
                    <ConfirmationCardView
                      card={m.confirmation}
                      disabled={streaming}
                      onConfirm={() => confirmCard(m.confirmation!)}
                      onCancel={() => setMessages((prev) => prev.map((x) => (x.id === m.id ? { ...x, confirmation: null } : x)))}
                    />
                  </div>
                )}
              </div>
            </div>
          ))}

          {streaming && <ThinkingIndicator steps={steps} />}

          {error && (
            <div className="mx-auto max-w-md rounded-xl border border-destructive/40 bg-destructive/10 p-4 text-sm">
              <p className="font-medium">{t("aether.errorTitle")}</p>
              <p className="mt-1 text-muted-foreground">{error.message}</p>
              <button className="ml-2 text-muted-foreground hover:text-foreground" onClick={() => setError(null)}>✕</button>
            </div>
          )}
          <div ref={bottomRef} />
        </div>

        {/* composer */}
        <div className="border-t p-3">
          <div className="mx-auto flex max-w-3xl items-end gap-2">
            <textarea
              value={input}
              rows={1}
              onChange={(e) => setInput(e.target.value)}
              onKeyDown={(e) => {
                if (e.key === "Enter" && !e.shiftKey) {
                  e.preventDefault();
                  void submit();
                }
              }}
              placeholder={t("aether.placeholder")}
              className="max-h-32 min-h-10 flex-1 resize-none rounded-xl border border-input bg-transparent px-3 py-2 text-sm outline-none focus:ring-1 focus:ring-primary"
            />
            {streaming ? (
              <Button variant="outline" size="icon" onClick={stop} aria-label="stop">
                <X className="h-4 w-4" />
              </Button>
            ) : (
              <Button size="icon" onClick={() => void submit()} disabled={!input.trim()} aria-label="send">
                <Send className="h-4 w-4" />
              </Button>
            )}
          </div>
          {quota && quota.limit >= 0 && (
            <p className="mx-auto mt-1 max-w-3xl text-right text-2xs text-muted-foreground">
              {quota.used}/{quota.limit} {t("aether.messagesThisMonth")}
            </p>
          )}
        </div>
      </div>
    </div>
  );
}

/** Autonomous rules + activity log — Team & Enterprise. */
export function AetherXAutonomous() {
  const { t } = useTranslation();
  const qc = useQueryClient();
  const rules = useQuery({
    queryKey: ["aether-rules"],
    queryFn: () =>
      get<{
        rules: { kind: string; enabled: boolean; last_run_at: string | null }[];
        actions: { id: string; action_type: string; reason: string; status: string; payload: Record<string, unknown>; undoable: boolean; created_at: string }[];
      }>("/aether-x/autonomous/rules"),
    retry: false,
  });

  const toggle = async (kind: string, enabled: boolean) => {
    await post("/aether-x/autonomous/toggle", { kind, enabled });
    qc.invalidateQueries({ queryKey: ["aether-rules"] });
  };
  const runNow = async () => {
    await post("/aether-x/autonomous/run", {});
    qc.invalidateQueries({ queryKey: ["aether-rules"] });
  };
  const undo = async (id: string) => {
    await post(`/aether-x/autonomous/undo/${id}`, {});
    qc.invalidateQueries({ queryKey: ["aether-rules"] });
  };

  const labelFor: Record<string, string> = {
    auto_promote_waitlist: t("aether.ruleWaitlist"),
    conflict_guard: t("aether.ruleConflict"),
    no_show_recovery: t("aether.ruleNoShow"),
    pre_meeting_briefs: t("aether.ruleBriefs"),
  };

  return (
    <div className="space-y-4">
      <div className="flex items-center justify-between">
        <h1 className="text-xl font-bold tracking-tight">{t("aether.autonomousTitle")}</h1>
        <Button size="sm" variant="outline" onClick={runNow}>{t("aether.runNow")}</Button>
      </div>
      <div className="grid gap-3 md:grid-cols-2">
        {(rules.data?.rules ?? []).map((r) => (
          <Card key={r.kind}>
            <CardContent className="flex items-center gap-3 p-4">
              <div className="flex-1">
                <p className="text-sm font-medium">{labelFor[r.kind] ?? r.kind}</p>
                <p className="text-2xs text-muted-foreground">
                  {r.last_run_at ? `${t("aether.lastRun")}: ${new Date(r.last_run_at).toLocaleString()}` : t("aether.neverRun")}
                </p>
              </div>
              <button
                onClick={() => toggle(r.kind, !r.enabled)}
                className={cn("relative h-6 w-11 rounded-full transition-colors", r.enabled ? "bg-primary" : "bg-muted-foreground/30")}
                aria-label={r.kind}
              >
                <span className={cn("absolute top-0.5 h-5 w-5 rounded-full bg-white shadow transition-all", r.enabled ? "left-[1.375rem]" : "left-0.5")} />
              </button>
            </CardContent>
          </Card>
        ))}
        {rules.isPending && [0, 1, 2, 3].map((i) => <Skeleton key={i} className="h-16 rounded-xl" />)}
      </div>

      <h2 className="pt-2 text-lg font-semibold">{t("aether.activityLog")}</h2>
      <Card>
        <CardContent className="p-0">
          {(rules.data?.actions ?? []).length === 0 ? (
            <p className="p-6 text-sm text-muted-foreground">{t("aether.noActivity")}</p>
          ) : (
            <ul className="divide-y">
              {(rules.data?.actions ?? []).map((a) => (
                <li key={a.id} className="flex items-start gap-3 p-3 text-sm">
                  <span className={cn("mt-1 h-2 w-2 rounded-full",
                    a.status === "executed" ? "bg-emerald-500" : a.status === "undone" ? "bg-slate-400" : "bg-rose-500")} />
                  <div className="min-w-0 flex-1">
                    <p className="font-medium">{a.action_type}</p>
                    <p className="text-xs text-muted-foreground">{a.reason}</p>
                    <p className="text-2xs text-muted-foreground">{new Date(a.created_at).toLocaleString()}</p>
                  </div>
                  {a.undoable && a.status !== "undone" && (
                    <Button size="sm" variant="outline" onClick={() => undo(a.id)}>{t("aether.undo")}</Button>
                  )}
                  {a.status === "undone" && <span className="inline-flex items-center gap-1 text-2xs text-muted-foreground"><Check className="h-3 w-3" /> {t("aether.undone")}</span>}
                </li>
              ))}
            </ul>
          )}
        </CardContent>
      </Card>
    </div>
  );
}
