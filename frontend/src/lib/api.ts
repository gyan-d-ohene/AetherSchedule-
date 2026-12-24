import { useAuthStore } from "@/lib/auth";
import { saveUiSnapshot } from "@/lib/configStatus";

export class ApiError extends Error {
  status: number;
  code: string;
  details?: unknown;
  constructor(status: number, code: string, message: string, details?: unknown) {
    super(message);
    this.status = status;
    this.code = code;
    this.details = details;
  }
}

const DJANGO_BASE = "/api/v1";
const ENGINE_BASE = "/api/v1/sched";

function headers(json = true): Record<string, string> {
  const h: Record<string, string> = {};
  if (json) h["Content-Type"] = "application/json";
  const token = useAuthStore.getState().accessToken;
  if (token) h["Authorization"] = `Bearer ${token}`;
  const apiKey = localStorage.getItem("aether.api_key");
  if (apiKey) h["X-API-Key"] = apiKey;
  return h;
}

async function parse<T>(resp: Response): Promise<T> {
  if (resp.status === 204 || resp.headers.get("content-length") === "0") return undefined as T;
  const data = await resp.json().catch(() => undefined);
  if (!resp.ok) {
    const err = (data && (data.error || data.detail)) || {};
    const code = typeof err === "object" ? err.code || "error" : "error";
    const message = typeof err === "object" ? err.message || resp.statusText : String(err);
    throw new ApiError(resp.status, code, message, typeof err === "object" ? err.details : undefined);
  }
  return data as T;
}

/* ---------------- single-flight session refresh ----------------
 *
 * The refresh token lives only in the httpOnly `aether_rt` cookie, so the
 * refresh call must go out with credentials. Concurrent 401s share ONE
 * in-flight refresh (single-flight) and every loser retries its original
 * request exactly once with the fresh access token. If the refresh fails,
 * state is cleared and the tab hard-navigates to /login. */

const AUTH_PATH_RE = /^\/auth\//; // login/2fa/refresh/logout — never retry-wrapped

function hardLogout(): void {
  useAuthStore.getState().logout();
  if (!window.location.pathname.startsWith("/login")) {
    window.location.assign("/login?expired=1");
  }
}

function refreshAccessToken(): Promise<string | null> {
  return fetch("/api/v1/auth/token/refresh", { method: "POST", credentials: "include" })
    .then(async (resp) => {
      if (!resp.ok) return null;
      const data = (await resp.json().catch(() => undefined)) as { access?: string } | undefined;
      if (!data?.access) return null;
      useAuthStore.getState().setAccessToken(data.access);
      return data.access;
    })
    .catch(() => null);
}

let refreshInFlight: Promise<string | null> | null = null;

function refreshOnce(): Promise<string | null> {
  if (!refreshInFlight) {
    refreshInFlight = refreshAccessToken().finally(() => {
      refreshInFlight = null;
    });
  }
  return refreshInFlight;
}

export async function api<T = unknown>(
  method: string,
  path: string,
  body?: unknown,
  opts: { engine?: boolean; params?: Record<string, string | number | undefined | null> } = {},
): Promise<T> {
  const base = opts.engine ? ENGINE_BASE : DJANGO_BASE;
  let url = `${base}${path}`;
  if (opts.params) {
    const qs = new URLSearchParams();
    for (const [k, v] of Object.entries(opts.params)) {
      if (v !== undefined && v !== null && v !== "") qs.set(k, String(v));
    }
    const q = qs.toString();
    if (q) url += `?${q}`;
  }
  const init = (): RequestInit => ({
    method,
    headers: headers(body !== undefined),
    body: body !== undefined ? JSON.stringify(body) : undefined,
  });
  let resp = await fetch(url, init());
  if (resp.status === 401 && !AUTH_PATH_RE.test(path) && useAuthStore.getState().accessToken) {
    // Snapshot route+scroll BEFORE touching the session: if the rotation
    // fails and we hard-logout, login restores exactly where the user was.
    saveUiSnapshot({ path: `${window.location.pathname}${window.location.search}`, scroll: window.scrollY });
    const fresh = await refreshOnce();
    if (fresh) {
      resp = await fetch(url, init());
    } else {
      hardLogout();
      return parse<T>(resp); // surface the original 401 to the caller
    }
  }
  return parse<T>(resp);
}

export const get = <T = unknown>(path: string, params?: Record<string, string | number | undefined | null>, engine = false) =>
  api<T>("GET", path, undefined, { params, engine });
export const post = <T = unknown>(path: string, body?: unknown, engine = false) =>
  api<T>("POST", path, body, { engine });
export const patch = <T = unknown>(path: string, body?: unknown) => api<T>("PATCH", path, body);
export const del = <T = unknown>(path: string, body?: unknown) => api<T>("DELETE", path, body);

/** Paginated list envelope used by the backend. */
export interface Page<T> {
  items: T[];
  total: number;
  page: number;
  page_size: number;
  pages: number;
}
