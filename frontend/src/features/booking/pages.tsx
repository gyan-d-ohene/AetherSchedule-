import * as React from "react";
import { Link, useLocation, useNavigate, useParams, useSearchParams } from "react-router-dom";
import { useTranslation } from "react-i18next";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  ArrowLeft, CheckCircle2, Clock, MapPin, Phone, Users, Video, X,
} from "lucide-react";

import { ApiError, api, get, post } from "@/lib/api";
import AltchaField from "@/components/AltchaField";
import { LOCALES } from "@/lib/locales";
import { cn, formatDateTime } from "@/lib/utils";
import { Avatar } from "@/components/ui/avatar";
import { Badge } from "@/components/ui/badge";
import { Button, buttonVariants } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Checkbox, Field, Input, Label, Textarea } from "@/components/ui/input";
import { Dialog, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { EmptyState } from "@/components/ui/empty";
import { Spinner } from "@/components/ui/skeleton";
import { Toaster, toast } from "@/components/ui/toast";

/* ===================== types ===================== */

export interface BookingQuestion {
  id: string;
  label: string;
  type: string;
  required?: boolean;
  options?: string[];
  help_text?: string | null;
  conditional_on?: string | null;
  conditional_values?: string | string[] | null;
}

export interface EventTypePublic {
  id: string;
  slug?: string | null;
  name: string;
  description?: string | null;
  duration_minutes?: number | null;
  duration_options?: number[] | null;
  color?: string | null;
  location_type?: string | null;
  location_value?: string | null;
  questions?: BookingQuestion[] | null;
  capacity?: number | null;
  requires_approval?: boolean | null;
  confirmation_message?: string | null;
}

export interface Slot {
  start: string;
  end: string;
  duration_minutes: number;
}

export interface SlotsResponse {
  available: Slot[];
  unavailable?: Slot[];
  event_type: EventTypePublic;
}

export interface BookingPageOrg {
  name: string;
  slug?: string;
  logo_url?: string | null;
  brand_color?: string | null;
}

export interface BookingPageData {
  org: BookingPageOrg;
  user?: { name: string; slug?: string; title?: string | null; avatar_url?: string | null } | null;
  users?: { slug: string; name: string; title?: string | null; avatar_url?: string | null }[] | null;
  event_types: EventTypePublic[];
}

export interface BookingRecord {
  id: string;
  status?: string | null;
  start: string;
  end?: string | null;
  duration_minutes?: number | null;
  event_type_id?: string | null;
  event_type_name?: string | null;
  event_type?: { id?: string; name?: string; duration_minutes?: number | null } | null;
  host_name?: string | null;
  attendee?: { name?: string | null; email?: string | null; phone?: string | null; timezone?: string | null } | null;
  location_type?: string | null;
  location_value?: string | null;
  answers?: Record<string, unknown> | null;
  confirmation_message?: string | null;
  management_token?: string | null;
  org_name?: string | null;
  org_logo_url?: string | null;
}

export interface HoldResponse {
  id?: string;
  hold_id?: string;
  expires_at?: string;
}

export interface WaitlistRecord {
  id?: string;
  entry_id?: string;
  position?: number;
  status?: string;
  attendee_name?: string;
  attendee_email?: string;
  event_type_id?: string;
}

type AnswerValue = string | number | boolean | string[];
type Answers = Record<string, AnswerValue>;
type Step = "events" | "slots" | "details" | "confirm";

/* ===================== helpers ===================== */

const EMAIL_RE = /^[^\s@]+@[^\s@]+\.[^\s@]+$/;

function intlLocale(locale: string): string {
  switch (locale) {
    case "zh-hans": return "zh-CN";
    case "ja": return "ja-JP";
    case "de": return "de-DE";
    case "fr": return "fr-FR";
    case "es": return "es-ES";
    default: return "en-US";
  }
}

function uuid(): string {
  const c = globalThis.crypto as Crypto | undefined;
  if (c && typeof c.randomUUID === "function") return c.randomUUID();
  return `id-${Date.now().toString(36)}-${Math.random().toString(36).slice(2)}`;
}

function withToken(path: string, token: string): string {
  return token ? `${path}?t=${encodeURIComponent(token)}` : path;
}

function dayKey(d: Date): string {
  const m = String(d.getMonth() + 1).padStart(2, "0");
  const day = String(d.getDate()).padStart(2, "0");
  return `${d.getFullYear()}-${m}-${day}`;
}

/** Google Calendar deep-link stamp: YYYYMMDDTHHmmSSZ */
function toGCalStamp(d: Date): string {
  return d.toISOString().replace(/[-:]/g, "").replace(".000", "");
}

function locationLabel(type: string | null | undefined, t: (k: string) => string): string {
  switch (type) {
    case "link": return t("booking.locationLink");
    case "phone": return t("booking.locationPhone");
    case "in_person": return t("booking.locationInPerson");
    default: return t("booking.locationTba");
  }
}

function locationIcon(type: string | null | undefined): React.ReactNode {
  if (type === "link") return <Video className="h-3.5 w-3.5" />;
  if (type === "phone") return <Phone className="h-3.5 w-3.5" />;
  if (type === "in_person") return <MapPin className="h-3.5 w-3.5" />;
  return null;
}

type StatusVariant = "success" | "warning" | "destructive" | "secondary";

function statusInfo(status: string | null | undefined, t: (k: string) => string): { label: string; variant: StatusVariant } {
  switch (status) {
    case "confirmed": return { label: t("booking.statusConfirmed"), variant: "success" };
    case "pending_approval": return { label: t("booking.statusPendingApproval"), variant: "warning" };
    case "hold": return { label: t("booking.statusHold"), variant: "secondary" };
    case "completed": return { label: t("booking.statusCompleted"), variant: "secondary" };
    case "cancelled": return { label: t("booking.statusCancelled"), variant: "destructive" };
    case "no_show": return { label: t("booking.statusNoShow"), variant: "secondary" };
    default: return { label: status || "—", variant: "secondary" };
  }
}

/** Conditional questions: visible only when answers[conditional_on] ∈ conditional_values. */
function isQuestionVisible(q: BookingQuestion, answers: Answers): boolean {
  if (!q.conditional_on) return true;
  const cur = answers[q.conditional_on];
  if (cur === undefined || cur === "" || cur === false) return false;
  if (Array.isArray(cur) && cur.length === 0) return false;
  const cv = q.conditional_values;
  if (!cv || (Array.isArray(cv) && cv.length === 0)) return true;
  const values = (Array.isArray(cv) ? cv : [cv]).map(String);
  return values.includes(String(cur));
}

function errorText(err: unknown, fallback: string): string {
  return err instanceof Error && err.message ? err.message : fallback;
}

/* ===================== hooks ===================== */

/** Public booking pages respect ?lang= overrides. */
function useLangOverride(sp: URLSearchParams) {
  const { i18n } = useTranslation();
  const lang = sp.get("lang");
  React.useEffect(() => {
    if (lang && LOCALES.some((l) => l.code === lang) && i18n.language !== lang) void i18n.changeLanguage(lang);
  }, [lang, i18n]);
}

function useBrowserTz(): string {
  return React.useMemo(() => Intl.DateTimeFormat().resolvedOptions().timeZone || "UTC", []);
}

function useBooking(bookingId: string | undefined, token: string) {
  return useQuery({
    queryKey: ["booking", bookingId, token],
    queryFn: () => get<BookingRecord>(withToken(`/bookings/${bookingId}`, token), undefined, true),
    enabled: Boolean(bookingId),
    retry: false,
  });
}

/** 14-day strip + slots grouped by local day, auto-selecting the first day that has slots. */
function useDayStrip(available: Slot[] | undefined) {
  const days = React.useMemo(() => {
    const arr: Date[] = [];
    const base = new Date();
    base.setHours(0, 0, 0, 0);
    for (let i = 0; i < 14; i++) {
      const d = new Date(base);
      d.setDate(base.getDate() + i);
      arr.push(d);
    }
    return arr;
  }, []);

  const slotsByDay = React.useMemo(() => {
    const map = new Map<string, Slot[]>();
    for (const s of available ?? []) {
      const k = dayKey(new Date(s.start));
      const arr = map.get(k);
      if (arr) arr.push(s);
      else map.set(k, [s]);
    }
    return map;
  }, [available]);

  const [dayIdx, setDayIdx] = React.useState(0);
  React.useEffect(() => {
    const current = slotsByDay.get(dayKey(days[dayIdx] ?? new Date()));
    if (current && current.length > 0) return;
    const idx = days.findIndex((d) => (slotsByDay.get(dayKey(d))?.length ?? 0) > 0);
    if (idx >= 0) setDayIdx(idx);
  }, [slotsByDay, days, dayIdx]);

  const daySlots = slotsByDay.get(dayKey(days[dayIdx] ?? new Date())) ?? [];
  return { days, slotsByDay, dayIdx, setDayIdx, daySlots };
}

/* ===================== chrome ===================== */

/** Origin of the widget host page, captured at iframe init time. widget.js
 *  appends ?origin=<merchant page origin> when creating the iframe; the
 *  referrer origin is the fallback. postMessage NEVER uses "*" — without a
 *  verified target origin we stay silent instead of leaking events. */
function widgetTargetOrigin(): string | null {
  const fromQuery = new URLSearchParams(window.location.search).get("origin");
  if (fromQuery) {
    try {
      const parsed = new URL(fromQuery);
      if (parsed.protocol === "https:" || parsed.protocol === "http:") return parsed.origin;
    } catch {
      /* malformed query value — fall through to referrer */
    }
  }
  if (document.referrer) {
    try {
      return new URL(document.referrer).origin;
    } catch {
      /* unparseable referrer */
    }
  }
  return null;
}

function postToWidgetHost(message: Record<string, unknown>): void {
  if (!window.parent || window.parent === window) return;
  const targetOrigin = widgetTargetOrigin();
  if (!targetOrigin) return;
  window.parent.postMessage(message, targetOrigin);
}

function BookingChrome({
  children, orgName, logoUrl, embed,
}: {
  children: React.ReactNode; orgName?: string | null; logoUrl?: string | null; embed?: boolean;
}) {
  const { t } = useTranslation();
  const closeWidget = () => {
    postToWidgetHost({ type: "aether:widget-close" });
  };
  return (
    <div className="flex min-h-screen flex-col bg-background">
      <header className="border-b bg-card">
        <div className="mx-auto flex h-14 w-full max-w-3xl items-center gap-2 px-4">
          <img src={logoUrl || "/favicon-256.png"} alt="" className={cn("h-7 w-7", logoUrl && "rounded-md object-cover")} />
          <span className="truncate font-semibold">{orgName || t("common.appName")}</span>
          {embed && (
            <button
              type="button"
              aria-label="close"
              onClick={closeWidget}
              className="ml-1 rounded-md p-1 text-muted-foreground hover:bg-accent hover:text-foreground"
            >
              <X className="h-4 w-4" />
            </button>
          )}
          <span className="ml-auto hidden shrink-0 text-2xs text-muted-foreground sm:block">{t("booking.poweredBy")}</span>
        </div>
      </header>
      <main className="mx-auto w-full max-w-3xl flex-1 px-4 py-6">{children}</main>
      <Toaster />
    </div>
  );
}

/* ===================== widgets ===================== */

function DayStrip({
  days, selected, onSelect, locale,
}: {
  days: Date[]; selected: number; onSelect: (i: number) => void; locale: string;
}) {
  const loc = intlLocale(locale);
  return (
    <div data-testid="day-strip" className="flex gap-1.5 overflow-x-auto pb-1">
      {days.map((d, i) => {
        const wd = new Intl.DateTimeFormat(loc, { weekday: "short" }).format(d);
        const dm = new Intl.DateTimeFormat(loc, { month: "short", day: "numeric" }).format(d);
        return (
          <button
            key={d.toISOString()}
            type="button"
            onClick={() => onSelect(i)}
            className={cn(
              "flex min-w-[4.25rem] shrink-0 flex-col items-center rounded-md border px-3 py-2 text-center transition-colors",
              i === selected ? "border-primary bg-primary/10 text-primary" : "hover:bg-accent",
            )}
          >
            <span className="text-2xs uppercase tracking-wide opacity-70">{wd}</span>
            <span className="text-sm font-semibold">{dm}</span>
          </button>
        );
      })}
    </div>
  );
}

function SlotGrid({
  slots, locale, onSelect, emptyLabel,
}: {
  slots: Slot[]; locale: string; onSelect: (s: Slot) => void; emptyLabel: string;
}) {
  const loc = intlLocale(locale);
  if (slots.length === 0) {
    return <EmptyState icon={<Clock className="h-8 w-8" />} title={emptyLabel} />;
  }
  return (
    <div className="grid grid-cols-3 gap-2 sm:grid-cols-4">
      {slots.map((s) => (
        <button
          key={s.start}
          type="button"
          onClick={() => onSelect(s)}
          className="rounded-md border px-2 py-2.5 text-sm font-medium transition-colors hover:border-primary hover:bg-primary/10"
        >
          {new Intl.DateTimeFormat(loc, { hour: "numeric", minute: "2-digit" }).format(new Date(s.start))}
        </button>
      ))}
    </div>
  );
}

function LiveBadge({ live, label }: { live: boolean; label: string }) {
  if (!live) return null;
  return (
    <span className="inline-flex items-center gap-1.5 text-2xs text-muted-foreground">
      <span className="relative flex h-2 w-2">
        <span className="absolute inline-flex h-full w-full animate-ping rounded-full bg-emerald-400 opacity-75" />
        <span className="relative inline-flex h-2 w-2 rounded-full bg-emerald-500" />
      </span>
      {label}
    </span>
  );
}

function EventTypeCard({ ev, onSelect }: { ev: EventTypePublic; onSelect: () => void }) {
  const { t } = useTranslation();
  const options = ev.duration_options ?? [];
  const dur = options.length > 0 ? Math.min(...options) : ev.duration_minutes ?? undefined;
  return (
    <button
      type="button"
      onClick={onSelect}
      className="flex w-full flex-col gap-1 rounded-lg border bg-card p-4 text-left transition-colors hover:border-primary/60 hover:shadow-sm"
    >
      <div className="flex items-center gap-2">
        <span className="h-2.5 w-2.5 shrink-0 rounded-full" style={{ backgroundColor: ev.color || "#2563eb" }} />
        <span className="font-medium">{ev.name}</span>
      </div>
      {ev.description && <p className="text-sm text-muted-foreground">{ev.description}</p>}
      <div className="mt-1 flex flex-wrap items-center gap-x-3 gap-y-1 text-2xs text-muted-foreground">
        {dur !== undefined && (
          <span className="inline-flex items-center gap-1">
            <Clock className="h-3 w-3" />
            {dur} {t("booking.unitMin")}
          </span>
        )}
        <span className="inline-flex items-center gap-1">
          {locationIcon(ev.location_type)}
          {locationLabel(ev.location_type, t)}
        </span>
      </div>
    </button>
  );
}

function DetailRow({ label, children }: { label: string; children: React.ReactNode }) {
  return (
    <div className="flex flex-col gap-0.5 border-b py-2 last:border-0 sm:flex-row sm:items-baseline sm:gap-3">
      <span className="w-28 shrink-0 text-2xs uppercase tracking-wide text-muted-foreground">{label}</span>
      <span className="min-w-0 break-words text-sm">{children}</span>
    </div>
  );
}

/* ===================== question renderer ===================== */

function QuestionField({
  q, value, onChange, error,
}: {
  q: BookingQuestion; value: AnswerValue | undefined; onChange: (v: AnswerValue) => void; error?: string;
}) {
  const { t } = useTranslation();

  if (q.type === "long_text") {
    return (
      <Field label={q.label} required={q.required} error={error} hint={q.help_text ?? undefined}>
        <Textarea value={typeof value === "string" ? value : ""} onChange={(e) => onChange(e.target.value)} />
      </Field>
    );
  }

  if (q.type === "single_select") {
    return (
      <Field label={q.label} required={q.required} error={error} hint={q.help_text ?? undefined}>
        <div className="space-y-1.5">
          {(q.options ?? []).map((opt) => (
            <label key={opt} className="flex cursor-pointer items-center gap-2 rounded-md border px-3 py-2 text-sm transition-colors hover:bg-accent/50">
              <input
                type="radio"
                name={q.id}
                className="accent-[hsl(var(--primary))]"
                checked={value === opt}
                onChange={() => onChange(opt)}
              />
              {opt}
            </label>
          ))}
        </div>
      </Field>
    );
  }

  if (q.type === "multi_select") {
    const arr = Array.isArray(value) ? value : [];
    return (
      <Field label={q.label} required={q.required} error={error} hint={q.help_text ?? undefined}>
        <div className="space-y-1.5">
          {(q.options ?? []).map((opt) => (
            <label key={opt} className="flex cursor-pointer items-center gap-2 rounded-md border px-3 py-2 text-sm transition-colors hover:bg-accent/50">
              <input
                type="checkbox"
                className="accent-[hsl(var(--primary))]"
                checked={arr.includes(opt)}
                onChange={() => onChange(arr.includes(opt) ? arr.filter((v) => v !== opt) : [...arr, opt])}
              />
              {opt}
            </label>
          ))}
        </div>
      </Field>
    );
  }

  if (q.type === "checkbox" || q.type === "consent") {
    return (
      <Field label={q.label} required={q.required} error={error} hint={q.help_text ?? undefined}>
        <label className="flex cursor-pointer items-center gap-2 text-sm">
          <Checkbox checked={value === true} onChange={(e) => onChange(e.target.checked)} />
          <span>{q.type === "consent" ? t("booking.consentCheck") : t("common.yes")}</span>
        </label>
      </Field>
    );
  }

  const inputType =
    q.type === "email" ? "email"
    : q.type === "phone" ? "tel"
    : q.type === "number" ? "number"
    : q.type === "date" ? "date"
    : "text";

  return (
    <Field label={q.label} required={q.required} error={error} hint={q.help_text ?? undefined}>
      <Input
        type={inputType}
        value={typeof value === "string" || typeof value === "number" ? String(value) : ""}
        onChange={(e) => {
          if (q.type === "number") onChange(e.target.value === "" ? "" : Number(e.target.value));
          else onChange(e.target.value);
        }}
      />
    </Field>
  );
}

/* ===================== public booking ===================== */

/* ===================== waitlist offer claim ===================== */

function WaitlistClaimCard({ entryId, start, offer, qs }: { entryId: string; start: string; offer: string | null; qs: string }) {
  const { t, i18n } = useTranslation();
  const browserTz = useBrowserTz();
  const [altchaToken, setAltchaToken] = React.useState<string | null>(null);
  const [claimed, setClaimed] = React.useState(false);

  const claim = useMutation({
    mutationFn: () =>
      post<{ booking?: { id: string }; management_token?: string }>(
        `/waitlist/${entryId}/claim`,
        { offer_token: offer ?? "", slot_start: start, altcha: altchaToken ?? undefined },
        true,
      ),
    onSuccess: () => setClaimed(true),
    onError: () => setAltchaToken(null), // single-use: a fresh solve is required on retry
  });

  if (claimed) {
    return (
      <Card className="border-emerald-500/40">
        <CardContent className="flex items-center gap-3 p-4">
          <CheckCircle2 className="h-6 w-6 text-emerald-500" />
          <div>
            <div className="font-medium">{t("booking.claimSuccess")}</div>
            <p className="text-2xs text-muted-foreground">{t("booking.claimSuccessSub")}</p>
          </div>
        </CardContent>
      </Card>
    );
  }
  if (!offer) {
    return (
      <Card className="border-destructive/40">
        <CardContent className="p-4 text-sm">
          {t("booking.claimInvalid")}
          <p className="mt-1 text-2xs text-muted-foreground">{t("booking.claimInvalidSub")}</p>
          <Button variant="outline" className="mt-2" onClick={() => { window.location.href = `/book${qs}`; }}>
            {t("booking.claimBrowse")}
          </Button>
        </CardContent>
      </Card>
    );
  }
  return (
    <Card className="border-primary/40">
      <CardHeader>
        <CardTitle>{t("booking.claimTitle")}</CardTitle>
        <CardDescription>
          {start ? t("booking.claimDesc", { when: formatDateTime(start, browserTz, i18n.language) }) : t("booking.claimDescNoSlot")}
        </CardDescription>
      </CardHeader>
      <CardContent className="space-y-3">
        <AltchaField onChange={setAltchaToken} />
        <Button loading={claim.isPending} disabled={!altchaToken} onClick={() => claim.mutate()}>
          {t("booking.claimButton")}
        </Button>
        {claim.isError && (
          <p className="text-2xs text-destructive">
            {errorText(claim.error, t("booking.claimFailed"))}
          </p>
        )}
      </CardContent>
    </Card>
  );
}

export function PublicBooking() {
  const params = useParams<{ orgSlug: string; userSlug?: string; eventSlug?: string }>();
  const orgSlug = params.orgSlug;
  const userSlug = params.userSlug;
  const eventSlug = params.eventSlug;
  const [sp] = useSearchParams();
  const { t, i18n } = useTranslation();
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const browserTz = useBrowserTz();
  useLangOverride(sp);

  const embed = sp.get("embed") === "1";
  const lang = sp.get("lang") ?? undefined;
  const qs = React.useMemo(() => {
    const p = new URLSearchParams();
    if (lang) p.set("lang", lang);
    if (embed) p.set("embed", "1");
    // Keep the widget host origin across in-iframe navigation so postMessage
    // always has an explicit targetOrigin (see widgetTargetOrigin).
    const originParam = sp.get("origin");
    if (embed && originParam) p.set("origin", originParam);
    const s = p.toString();
    return s ? `?${s}` : "";
  }, [lang, embed, sp]);

  const page = useQuery({
    queryKey: ["booking-page", orgSlug, userSlug ?? null],
    queryFn: () => get<BookingPageData>(`/public/booking-page/${orgSlug}${userSlug ? `/${userSlug}` : ""}`),
    enabled: Boolean(orgSlug),
    retry: false,
  });

  const [selected, setSelected] = React.useState<EventTypePublic | null>(null);
  const [step, setStep] = React.useState<Step>(eventSlug ? "slots" : "events");
  const [durationMinutes, setDurationMinutes] = React.useState<number | undefined>(undefined);
  const [slot, setSlot] = React.useState<Slot | null>(null);
  const [form, setForm] = React.useState({ name: "", email: "", phone: "" });
  const [altchaToken, setAltchaToken] = React.useState<string | null>(null);
  const [answers, setAnswers] = React.useState<Answers>({});
  const [errors, setErrors] = React.useState<Record<string, string>>({});
  const [wlName, setWlName] = React.useState("");
  const [wlEmail, setWlEmail] = React.useState("");
  const [wlError, setWlError] = React.useState<string | null>(null);
  const [live, setLive] = React.useState(false);

  // Auto-select the event when the route carries :eventSlug
  React.useEffect(() => {
    if (!eventSlug || !page.data || selected) return;
    const ev = (page.data.event_types ?? []).find((e) => e.slug === eventSlug || e.id === eventSlug);
    if (ev) setSelected(ev);
  }, [eventSlug, page.data, selected]);

  const slots = useQuery({
    queryKey: ["booking-slots", orgSlug ?? null, userSlug ?? null, selected?.id ?? null, durationMinutes ?? null],
    queryFn: () =>
      get<SlotsResponse>(
        "/slots",
        {
          org_slug: orgSlug,
          event_slug: selected?.slug || selected?.id,
          user_slug: userSlug,
          days: 14,
          duration_minutes: durationMinutes,
          // capture this REAL slot view (engine capture is opt-in by design,
          // so anonymous API spam cannot inflate view analytics)
          capture: 1,
        },
        true,
      ),
    enabled: Boolean(selected),
  });

  // Slots response may carry richer event details (questions, duration options…)
  const et = React.useMemo<EventTypePublic | null>(() => {
    if (!selected) return null;
    return { ...selected, ...(slots.data?.event_type ?? {}) };
  }, [selected, slots.data]);

  const durationOptions = React.useMemo(() => {
    const opts = et?.duration_options ?? [];
    return [...opts].sort((a, b) => a - b);
  }, [et]);

  const questions = et?.questions ?? [];
  const visibleQuestions = React.useMemo(
    () => questions.filter((q) => isQuestionVisible(q, answers)),
    [questions, answers],
  );

  const strip = useDayStrip(slots.data?.available);
  const rangeHasSlots = (slots.data?.available ?? []).length > 0;
  const effectiveDuration = durationMinutes ?? selected?.duration_minutes ?? et?.duration_minutes ?? 30;

  // LIVE availability updates via server-sent events.
  React.useEffect(() => {
    if (!selected || typeof window.EventSource === "undefined") return;
    const es = new EventSource(`/api/v1/sched/stream/${selected.id}`);
    es.onopen = () => setLive(true);
    es.onerror = () => setLive(false);
    const onSlotsChanged = () => {
      void queryClient.invalidateQueries({ queryKey: ["booking-slots"] });
    };
    es.addEventListener("slots-changed", onSlotsChanged);
    return () => {
      es.removeEventListener("slots-changed", onSlotsChanged);
      es.close();
      setLive(false);
    };
  }, [selected, queryClient]);

  const submittedAnswers = React.useCallback((): Record<string, unknown> => {
    const out: Record<string, unknown> = {};
    for (const q of visibleQuestions) {
      const v = answers[q.id];
      if (v === undefined || v === "") continue;
      if (Array.isArray(v) && v.length === 0) continue;
      out[q.id] = v;
    }
    return out;
  }, [visibleQuestions, answers]);

  const validateDetails = (): boolean => {
    const errs: Record<string, string> = {};
    if (!form.name.trim()) errs.name = t("booking.required");
    if (!form.email.trim()) errs.email = t("booking.required");
    else if (!EMAIL_RE.test(form.email.trim())) errs.email = t("booking.invalidEmail");
    for (const q of visibleQuestions) {
      if (!q.required) continue;
      const v = answers[q.id];
      const empty = v === undefined || v === "" || v === false || (Array.isArray(v) && v.length === 0);
      if (empty) {
        errs[q.id] = t("booking.required");
        continue;
      }
      if (q.type === "email" && typeof v === "string" && !EMAIL_RE.test(v)) errs[q.id] = t("booking.invalidEmail");
    }
    setErrors(errs);
    return Object.keys(errs).length === 0;
  };

  const backToEvents = () => {
    setSelected(null);
    setSlot(null);
    setStep("events");
    navigate(`/book/${orgSlug}${userSlug ? `/${userSlug}` : ""}${qs}`, { replace: true });
  };

  const pickEvent = (ev: EventTypePublic) => {
    setSelected(ev);
    setDurationMinutes(undefined);
    setSlot(null);
    setErrors({});
    setStep("slots");
  };

  const joinWaitlist = useMutation({
    mutationFn: () =>
      post<WaitlistRecord>("/waitlist", { event_type_id: selected?.id, attendee_name: wlName, attendee_email: wlEmail }, true),
    onSuccess: (entry) => {
      const id = entry?.id ?? entry?.entry_id;
      if (id) navigate(`/booking/waitlist/${id}${qs}`, { state: { entryId: id } });
      else toast.error(t("common.error"));
    },
    onError: (err: unknown) => toast.error(errorText(err, t("common.error"))),
  });

  const submitBooking = useMutation({
    mutationFn: async () => {
      if (!selected || !slot) throw new Error("missing selection");
      // 1) hold the slot so nobody can race us…
      const hold = await post<HoldResponse>(
        "/holds",
        { event_type_id: selected.id, start: slot.start, duration_minutes: effectiveDuration },
        true,
      );
      const holdId = hold?.id ?? hold?.hold_id;
      // …then 2) confirm the booking.
      const payload: Record<string, unknown> = {
        event_type_id: selected.id,
        start: slot.start,
        duration_minutes: effectiveDuration,
        attendee: { name: form.name, email: form.email, phone: form.phone || undefined, timezone: browserTz },
        answers: submittedAnswers(),
        idempotency_key: uuid(),
        altcha: altchaToken ?? undefined,
      };
      if (holdId) payload.hold_id = holdId;
      return post<BookingRecord & { booking?: BookingRecord; replayed?: boolean }>("/bookings", payload, true);
    },
    onSuccess: (raw) => {
      // engine returns { booking: {...}, management_token } — normalize
      const booking = (raw.booking ?? raw) as BookingRecord;
      if (embed) {
        postToWidgetHost({ type: "aether:booking-created", bookingId: booking.id });
      }
      const token = (raw as { management_token?: string }).management_token ?? (booking as { management_token?: string }).management_token ?? "";
      navigate(`/booking/${booking.id}/confirmation?t=${encodeURIComponent(token)}&name=${encodeURIComponent(form.name)}`);
    },
    onError: (err: unknown) => {
      setAltchaToken(null); // challenge is single-use — always demand a fresh solve
      if (err instanceof ApiError && (err.status === 409 || err.code === "slot_taken")) {
        toast.error(t("booking.slotTaken"));
        setStep("slots");
        void queryClient.invalidateQueries({ queryKey: ["booking-slots"] });
      } else {
        toast.error(errorText(err, t("common.error")));
      }
    },
  });

  const data = page.data;
  const formatAnswer = (v: unknown): string => {
    if (typeof v === "boolean") return v ? t("common.yes") : t("common.no");
    if (Array.isArray(v)) return v.map(String).join(", ");
    if (v === null || v === undefined) return "";
    return String(v);
  };

  /* ----- step blocks ----- */

  const headerBlock = userSlug ? (
    <div className="flex items-center gap-3">
      <Avatar name={data?.user?.name ?? ""} size={44} src={data?.user?.avatar_url ?? null} />
      <div>
        <h1 className="text-lg font-semibold">{data?.user?.name ?? ""}</h1>
        {data?.user?.title ? <p className="text-sm text-muted-foreground">{data.user.title}</p> : null}
      </div>
    </div>
  ) : (
    <h1 className="text-lg font-semibold">{data?.org?.name}</h1>
  );

  const eventListBlock = (
    <div className="space-y-4">
      {headerBlock}
      {(data?.event_types ?? []).length === 0 ? (
        <EmptyState icon={<Clock className="h-8 w-8" />} title={t("booking.eventTypesEmpty")} />
      ) : (
        <div className="grid gap-3 sm:grid-cols-2">
          {(data?.event_types ?? []).map((ev) => (
            <EventTypeCard key={ev.id} ev={ev} onSelect={() => pickEvent(ev)} />
          ))}
        </div>
      )}
    </div>
  );

  const orgBlock = (
    <div className="space-y-4">
      <h1 className="text-lg font-semibold">{data?.org?.name}</h1>
      {data?.users && data.users.length > 0 ? (
        <div className="grid gap-3 sm:grid-cols-2">
          {data.users.map((u) => (
            <Link
              key={u.slug}
              to={`/book/${orgSlug}/${u.slug}${qs}`}
              className="flex items-center gap-3 rounded-lg border bg-card p-4 transition-colors hover:border-primary/60"
            >
              <Avatar name={u.name} size={40} src={u.avatar_url ?? null} />
              <div>
                <div className="font-medium">{u.name}</div>
                {u.title ? <div className="text-sm text-muted-foreground">{u.title}</div> : null}
              </div>
            </Link>
          ))}
        </div>
      ) : (data?.event_types ?? []).length > 0 ? (
        <div className="grid gap-3 sm:grid-cols-2">
          {(data?.event_types ?? []).map((ev) => (
            <EventTypeCard key={ev.id} ev={ev} onSelect={() => pickEvent(ev)} />
          ))}
        </div>
      ) : (
        <EmptyState
          icon={<Users className="h-8 w-8" />}
          title={t("booking.pickPerson")}
          description={t("booking.pickPersonDesc")}
        />
      )}
    </div>
  );

  const slotsStep = (
    <div className="space-y-4">
      <button
        type="button"
        onClick={backToEvents}
        className="inline-flex items-center gap-1.5 text-sm text-muted-foreground transition-colors hover:text-foreground"
      >
        <ArrowLeft className="h-4 w-4" />
        {t("booking.backToEvents")}
      </button>

      {selected && (
        <div className="flex items-center gap-3">
          <span className="h-3 w-3 shrink-0 rounded-full" style={{ backgroundColor: selected.color || "#2563eb" }} />
          <div>
            <h2 className="text-lg font-semibold">{selected.name}</h2>
            <p className="flex flex-wrap items-center gap-x-3 gap-y-0.5 text-sm text-muted-foreground">
              <span className="inline-flex items-center gap-1">
                <Clock className="h-3.5 w-3.5" />
                {effectiveDuration} {t("booking.unitMin")}
              </span>
              <span className="inline-flex items-center gap-1">
                {locationIcon(selected.location_type)}
                {locationLabel(selected.location_type, t)}
              </span>
            </p>
          </div>
        </div>
      )}

      {durationOptions.length > 1 && (
        <div>
          <Label className="mb-1.5">{t("booking.duration")}</Label>
          <div className="flex flex-wrap gap-1.5">
            {durationOptions.map((d) => (
              <button
                key={d}
                type="button"
                onClick={() => setDurationMinutes(d)}
                className={cn(
                  "rounded-md border px-3 py-1.5 text-sm transition-colors",
                  durationMinutes === d ? "border-primary bg-primary/10 text-primary" : "hover:bg-accent",
                )}
              >
                {d} {t("booking.unitMin")}
              </button>
            ))}
          </div>
        </div>
      )}

      <div>
        <h3 className="mb-2 text-sm font-semibold">{t("booking.pickDate")}</h3>
        <DayStrip days={strip.days} selected={strip.dayIdx} onSelect={strip.setDayIdx} locale={i18n.language} />
      </div>

      <div>
        <div className="mb-2 flex items-center justify-between gap-3">
          <h3 className="text-sm font-semibold">{t("booking.pickTime")}</h3>
          <LiveBadge live={live} label={t("booking.liveAvailability")} />
        </div>
        {slots.isPending ? (
          <Spinner />
        ) : (
          <>
            <SlotGrid
              slots={strip.daySlots}
              locale={i18n.language}
              emptyLabel={t("booking.noSlotsDay")}
              onSelect={(s) => {
                setSlot(s);
                setErrors({});
                setStep("details");
              }}
            />
            <p className="mt-2 text-2xs text-muted-foreground">{t("booking.tzNote", { tz: browserTz })}</p>
          </>
        )}
      </div>

      {!slots.isPending && !rangeHasSlots && (
        <Card>
          <CardHeader>
            <CardTitle>{t("booking.waitlistTitle")}</CardTitle>
            <CardDescription>{t("booking.waitlistDesc")}</CardDescription>
          </CardHeader>
          <CardContent>
            <div className="flex flex-col gap-2 sm:flex-row">
              <Input
                className="sm:flex-1"
                placeholder={t("booking.nameField")}
                value={wlName}
                onChange={(e) => setWlName(e.target.value)}
              />
              <Input
                className="sm:flex-1"
                type="email"
                placeholder={t("booking.emailField")}
                value={wlEmail}
                onChange={(e) => setWlEmail(e.target.value)}
              />
              <Button
                loading={joinWaitlist.isPending}
                onClick={() => {
                  if (!wlName.trim() || !wlEmail.trim()) {
                    setWlError(t("booking.required"));
                    return;
                  }
                  setWlError(null);
                  joinWaitlist.mutate();
                }}
              >
                {t("booking.joinWaitlist")}
              </Button>
            </div>
            {wlError && <p className="mt-1.5 text-2xs text-destructive">{wlError}</p>}
          </CardContent>
        </Card>
      )}
    </div>
  );

  const detailsStep = (
    <div className="space-y-4">
      <div className="flex items-center justify-between gap-3">
        <h2 className="text-lg font-semibold">{t("booking.yourDetails")}</h2>
        {slot && <span className="text-2xs text-muted-foreground">{formatDateTime(slot.start, browserTz, i18n.language)}</span>}
      </div>
      <form
        className="space-y-3"
        onSubmit={(e) => {
          e.preventDefault();
          if (validateDetails()) setStep("confirm");
        }}
      >
        <Field label={t("booking.nameField")} required error={errors.name}>
          <Input autoComplete="name" value={form.name} onChange={(e) => setForm({ ...form, name: e.target.value })} />
        </Field>
        <Field label={t("booking.emailField")} required error={errors.email}>
          <Input type="email" autoComplete="email" value={form.email} onChange={(e) => setForm({ ...form, email: e.target.value })} />
        </Field>
        <Field label={t("booking.phoneField")} hint={t("common.optional")}>
          <Input type="tel" autoComplete="tel" value={form.phone} onChange={(e) => setForm({ ...form, phone: e.target.value })} />
        </Field>
        {visibleQuestions.map((q) => (
          <QuestionField
            key={q.id}
            q={q}
            value={answers[q.id]}
            error={errors[q.id]}
            onChange={(v) => setAnswers((prev) => ({ ...prev, [q.id]: v }))}
          />
        ))}
        <div className="flex gap-2 pt-1">
          <Button type="button" variant="outline" onClick={() => setStep("slots")}>
            {t("common.back")}
          </Button>
          <Button type="submit">{t("common.next")}</Button>
        </div>
      </form>
    </div>
  );

  const confirmStep = (
    <div className="space-y-4">
      <h2 className="text-lg font-semibold">{t("booking.review")}</h2>
      <Card>
        <CardHeader>
          <CardTitle>{selected?.name}</CardTitle>
          <CardDescription>
            {slot ? formatDateTime(slot.start, browserTz, i18n.language) : ""} · {effectiveDuration} {t("booking.unitMin")}
          </CardDescription>
        </CardHeader>
        <CardContent className="pt-0">
          <DetailRow label={t("booking.whenLabel")}>
            {slot ? formatDateTime(slot.start, browserTz, i18n.language) : ""}
          </DetailRow>
          <DetailRow label={t("booking.locationLabel")}>
            {selected?.location_value || locationLabel(selected?.location_type, t)}
          </DetailRow>
          <DetailRow label={t("booking.attendeeLabel")}>
            {`${form.name} · ${form.email}${form.phone ? ` · ${form.phone}` : ""}`}
          </DetailRow>
          {Object.entries(submittedAnswers()).map(([k, v]) => (
            <React.Fragment key={k}>
              <DetailRow label={questions.find((q) => q.id === k)?.label ?? k}>{formatAnswer(v)}</DetailRow>
            </React.Fragment>
          ))}
        </CardContent>
      </Card>
      {selected?.requires_approval && (
        <p className="rounded-md border border-amber-500/40 bg-amber-500/10 px-3 py-2 text-sm text-amber-700 dark:text-amber-400">
          {t("booking.needsApproval")}
        </p>
      )}
      <div className="flex gap-2">
        <Button variant="outline" onClick={() => setStep("details")}>
          {t("common.back")}
        </Button>
        <Button
          loading={submitBooking.isPending}
          onClick={() => {
            if (!altchaToken) {
              toast.error(t("captcha.error"));
              return;
            }
            submitBooking.mutate();
          }}
        >
          {submitBooking.isPending ? t("booking.confirming") : t("booking.confirm")}
        </Button>
      </div>
      <AltchaField onChange={setAltchaToken} />
    </div>
  );

  /* ----- render ----- */

  let body: React.ReactNode;
  if (page.isPending && !data) {
    body = <Spinner />;
  } else if (page.isError || !data) {
    body = (
      <EmptyState
        icon={<Clock className="h-8 w-8" />}
        title={t("booking.orgNotFound")}
        description={page.error instanceof Error ? page.error.message : undefined}
      />
    );
  } else if (!userSlug) {
    body = orgBlock;
  } else if (selected && step !== "events") {
    body = step === "slots" ? slotsStep : step === "details" ? detailsStep : confirmStep;
  } else {
    body = eventListBlock;
  }

  if (!orgSlug) return null;

  // waitlist offer claim: /book/...?claim=<entry>&start=<iso>&offer=<signed-token>
  const claimId = sp.get("claim");

  return (
    <BookingChrome orgName={data?.org?.name} logoUrl={data?.org?.logo_url ?? null} embed={embed}>
      {claimId && (
        <div className="mb-4">
          <WaitlistClaimCard
            entryId={claimId}
            start={sp.get("start") ?? ""}
            offer={sp.get("offer")}
            qs={qs}
          />
        </div>
      )}
      {body}
    </BookingChrome>
  );
}

/* ===================== confirmation ===================== */

export function BookingConfirmation() {
  const { bookingId } = useParams<{ bookingId: string }>();
  const [sp] = useSearchParams();
  const { t, i18n } = useTranslation();
  const token = sp.get("t") ?? "";
  useLangOverride(sp);
  const browserTz = useBrowserTz();
  const booking = useBooking(bookingId, token);

  const data = booking.data;
  const tz = data?.attendee?.timezone || browserTz;
  const eventName = data?.event_type_name ?? data?.event_type?.name ?? "";
  const st = statusInfo(data?.status, t);

  const gcalUrl = React.useMemo(() => {
    if (!data) return "#";
    const s = new Date(data.start);
    const e = data.end ? new Date(data.end) : new Date(s.getTime() + (data.duration_minutes ?? 30) * 60000);
    const p = new URLSearchParams({
      action: "TEMPLATE",
      text: eventName,
      dates: `${toGCalStamp(s)}/${toGCalStamp(e)}`,
      details: data.confirmation_message ?? "",
      location: data.location_value ?? "",
    });
    return `https://calendar.google.com/calendar/render?${p.toString()}`;
  }, [data, eventName]);

  return (
    <BookingChrome orgName={data?.org_name} logoUrl={data?.org_logo_url ?? null} embed={sp.get("embed") === "1"}>
      {booking.isPending ? (
        <Spinner />
      ) : booking.isError || !data ? (
        <EmptyState
          icon={<Clock className="h-8 w-8" />}
          title={t("booking.bookingNotFound")}
          description={booking.error instanceof Error ? booking.error.message : undefined}
        />
      ) : (
        <div className="space-y-5">
          <div className="flex flex-col items-center gap-2 py-2 text-center">
            <CheckCircle2 className={cn("h-12 w-12", data.status === "cancelled" ? "text-destructive" : "text-emerald-500")} />
            <h1 className="text-xl font-semibold">{data.status === "cancelled" ? st.label : t("booking.confirmedTitle")}</h1>
            <p className="text-sm text-muted-foreground">
              {data.attendee?.email ? t("booking.confirmedEmailSub", { email: data.attendee.email }) : t("booking.confirmedSub")}
            </p>
            {data.status && data.status !== "confirmed" && <Badge variant={st.variant}>{st.label}</Badge>}
          </div>

          {data.confirmation_message && (
            <div className="rounded-md border bg-card p-3 text-sm">
              <div className="mb-1 text-2xs font-semibold uppercase tracking-wide text-muted-foreground">
                {t("booking.confirmationMessageLabel")}
              </div>
              <p className="whitespace-pre-wrap">{data.confirmation_message}</p>
            </div>
          )}

          <Card>
            <CardContent className="p-5">
              <DetailRow label={t("booking.eventLabel")}>
                <span className="font-medium">{eventName}</span>
              </DetailRow>
              <DetailRow label={t("booking.whenLabel")}>
                {formatDateTime(data.start, tz, i18n.language)}
                <span className="ml-1 text-2xs text-muted-foreground">({tz})</span>
              </DetailRow>
              {data.host_name && <DetailRow label={t("booking.hostLabel")}>{data.host_name}</DetailRow>}
              <DetailRow label={t("booking.locationLabel")}>
                {data.location_value || locationLabel(data.location_type, t)}
              </DetailRow>
              {data.attendee?.name && (
                <DetailRow label={t("booking.attendeeLabel")}>
                  {`${data.attendee.name}${data.attendee.email ? ` · ${data.attendee.email}` : ""}`}
                </DetailRow>
              )}
              {Object.entries(data.answers ?? {}).map(([k, v]) => {
                if (v === null || v === undefined || v === "") return null;
                if (Array.isArray(v) && v.length === 0) return null;
                const shown = typeof v === "boolean" ? (v ? t("common.yes") : t("common.no")) : Array.isArray(v) ? v.map(String).join(", ") : String(v);
                return (
                  <React.Fragment key={k}>
                    <DetailRow label={k}>{shown}</DetailRow>
                  </React.Fragment>
                );
              })}
            </CardContent>
          </Card>

          <div className="flex flex-wrap gap-2">
            <a
              className={buttonVariants({ variant: "outline" })}
              href={`/api/v1/public/bookings/${bookingId}/ics?t=${encodeURIComponent(token)}`}
              download
            >
              {t("booking.downloadIcs")}
            </a>
            <a className={buttonVariants({ variant: "outline" })} href={gcalUrl} target="_blank" rel="noreferrer">
              {t("booking.addToGoogle")}
            </a>
            <Link className={buttonVariants()} to={`/booking/${bookingId}/manage?t=${encodeURIComponent(token)}`}>
              {t("booking.manage")}
            </Link>
          </div>
        </div>
      )}
    </BookingChrome>
  );
}

/* ===================== manage ===================== */

export function ManageBooking() {
  const { bookingId } = useParams<{ bookingId: string }>();
  const [sp] = useSearchParams();
  const { t, i18n } = useTranslation();
  const queryClient = useQueryClient();
  const token = sp.get("t") ?? "";
  useLangOverride(sp);
  const browserTz = useBrowserTz();
  const booking = useBooking(bookingId, token);
  const [cancelOpen, setCancelOpen] = React.useState(false);
  const [reason, setReason] = React.useState("");

  const cancelMut = useMutation({
    mutationFn: () => post(withToken(`/bookings/${bookingId}/cancel`, token), { reason: reason.trim() || undefined }, true),
    onSuccess: () => {
      setCancelOpen(false);
      toast.success(t("booking.cancelledToast"));
      void queryClient.invalidateQueries({ queryKey: ["booking", bookingId] });
    },
    onError: (err: unknown) => {
      setCancelOpen(false);
      toast.error(errorText(err, t("common.error")));
    },
  });

  const data = booking.data;
  const st = statusInfo(data?.status, t);
  const tz = data?.attendee?.timezone || browserTz;

  return (
    <BookingChrome orgName={data?.org_name} logoUrl={data?.org_logo_url ?? null} embed={sp.get("embed") === "1"}>
      {booking.isPending ? (
        <Spinner />
      ) : booking.isError || !data ? (
        <EmptyState
          icon={<Clock className="h-8 w-8" />}
          title={t("booking.bookingNotFound")}
          description={booking.error instanceof Error ? booking.error.message : undefined}
        />
      ) : (
        <div className="space-y-5">
          <div className="flex items-center justify-between gap-3">
            <h1 className="text-lg font-semibold">
              {data.event_type_name ?? data.event_type?.name ?? t("booking.eventLabel")}
            </h1>
            <Badge variant={st.variant}>{st.label}</Badge>
          </div>

          <Card>
            <CardContent className="p-5">
              <DetailRow label={t("booking.whenLabel")}>
                {formatDateTime(data.start, tz, i18n.language)}
                <span className="ml-1 text-2xs text-muted-foreground">({tz})</span>
              </DetailRow>
              {data.host_name && <DetailRow label={t("booking.hostLabel")}>{data.host_name}</DetailRow>}
              <DetailRow label={t("booking.locationLabel")}>
                {data.location_value || locationLabel(data.location_type, t)}
              </DetailRow>
              {data.attendee?.name && (
                <DetailRow label={t("booking.attendeeLabel")}>
                  {`${data.attendee.name}${data.attendee.email ? ` · ${data.attendee.email}` : ""}`}
                </DetailRow>
              )}
            </CardContent>
          </Card>

          <div className="flex flex-wrap gap-2">
            {data.status !== "cancelled" && data.status !== "completed" && (
              <Button variant="destructive" onClick={() => setCancelOpen(true)}>
                {t("booking.cancelBooking")}
              </Button>
            )}
            {data.status !== "cancelled" && (
              <Link
                className={buttonVariants({ variant: "outline" })}
                to={`/booking/${bookingId}/reschedule?t=${encodeURIComponent(token)}`}
              >
                {t("booking.reschedule")}
              </Link>
            )}
            <a
              className={buttonVariants({ variant: "outline" })}
              href={`/api/v1/public/bookings/${bookingId}/ics?t=${encodeURIComponent(token)}`}
              download
            >
              {t("booking.downloadIcs")}
            </a>
          </div>

          <Dialog open={cancelOpen} onClose={() => setCancelOpen(false)} className="max-w-sm">
            <DialogHeader>
              <DialogTitle>{t("booking.cancelTitle")}</DialogTitle>
              <DialogDescription>{t("booking.cancelDesc")}</DialogDescription>
            </DialogHeader>
            <Textarea
              value={reason}
              onChange={(e) => setReason(e.target.value)}
              placeholder={t("booking.reasonLabel")}
            />
            <DialogFooter>
              <Button variant="outline" onClick={() => setCancelOpen(false)}>
                {t("common.cancel")}
              </Button>
              <Button variant="destructive" loading={cancelMut.isPending} onClick={() => cancelMut.mutate()}>
                {t("booking.cancelBooking")}
              </Button>
            </DialogFooter>
          </Dialog>
        </div>
      )}
    </BookingChrome>
  );
}

/* ===================== reschedule ===================== */

export function RescheduleBooking() {
  const { bookingId } = useParams<{ bookingId: string }>();
  const [sp] = useSearchParams();
  const { t, i18n } = useTranslation();
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const token = sp.get("t") ?? "";
  useLangOverride(sp);
  const browserTz = useBrowserTz();
  const booking = useBooking(bookingId, token);

  const data = booking.data;
  const etId = data?.event_type_id ?? data?.event_type?.id ?? null;
  const duration = data?.duration_minutes ?? undefined;

  const slots = useQuery({
    queryKey: ["booking-slots", "reschedule", etId, duration ?? null],
    queryFn: () => get<SlotsResponse>("/slots", { event_type_id: etId, days: 14, duration_minutes: duration }, true),
    enabled: Boolean(etId),
  });

  const strip = useDayStrip(slots.data?.available);
  const tz = data?.attendee?.timezone || browserTz;

  const reschedule = useMutation({
    mutationFn: (slotStart: string) =>
      post<BookingRecord>(withToken(`/bookings/${bookingId}/reschedule`, token), { new_start: slotStart }, true),
    onSuccess: () => {
      toast.success(t("booking.rescheduleSuccess"));
      navigate(`/booking/${bookingId}/manage?t=${encodeURIComponent(token)}`, { replace: true });
    },
    onError: (err: unknown) => {
      if (err instanceof ApiError && (err.status === 409 || err.code === "slot_taken")) {
        toast.error(t("booking.slotTaken"));
        void queryClient.invalidateQueries({ queryKey: ["booking-slots", "reschedule"] });
      } else {
        toast.error(errorText(err, t("common.error")));
      }
    },
  });

  return (
    <BookingChrome orgName={data?.org_name} logoUrl={data?.org_logo_url ?? null} embed={sp.get("embed") === "1"}>
      {booking.isPending ? (
        <Spinner />
      ) : booking.isError || !data ? (
        <EmptyState
          icon={<Clock className="h-8 w-8" />}
          title={t("booking.bookingNotFound")}
          description={booking.error instanceof Error ? booking.error.message : undefined}
        />
      ) : (
        <div className="space-y-4">
          <h1 className="text-lg font-semibold">{t("booking.rescheduleTitle")}</h1>
          <p className="text-sm text-muted-foreground">
            {t("booking.whenLabel")}: {formatDateTime(data.start, tz, i18n.language)}
          </p>

          <div>
            <h3 className="mb-2 text-sm font-semibold">{t("booking.pickDate")}</h3>
            <DayStrip days={strip.days} selected={strip.dayIdx} onSelect={strip.setDayIdx} locale={i18n.language} />
          </div>

          <div>
            <div className="mb-2 flex items-center justify-between gap-3">
              <h3 className="text-sm font-semibold">{t("booking.pickTime")}</h3>
            </div>
            {slots.isPending ? (
              <Spinner />
            ) : (
              <SlotGrid
                slots={strip.daySlots}
                locale={i18n.language}
                emptyLabel={t("booking.noSlotsDay")}
                onSelect={(s) => reschedule.mutate(s.start)}
              />
            )}
            <p className="mt-2 text-2xs text-muted-foreground">{t("booking.tzNote", { tz: browserTz })}</p>
          </div>

          <Link className={buttonVariants({ variant: "outline" })} to={`/booking/${bookingId}/manage?t=${encodeURIComponent(token)}`}>
            {t("common.back")}
          </Link>
        </div>
      )}
    </BookingChrome>
  );
}

/* ===================== waitlist ===================== */

export function WaitlistJoin() {
  const { bookingId } = useParams<{ bookingId: string }>();
  const [sp] = useSearchParams();
  const location = useLocation();
  const { t } = useTranslation();
  useLangOverride(sp);

  const stateEntry = (location.state as { entryId?: string } | null)?.entryId;
  const entryId = stateEntry ?? sp.get("entry") ?? bookingId ?? null;

  const entry = useQuery({
    queryKey: ["waitlist", entryId],
    queryFn: () => get<WaitlistRecord>(`/waitlist/${entryId}`, undefined, true),
    enabled: Boolean(entryId),
    refetchInterval: 15000,
    retry: false,
  });

  const [left, setLeft] = React.useState(false);
  const leave = useMutation({
    mutationFn: () => api("DELETE", `/waitlist/${entryId}`, undefined, { engine: true }),
    onSuccess: () => setLeft(true),
    onError: (err: unknown) => toast.error(errorText(err, t("common.error"))),
  });

  const data = entry.data;

  return (
    <BookingChrome embed={sp.get("embed") === "1"}>
      <div className="mx-auto max-w-md space-y-4 py-6 text-center">
        {!entryId ? (
          <EmptyState icon={<Clock className="h-8 w-8" />} title={t("booking.waitlistNotFound")} />
        ) : left ? (
          <>
            <CheckCircle2 className="mx-auto h-12 w-12 text-muted-foreground" />
            <h1 className="text-xl font-semibold">{t("booking.waitlistLeft")}</h1>
            <div>
              <Link className={buttonVariants({ variant: "outline" })} to="/book">
                {t("booking.bookAnother")}
              </Link>
            </div>
          </>
        ) : entry.isPending ? (
          <Spinner />
        ) : entry.isError || !data ? (
          <EmptyState
            icon={<Clock className="h-8 w-8" />}
            title={t("booking.waitlistNotFound")}
            description={entry.error instanceof Error ? entry.error.message : undefined}
          />
        ) : (
          <>
            <Clock className="mx-auto h-12 w-12 text-primary" />
            <h1 className="text-xl font-semibold">
              {typeof data.position === "number"
                ? t("booking.waitlistPosition", { position: data.position })
                : t("booking.waitlistPositionUnknown")}
            </h1>
            <p className="text-sm text-muted-foreground">
              {t("booking.waitlistJoined")} {t("booking.waitlistAutoRefresh")}
            </p>
            <div>
              <Button variant="outline" loading={leave.isPending} onClick={() => leave.mutate()}>
                {t("booking.leaveWaitlist")}
              </Button>
            </div>
          </>
        )}
      </div>
    </BookingChrome>
  );
}
