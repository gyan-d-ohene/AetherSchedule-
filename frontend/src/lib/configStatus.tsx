/**
 * Live runtime-config client for the SPA.
 *
 * Subscribes to the PUBLIC server-sent `GET /api/v1/config/stream` (no auth
 * header possible/needed — the payload is strictly non-sensitive surface
 * state) and exposes the current surface state. When a surface closes (or
 * the master kill fires), the app renders the MaintenanceOverlay instead of
 * a dead shell — no restart, no broken buttons.
 *
 * Also owns the route+scroll UI snapshot used around silent re-auth: the
 * single-flight 401 handler in lib/api.ts saves it to sessionStorage before
 * rotating the refresh token, and login restores it afterwards.
 */
import * as React from "react";

export interface AetherConfigStatus {
  config_version: number;
  master_kill: boolean;
  kill_all: boolean;
  maintenance_message: string;
  surfaces: Record<string, boolean>;
}

let current: AetherConfigStatus | null = null;
const listeners = new Set<(s: AetherConfigStatus) => void>();
let stream: EventSource | null = null;
let reconnectTimer: number | null = null;

function apply(s: AetherConfigStatus): void {
  current = s;
  listeners.forEach((fn) => fn(s));
}

function connectConfigStream(): void {
  if (stream || typeof window.EventSource === "undefined") return; // open exactly once
  const open = () => {
    if (stream) return;
    stream = new EventSource("/api/v1/config/stream");
    // The backend emits named `config` frames carrying the full state.
    stream.addEventListener("config", (ev) => {
      try {
        apply(JSON.parse((ev as MessageEvent).data) as AetherConfigStatus);
      } catch {
        /* ignore malformed frame */
      }
    });
    // The server ends each connection after ~30 min with a `bye` frame —
    // EventSource reconnects on its own, but a fatal error (network drop)
    // needs an explicit retry loop with backoff.
    stream.onerror = () => {
      stream?.close();
      stream = null;
      if (reconnectTimer === null) {
        reconnectTimer = window.setTimeout(() => {
          reconnectTimer = null;
          open();
        }, 5000);
      }
    };
  };
  open();
}

export function getConfigStatus(): AetherConfigStatus | null {
  return current;
}

export function onConfigChange(fn: (s: AetherConfigStatus) => void): () => void {
  listeners.add(fn);
  return () => {
    listeners.delete(fn);
  };
}

export function isSurfaceOpen(surface: string): boolean {
  return !!current?.surfaces?.[surface];
}

/** True once a config frame has arrived and the area must be blocked:
 *  master kill / kill-all, or the surface serving this route is closed. */
export function isAreaDown(pathname: string): boolean {
  if (!current) return false; // no data yet — never block on a guess
  if (current.master_kill || current.kill_all) return true;
  return !isSurfaceOpen(surfaceForPath(pathname));
}

/** Route → surface mapping (must mirror the operator's surface list). */
export function surfaceForPath(pathname: string): string {
  if (pathname === "/" || pathname.startsWith("/book") || pathname.startsWith("/booking") ||
      pathname.startsWith("/pricing") || pathname.startsWith("/features") || pathname.startsWith("/legal") ||
      pathname.startsWith("/poll/") || pathname.startsWith("/invite/")) {
    return "public_site";
  }
  if (pathname.startsWith("/dashboard/developers") || pathname.startsWith("/developers")) return "api";
  if (pathname.startsWith("/dashboard") || pathname.startsWith("/org")) return "host_app";
  if (pathname.startsWith("/register")) return "registration";
  // auth routes (login/2fa/forgot/reset/verify/social) belong to the host app
  return "host_app";
}

/** Mount once at the app root. The connection is a module singleton, so the
 *  React StrictMode double-mount in dev cannot open a second stream. */
export function useConfigPropagation(): void {
  React.useEffect(() => {
    connectConfigStream();
  }, []);
}

/* ---------------- maintenance overlay ---------------- */

/** Full-screen honest maintenance card. Rendered by App.tsx while the
 *  current area is down (see isAreaDown); uses the operator's
 *  maintenance_message from the stream verbatim. */
export function MaintenanceOverlay({ pathname }: { pathname: string }) {
  const [status, setStatus] = React.useState<AetherConfigStatus | null>(current);
  React.useEffect(() => onConfigChange(setStatus), []);
  if (!status || !isAreaDown(pathname)) return null;
  const message = status.maintenance_message.trim();
  return (
    <div className="fixed inset-0 z-[2147483000] flex items-center justify-center bg-background/95 px-4 backdrop-blur-sm">
      <div className="w-full max-w-md space-y-4 rounded-xl border bg-card p-8 text-center shadow-lg">
        <div className="mx-auto flex h-12 w-12 items-center justify-center rounded-full bg-amber-100 text-amber-600 dark:bg-amber-950 dark:text-amber-400">
          <svg viewBox="0 0 24 24" width="24" height="24" fill="none" stroke="currentColor" strokeWidth="2"
            strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
            <path d="M14.7 6.3a4 4 0 0 0-5.4 5.4L3 18v3h3l6.3-6.3a4 4 0 0 0 5.4-5.4l-2.4 2.4-2.4-2.4 2.4-2.4z" />
          </svg>
        </div>
        <h1 className="text-lg font-semibold">Scheduled maintenance</h1>
        <p className="text-sm text-muted-foreground">
          {message || "This area is temporarily unavailable while we run scheduled maintenance. Please try again shortly."}
        </p>
        <p className="text-2xs text-muted-foreground/70">config v{status.config_version}</p>
      </div>
    </div>
  );
}

/* ---------------- route+scroll snapshot (silent re-auth) ---------------- */

export interface UiSnapshot {
  path: string;
  scroll: number;
}

const SNAPSHOT_KEY = "aether.ui_snapshot";

/** Save the current route + scroll position to sessionStorage right before
 *  the 401 handler rotates the refresh token / hard-logs out. sessionStorage
 *  (not localStorage) so it can never outlive the tab. */
export function saveUiSnapshot(snapshot: UiSnapshot): void {
  try {
    sessionStorage.setItem(SNAPSHOT_KEY, JSON.stringify(snapshot));
  } catch {
    /* storage full or unavailable — snapshot is best-effort */
  }
}

/** Read + clear the snapshot (single use, right after a successful login). */
export function popUiSnapshot(): UiSnapshot | null {
  try {
    const raw = sessionStorage.getItem(SNAPSHOT_KEY);
    if (!raw) return null;
    sessionStorage.removeItem(SNAPSHOT_KEY);
    const parsed = JSON.parse(raw) as UiSnapshot;
    if (typeof parsed?.path !== "string" || !parsed.path) return null;
    return { path: parsed.path, scroll: typeof parsed.scroll === "number" ? parsed.scroll : 0 };
  } catch {
    return null;
  }
}
