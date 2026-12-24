import { create } from "zustand";

export interface SessionUser {
  id: string;
  email: string;
  full_name: string;
  display_name: string;
  timezone: string;
  language: string;
  email_verified: boolean;
  is_2fa_enabled: boolean;
  is_platform_admin: boolean;
  has_avatar: boolean;
  public_slug: string | null;
}

interface AuthState {
  accessToken: string | null;
  user: SessionUser | null;
  challengeToken: string | null;
  impersonation: { adminId: string } | null;
  setAccessToken: (access: string) => void;
  setUser: (user: SessionUser | null) => void;
  setChallenge: (token: string | null) => void;
  setImpersonation: (info: { adminId: string } | null) => void;
  logout: () => void;
}

const storedAccess = localStorage.getItem("aether.access");
const storedUser = localStorage.getItem("aether.user");

// The refresh token lives ONLY in the httpOnly `aether_rt` cookie
// (path /api/v1/auth/, set by login/2fa/refresh responses). It is never
// stored in localStorage. Purge any legacy copy left by older builds.
localStorage.removeItem("aether.refresh");

export const useAuthStore = create<AuthState>((set) => ({
  accessToken: storedAccess,
  user: storedUser ? (JSON.parse(storedUser) as SessionUser) : null,
  challengeToken: null,
  impersonation: null,
  setAccessToken: (access) => {
    localStorage.setItem("aether.access", access);
    set({ accessToken: access });
  },
  setUser: (user) => {
    if (user) localStorage.setItem("aether.user", JSON.stringify(user));
    else localStorage.removeItem("aether.user");
    set({ user });
  },
  setChallenge: (token) => set({ challengeToken: token }),
  setImpersonation: (info) => set({ impersonation: info }),
  logout: () => {
    // Everything under the aether.* namespace is session-scoped: access
    // token, profile, active org slug, dev try-it key, theme, locale…
    // Nuke the whole namespace so no credential or identifier survives.
    const doomed: string[] = [];
    for (let i = 0; i < localStorage.length; i++) {
      const key = localStorage.key(i);
      if (key && key.startsWith("aether.")) doomed.push(key);
    }
    for (const key of doomed) localStorage.removeItem(key);
    set({ accessToken: null, user: null, challengeToken: null, impersonation: null });
  },
}));

/** The first/active org slug, persisted after login and whenever the org
 *  list loads. Read by feature pages that need an org slug outside the
 *  /org/:slug route (e.g. group polls). */
export function getActiveOrgSlug(): string | null {
  return localStorage.getItem("aether.org_slug");
}

export function setActiveOrgSlug(slug: string | null | undefined): void {
  if (slug) localStorage.setItem("aether.org_slug", slug);
  else localStorage.removeItem("aether.org_slug");
}

export function decodeJwtPayload(token: string): Record<string, unknown> | null {
  try {
    const payload = token.split(".")[1];
    const json = atob(payload.replace(/-/g, "+").replace(/_/g, "/"));
    return JSON.parse(json);
  } catch {
    return null;
  }
}
