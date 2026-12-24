/**
 * AetherSchedule Developer API — official TypeScript SDK.
 *
 * Zero runtime dependencies (uses the global fetch available in Node >= 18).
 *
 * ```ts
 * import { Aether } from "@aetherschedule/sdk";
 *
 * const aether = new Aether({ secretKey: "sk_test_ab12cd34.deadbeef", baseUrl: "http://localhost:8000" });
 * const me = await aether.me();
 * const { items: types } = await aether.listEventTypes();
 * const booking = await aether.createBooking(typeId, slotStart, { email: "ada@example.com", name: "Ada" });
 * ```
 *
 * Covers: event types, availability + slots, natural-language slot search,
 * bookings lifecycle (create / reschedule / cancel / approve / no-show / seats),
 * holds, scheduling links, waitlist, coupons + payments, usage + billing,
 * batch, and the MCP JSON-RPC endpoint for AI agents.
 */

export const API_VERSION = "2026-12-01";

/** SDK release version (mirrors package.json). */
export const VERSION = "4.0.0";

export interface AetherOptions {
  secretKey: string;
  baseUrl?: string;
  timeoutMs?: number;
  maxRetries?: number;
  apiVersion?: string;
  fetchImpl?: typeof fetch;
}

export interface CursorPage<T> {
  items: T[];
  next_cursor: string | null;
  has_more: boolean;
}

export interface AetherApiError extends Error {
  status: number;
  code: string;
  details?: unknown;
}

function toApiError(status: number, payload: any): AetherApiError {
  const err = payload?.error ?? {};
  const e = new Error(`[${status}] ${err.code ?? "internal_error"}: ${err.message ?? "Request failed"}`) as AetherApiError;
  e.status = status;
  e.code = err.code ?? "internal_error";
  e.details = err.details;
  return e;
}

const sleep = (ms: number) => new Promise((r) => setTimeout(r, ms));

export class Aether {
  readonly testMode: boolean;
  private secretKey: string;
  private baseUrl: string;
  private timeoutMs: number;
  private maxRetries: number;
  private apiVersion: string;
  private fetchImpl: typeof fetch;

  constructor(opts: AetherOptions) {
    if (!opts.secretKey) throw new Error("secretKey required (sk_live_/sk_test_/amcp_/aoat_)");
    this.secretKey = opts.secretKey;
    this.baseUrl = (opts.baseUrl ?? "http://localhost:8000").replace(/\/+$/, "");
    this.timeoutMs = opts.timeoutMs ?? 20_000;
    this.maxRetries = opts.maxRetries ?? 2;
    this.apiVersion = opts.apiVersion ?? API_VERSION;
    this.fetchImpl = opts.fetchImpl ?? fetch.bind(globalThis);
    this.testMode = opts.secretKey.startsWith("sk_test_");
  }

  private headers(extra: Record<string, string> = {}): Record<string, string> {
    return {
      Authorization: `Bearer ${this.secretKey}`,
      "Aether-Version": this.apiVersion,
      "User-Agent": "@aetherschedule/sdk",
      ...extra,
    };
  }

  private async request<T>(method: string, path: string, opts: { params?: Record<string, any>; body?: any; idempotencyKey?: string } = {}): Promise<T> {
    const url = new URL(`${this.baseUrl}/api/v1/dev${path}`);
    for (const [k, v] of Object.entries(opts.params ?? {})) {
      if (v !== undefined && v !== null) url.searchParams.set(k, String(v));
    }
    const headers = this.headers();
    if (opts.idempotencyKey) headers["Idempotency-Key"] = opts.idempotencyKey;
    let attempt = 0;
    for (;;) {
      const controller = new AbortController();
      const timer = setTimeout(() => controller.abort(), this.timeoutMs);
      let resp: Response;
      try {
        resp = await this.fetchImpl(url.toString(), {
          method,
          headers,
          body: method === "GET" ? undefined : JSON.stringify(opts.body ?? {}),
          signal: controller.signal,
        });
      } finally {
        clearTimeout(timer);
      }
      if ((resp.status === 429 || resp.status >= 500) && attempt < this.maxRetries) {
        const retryAfter = Number(resp.headers.get("Retry-After") ?? "1");
        await sleep(Math.min(5000, Math.max(500, retryAfter * 1000)));
        attempt += 1;
        continue;
      }
      if (resp.status >= 400) {
        let payload: any = {};
        try {
          payload = await resp.json();
        } catch {
          /* empty body */
        }
        throw toApiError(resp.status, payload);
      }
      if (resp.status === 204) return undefined as T;
      const text = await resp.text();
      return (text ? JSON.parse(text) : undefined) as T;
    }
  }

  // ------------------------------------------------------------------ meta

  me(): Promise<any> {
    return this.request("GET", "/me");
  }
  meta(): Promise<any> {
    return this.request("GET", "/meta");
  }
  openapi(): Promise<any> {
    return this.request("GET", "/openapi.json");
  }
  errorCodes(): Promise<any> {
    return this.request("GET", "/error-codes");
  }
  eventSchemas(): Promise<any> {
    return this.request("GET", "/event-schemas");
  }
  status(): Promise<any> {
    return this.request("GET", "/status");
  }
  timezones(): Promise<any> {
    return this.request("GET", "/timezones");
  }

  // ---------------------------------------------------------- event types

  listEventTypes(opts: { cursor?: string; pageSize?: number; expand?: string; fields?: string } = {}): Promise<CursorPage<any>> {
    return this.request("GET", "/event-types", {
      params: { cursor: opts.cursor, page_size: opts.pageSize ?? 50, expand: opts.expand, fields: opts.fields },
    });
  }
  async *iterateEventTypes(opts: { pageSize?: number } = {}): AsyncGenerator<any> {
    let cursor: string | undefined;
    do {
      const page = await this.listEventTypes({ ...opts, cursor });
      for (const item of page.items) yield item;
      cursor = page.next_cursor ?? undefined;
    } while (cursor);
  }
  getEventType(id: string): Promise<any> {
    return this.request("GET", `/event-types/${id}`);
  }
  createEventType(name: string, fields: Record<string, any> = {}): Promise<any> {
    return this.request("POST", "/event-types", { body: { name, ...fields }, idempotencyKey: `sdk-${Aether.uuid()}` });
  }
  updateEventType(id: string, fields: Record<string, any>): Promise<any> {
    return this.request("POST", `/event-types/${id}/update`, { body: fields });
  }
  deleteEventType(id: string): Promise<any> {
    return this.request("POST", `/event-types/${id}/delete`, { body: {} });
  }
  addQuestion(eventTypeId: string, label: string, opts: { type?: string; required?: boolean; options?: string[] } = {}): Promise<any> {
    return this.request("POST", `/event-types/${eventTypeId}/questions`, {
      body: { label, type: opts.type ?? "text", required: opts.required ?? false, options: opts.options ?? [] },
    });
  }

  // ---------------------------------------------------------- availability

  availability(userId?: string): Promise<any> {
    return this.request("GET", "/availability", { params: userId ? { user_id: userId } : undefined });
  }
  updateAvailability(scheduleId: string, fields: { timezone?: string; rules?: any[]; overrides?: any[] }): Promise<any> {
    return this.request("POST", `/availability/${scheduleId}/update`, { body: fields });
  }
  slots(eventTypeId: string, opts: { from?: string; to?: string; days?: number; durationMinutes?: number } = {}): Promise<any> {
    return this.request("GET", "/slots", {
      params: { event_type_id: eventTypeId, from: opts.from, to: opts.to, days: opts.days, duration_minutes: opts.durationMinutes },
    });
  }
  nlSlots(eventTypeId: string, query: string, timezone?: string): Promise<any> {
    return this.request("POST", "/nl-slots", { body: { query, event_type_id: eventTypeId, timezone } });
  }

  // ------------------------------------------------------------- bookings

  listBookings(opts: { status?: string; eventTypeId?: string; attendeeEmail?: string; cursor?: string; pageSize?: number; fields?: string } = {}): Promise<CursorPage<any>> {
    return this.request("GET", "/bookings", {
      params: {
        status: opts.status,
        event_type_id: opts.eventTypeId,
        attendee_email: opts.attendeeEmail,
        cursor: opts.cursor,
        page_size: opts.pageSize ?? 50,
        fields: opts.fields,
      },
    });
  }
  getBooking(id: string): Promise<any> {
    return this.request("GET", `/bookings/${id}`);
  }
  createBooking(eventTypeId: string, start: string, attendee: { email: string; name?: string; timezone?: string }, opts: { durationMinutes?: number; answers?: Record<string, any>; idempotencyKey?: string } = {}): Promise<any> {
    return this.request("POST", "/bookings/create", {
      body: { event_type_id: eventTypeId, start, attendee, duration_minutes: opts.durationMinutes, answers: opts.answers },
      idempotencyKey: opts.idempotencyKey ?? `sdk-${Aether.uuid()}`,
    });
  }
  rescheduleBooking(id: string, newStart: string): Promise<any> {
    return this.request("POST", `/bookings/${id}/reschedule`, { body: { start: newStart }, idempotencyKey: `sdk-${Aether.uuid()}` });
  }
  cancelBooking(id: string, reason?: string): Promise<any> {
    return this.request("POST", `/bookings/${id}/cancel`, { body: { reason }, idempotencyKey: `sdk-${Aether.uuid()}` });
  }
  bookingAction(id: string, action: "approve" | "complete" | "no-show"): Promise<any> {
    return this.request("POST", `/bookings/${id}/action/${action}`, { body: {} });
  }
  bookingSeats(id: string): Promise<any> {
    return this.request("GET", `/bookings/${id}/seats`);
  }
  roundRobinPreview(eventTypeId: string): Promise<any> {
    return this.request("GET", "/round-robin", { params: { event_type_id: eventTypeId } });
  }

  // ---------------------------------------------------------- holds/links

  createHold(eventTypeId: string, start: string, opts: { ttlSeconds?: number; durationMinutes?: number } = {}): Promise<any> {
    return this.request("POST", "/holds", {
      body: { event_type_id: eventTypeId, start, ttl_seconds: opts.ttlSeconds ?? 300, duration_minutes: opts.durationMinutes },
      idempotencyKey: `sdk-${Aether.uuid()}`,
    });
  }
  releaseHold(holdId: string): Promise<any> {
    return this.request("POST", `/holds/${holdId}/release`, { body: {} });
  }
  listHolds(cursor?: string): Promise<any> {
    return this.request("GET", "/holds", { params: cursor ? { cursor } : undefined });
  }
  createSchedulingLink(eventTypeId: string, opts: { maxUses?: number; expiresAt?: string; prefill?: Record<string, any> } = {}): Promise<any> {
    return this.request("POST", "/scheduling-links", {
      body: { event_type_id: eventTypeId, max_uses: opts.maxUses ?? 1, expires_at: opts.expiresAt, prefill: opts.prefill },
      idempotencyKey: `sdk-${Aether.uuid()}`,
    });
  }
  deleteSchedulingLink(id: string): Promise<any> {
    return this.request("POST", `/scheduling-links/${id}/delete`, { body: {} });
  }

  // -------------------------------------------------------------- waitlist

  listWaitlist(opts: { eventTypeId?: string; status?: string } = {}): Promise<any> {
    return this.request("GET", "/waitlist", { params: { event_type_id: opts.eventTypeId, status: opts.status } });
  }
  joinWaitlist(eventTypeId: string, email: string, opts: { name?: string; from?: string; to?: string } = {}): Promise<any> {
    return this.request("POST", "/waitlist/join", {
      body: { event_type_id: eventTypeId, email, name: opts.name, from: opts.from, to: opts.to },
      idempotencyKey: `sdk-${Aether.uuid()}`,
    });
  }
  promoteWaitlist(entryId: string, slotStart?: string): Promise<any> {
    return this.request("POST", `/waitlist/${entryId}/promote`, { body: { slot_start: slotStart } });
  }

  // ------------------------------------------------------- billing + usage

  usage(): Promise<any> {
    return this.request("GET", "/usage");
  }
  billing(): Promise<any> {
    return this.request("GET", "/billing");
  }
  billingPreview(targetPlan: string): Promise<any> {
    return this.request("POST", "/billing/preview", { body: { target_plan: targetPlan } });
  }
  invoices(): Promise<any> {
    return this.request("GET", "/billing/invoices");
  }

  // ------------------------------------------------------------- payments

  listPayments(status?: string): Promise<any> {
    return this.request("GET", "/payments", { params: status ? { status } : undefined });
  }
  createCoupon(code: string, kind: "percent" | "fixed", value: number, opts: { currency?: string; maxRedemptions?: number; expiresAt?: string } = {}): Promise<any> {
    return this.request("POST", "/coupons", {
      body: { code, kind, value, currency: opts.currency, max_redemptions: opts.maxRedemptions ?? 0, expires_at: opts.expiresAt },
      idempotencyKey: `sdk-${Aether.uuid()}`,
    });
  }
  validateCoupon(code: string, amountCents: number): Promise<any> {
    return this.request("POST", "/coupons/validate", { body: { code, amount_cents: amountCents } });
  }

  // ---------------------------------------------------------------- batch

  batch(operations: Array<{ method: string; path: string; body?: any }>): Promise<any> {
    return this.request("POST", "/batch", { body: { operations } });
  }

  // ------------------------------------------------------------------ mcp

  async mcpCall(method: string, params: Record<string, any> = {}): Promise<any> {
    return this.request("POST", "/mcp", { body: { jsonrpc: "2.0", id: 1, method, params } });
  }
  async mcpListTools(): Promise<any[]> {
    const res = await this.mcpCall("tools/list");
    return res?.result?.tools ?? [];
  }
  async mcpTool(tool: string, args: Record<string, any>): Promise<any> {
    const res = await this.mcpCall("tools/call", { name: tool, arguments: args });
    const payload = res?.result ?? res;
    try {
      return JSON.parse(payload.content[0].text);
    } catch {
      return payload;
    }
  }

  static uuid(): string {
    return typeof crypto !== "undefined" && "randomUUID" in crypto
      ? crypto.randomUUID().replace(/-/g, "").slice(0, 24)
      : Math.random().toString(36).slice(2) + Date.now().toString(36);
  }
}

// ---------------------------------------------------------------------------
// Webhook signature verification (Stripe-style t=...,v1=... envelopes)
// ---------------------------------------------------------------------------

function timingSafeEqual(a: string, b: string): boolean {
  if (a.length !== b.length) return false;
  let diff = 0;
  for (let i = 0; i < a.length; i++) diff |= a.charCodeAt(i) ^ b.charCodeAt(i);
  return diff === 0;
}

export async function verifyWebhook(
  rawBody: string | Uint8Array,
  signatureHeader: string,
  secret: string,
  opts: { toleranceSeconds?: number } = {},
): Promise<boolean> {
  const tolerance = opts.toleranceSeconds ?? 300;
  const parts: Record<string, string> = {};
  for (const piece of signatureHeader.split(",")) {
    const [k, v] = piece.split("=", 2);
    if (k && v) parts[k] = v;
  }
  const ts = Number(parts.t);
  const v1 = parts.v1;
  if (!ts || !v1) return false;
  if (Math.abs(Math.floor(Date.now() / 1000) - ts) > tolerance) return false;
  const body = typeof rawBody === "string" ? Buffer.from(rawBody, "utf8") : Buffer.from(rawBody);
  const data = Buffer.concat([Buffer.from(`${ts}.`, "utf8"), body]);
  const key = Buffer.from(secret, "utf8");
  const expected = await crypto.subtle.importKey("raw", key, { name: "HMAC", hash: "SHA-256" }, false, ["sign"])
    .then((k) => crypto.subtle.sign("HMAC", k, data))
    .then((sig) => Buffer.from(new Uint8Array(sig)).toString("hex"));
  return timingSafeEqual(expected, v1);
}

export default Aether;
