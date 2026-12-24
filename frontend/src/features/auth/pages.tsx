import * as React from "react";
import { Link, Navigate, Outlet, useNavigate, useSearchParams } from "react-router-dom";
import { useTranslation } from "react-i18next";
import { useMutation, useQuery } from "@tanstack/react-query";
import { CheckCircle2, Gift, MailCheck } from "lucide-react";

import {
  BRAND_META, GithubLogo, GoogleLogo, MicrosoftLogo, AppleLogo, FacebookLogo,
  LinkedinLogo, DiscordLogo, XLogo, GitlabLogo, BitbucketLogo, AmazonLogo,
  SpotifyLogo, RedditLogo, SlackLogo, TwitchLogo,
} from "@/components/brand/logos";

import { ApiError, get, patch, post } from "@/lib/api";
import { setActiveOrgSlug, useAuthStore, type SessionUser } from "@/lib/auth";
import { popUiSnapshot } from "@/lib/configStatus";
import i18n from "@/lib/i18n";
import AltchaField from "@/components/AltchaField";
import { Button } from "@/components/ui/button";
import { Card, CardContent } from "@/components/ui/card";
import { Checkbox, Field, Input } from "@/components/ui/input";
import { Spinner } from "@/components/ui/skeleton";
import { Toaster, toast } from "@/components/ui/toast";

/* ---------------- shared ---------------- */

interface LoginResponse {
  access?: string;
  refresh?: string;
  user?: SessionUser;
  challenge_required?: boolean;
  challenge_token?: string;
}

function errorMessage(err: unknown, fallback: string): string {
  return err instanceof Error && err.message ? err.message : fallback;
}

/** Fire-and-forget language preference sync after a successful login. */
function syncLanguagePreference() {
  void patch("/me", { language: i18n.language }).catch(() => undefined);
}

/** Fire-and-forget: resolve the user's first org and persist its slug, so
 *  pages outside /org/:slug (group polls) know the active org. The org
 *  pages refresh this whenever their org lists load. */
function syncActiveOrgSlug() {
  void get<{ slug: string }[] | { items?: { slug: string }[] }>("/orgs")
    .then((data) => {
      const items = Array.isArray(data) ? data : (data.items ?? []);
      setActiveOrgSlug(items[0]?.slug ?? null);
    })
    .catch(() => undefined);
}

function restoreScrollAfterPaint(scroll: number) {
  // Wait for the restored route to commit + paint before restoring scroll.
  requestAnimationFrame(() => requestAnimationFrame(() => window.scrollTo(0, scroll)));
}

function useFinishLogin() {
  const navigate = useNavigate();
  const setAccessToken = useAuthStore((s) => s.setAccessToken);
  const setUser = useAuthStore((s) => s.setUser);
  const setChallenge = useAuthStore((s) => s.setChallenge);
  return React.useCallback(
    (resp: LoginResponse, fromChallenge = false): boolean => {
      if (resp.access && resp.user) {
        // The refresh token arrived as the httpOnly aether_rt cookie — never
        // touch it here. Only the access token is persisted.
        setAccessToken(resp.access);
        setUser(resp.user);
        if (fromChallenge) setChallenge(null);
        syncLanguagePreference();
        syncActiveOrgSlug();
        // Exact restore after a silent re-auth: return to the saved route
        // (typically where a 401 knocked the user out) + scroll position.
        const snap = popUiSnapshot();
        if (snap && !snap.path.startsWith("/login")) {
          navigate(snap.path, { replace: true });
          restoreScrollAfterPaint(snap.scroll);
        } else {
          navigate("/dashboard", { replace: true });
        }
        return true;
      }
      return false;
    },
    [navigate, setAccessToken, setUser, setChallenge],
  );
}

function ErrorText({ children }: { children: React.ReactNode }) {
  if (!children) return null;
  return (
    <p role="alert" className="text-sm text-destructive">
      {children}
    </p>
  );
}

/* ---------------- layout ---------------- */

export function AuthLayoutRoute() {
  const { t } = useTranslation();
  const accessToken = useAuthStore((s) => s.accessToken);
  return (
    <div className="flex min-h-screen flex-col items-center justify-center bg-background/60 px-4 py-10">
      <Toaster />
      <Link to="/" className="mb-6 flex items-center gap-2">
        <img src="/favicon-64.png" alt="" className="h-8 w-8" />
        <img src="/logo-light.png" alt="AetherSchedule" className="h-5 dark:hidden" />
        <img src="/logo-dark.png" alt="AetherSchedule" className="hidden h-5 dark:block" />
      </Link>
      <Card className="w-full max-w-md shadow-md">
        <CardContent className="p-6 sm:p-8">{accessToken ? <Navigate to="/dashboard" replace /> : <Outlet />}</CardContent>
      </Card>
    </div>
  );
}

/* ---------------- login ---------------- */

export function Login() {
  const { t } = useTranslation();
  const navigate = useNavigate();
  const setChallenge = useAuthStore((s) => s.setChallenge);
  const finish = useFinishLogin();
  const [email, setEmail] = React.useState("");
  const [password, setPassword] = React.useState("");
  const [remember, setRemember] = React.useState(true);
  const [error, setError] = React.useState<string | null>(null);

  const login = useMutation({
    mutationFn: () => post<LoginResponse>("/auth/login", { email, password, remember }),
    onSuccess: (resp) => {
      if (resp.challenge_required && resp.challenge_token) {
        setChallenge(resp.challenge_token);
        navigate("/2fa");
        return;
      }
      if (!finish(resp)) setError(t("common.error"));
    },
    onError: (err: unknown) => setError(errorMessage(err, t("common.error"))),
  });

  return (
    <form
      className="space-y-4"
      onSubmit={(e) => {
        e.preventDefault();
        setError(null);
        login.mutate();
      }}
    >
      <div>
        <h1 className="text-xl font-semibold">{t("auth.loginTitle")}</h1>
        <p className="mt-1 text-sm text-muted-foreground">{t("auth.loginSubtitle")}</p>
      </div>
      <Field label={t("common.email")} required>
        <Input type="email" autoComplete="email" value={email} onChange={(e) => setEmail(e.target.value)} required />
      </Field>
      <Field label={t("common.password")} required>
        <Input type="password" autoComplete="current-password" value={password} onChange={(e) => setPassword(e.target.value)} required />
      </Field>
      <div className="flex items-center justify-between text-sm">
        <label className="flex cursor-pointer items-center gap-2">
          <Checkbox checked={remember} onChange={(e) => setRemember(e.target.checked)} />
          {t("auth.rememberMe")}
        </label>
        <Link to="/forgot" className="text-primary hover:underline">
          {t("auth.forgot")}
        </Link>
      </div>
      <ErrorText>{error}</ErrorText>
      <Button type="submit" className="w-full" loading={login.isPending}>
        {t("auth.signIn")}
      </Button>
      <SocialLoginButtons />
      <p className="text-center text-sm text-muted-foreground">
        <Link to="/register" className="text-primary hover:underline">
          {t("auth.goToRegister")}
        </Link>
      </p>
    </form>
  );
}

/* ---------------- register ---------------- */

export function Register() {
  const { t } = useTranslation();
  const [fullName, setFullName] = React.useState("");
  const [email, setEmail] = React.useState("");
  const [password, setPassword] = React.useState("");
  const [tos, setTos] = React.useState(false);
  const [privacy, setPrivacy] = React.useState(false);
  const [consentError, setConsentError] = React.useState<string | null>(null);
  const [emailError, setEmailError] = React.useState<string | null>(null);
  const [passwordError, setPasswordError] = React.useState<string | null>(null);
  const [formError, setFormError] = React.useState<string | null>(null);
  const [altcha, setAltcha] = React.useState<string | null>(null);
  const [done, setDone] = React.useState(false);

  const register = useMutation({
    mutationFn: () => post("/auth/register", { full_name: fullName, email, password, tos_accepted: tos, privacy_accepted: privacy, altcha }),
    onSuccess: () => setDone(true),
    onError: (err: unknown) => {
      if (err instanceof ApiError && err.code === "weak_password") setPasswordError(err.message);
      else if (err instanceof ApiError && err.code === "email_taken") setEmailError(err.message);
      else setFormError(errorMessage(err, t("common.error")));
      setAltcha(null); // consumed challenge — require a fresh solve on retry
    },
  });

  if (done) {
    return (
      <div className="space-y-4 text-center">
        <MailCheck className="mx-auto h-12 w-12 text-emerald-500" />
        <h1 className="text-xl font-semibold">{t("auth.registerTitle")}</h1>
        <p className="text-sm text-muted-foreground">{t("auth.checkEmail")}</p>
        <p className="mx-auto inline-flex items-center gap-1.5 rounded-full bg-emerald-100 px-3 py-1 text-xs font-semibold text-emerald-700 dark:bg-emerald-950 dark:text-emerald-400">
          <Gift className="h-3.5 w-3.5" />
          {t("auth.accountWelcomeNote")}
        </p>
        <Link to="/login" className="block text-sm text-primary hover:underline">
          {t("auth.backToLogin")}
        </Link>
      </div>
    );
  }

  return (
    <form
      className="space-y-4"
      onSubmit={(e) => {
        e.preventDefault();
        setConsentError(null);
        setEmailError(null);
        setPasswordError(null);
        setFormError(null);
        if (!tos || !privacy) {
          setConsentError(t("auth.consentRequired"));
          return;
        }
        if (!altcha) {
          setFormError(t("captcha.error"));
          return;
        }
        register.mutate();
      }}
    >
      <div>
        <h1 className="text-xl font-semibold">{t("auth.registerTitle")}</h1>
        <p className="mt-1 text-sm text-muted-foreground">{t("auth.registerSubtitle")}</p>
      </div>
      <Field label={t("auth.fullName")} required>
        <Input autoComplete="name" value={fullName} onChange={(e) => setFullName(e.target.value)} required />
      </Field>
      <Field label={t("common.email")} required error={emailError ?? undefined}>
        <Input type="email" autoComplete="email" value={email} onChange={(e) => setEmail(e.target.value)} required />
      </Field>
      <Field label={t("common.password")} required error={passwordError ?? undefined} hint={t("auth.passwordHint")}>
        <Input type="password" autoComplete="new-password" value={password} onChange={(e) => setPassword(e.target.value)} required />
      </Field>
      <div className="space-y-2 rounded-md border p-3">
        <label className="flex cursor-pointer items-start gap-2 text-sm">
          <Checkbox className="mt-0.5" checked={tos} onChange={(e) => setTos(e.target.checked)} />
          <span>{t("auth.acceptTos")}</span>
        </label>
        <label className="flex cursor-pointer items-start gap-2 text-sm">
          <Checkbox className="mt-0.5" checked={privacy} onChange={(e) => setPrivacy(e.target.checked)} />
          <span>{t("auth.acceptPrivacy")}</span>
        </label>
        <ErrorText>{consentError}</ErrorText>
      </div>
      <AltchaField onChange={setAltcha} />
      <ErrorText>{formError}</ErrorText>
      <Button type="submit" className="w-full" loading={register.isPending}>
        {t("auth.signUp")}
      </Button>
      <p className="text-center text-sm text-muted-foreground">
        <Link to="/login" className="text-primary hover:underline">
          {t("auth.goToLogin")}
        </Link>
      </p>
    </form>
  );
}

/* ---------------- forgot password ---------------- */

export function ForgotPassword() {
  const { t } = useTranslation();
  const [email, setEmail] = React.useState("");
  const [altcha, setAltcha] = React.useState<string | null>(null);
  const [sent, setSent] = React.useState(false);

  // Always show the "reset sent" state once submitted — never leak whether the
  // account exists, even if the request fails.
  const forgot = useMutation({
    mutationFn: () => post("/auth/forgot-password", { email, altcha }),
    onSettled: () => setSent(true),
  });

  if (sent) {
    return (
      <div className="space-y-4 text-center">
        <MailCheck className="mx-auto h-12 w-12 text-emerald-500" />
        <h1 className="text-xl font-semibold">{t("auth.forgotTitle")}</h1>
        <p className="text-sm text-muted-foreground">{t("auth.resetSent")}</p>
        <Link to="/login" className="block text-sm text-primary hover:underline">
          {t("auth.backToLogin")}
        </Link>
      </div>
    );
  }

  return (
    <form
      className="space-y-4"
      onSubmit={(e) => {
        e.preventDefault();
        forgot.mutate();
      }}
    >
      <div>
        <h1 className="text-xl font-semibold">{t("auth.forgotTitle")}</h1>
        <p className="mt-1 text-sm text-muted-foreground">{t("auth.loginSubtitle")}</p>
      </div>
      <Field label={t("common.email")} required>
        <Input type="email" autoComplete="email" value={email} onChange={(e) => setEmail(e.target.value)} required />
      </Field>
      <AltchaField onChange={setAltcha} />
      <Button
        type="submit"
        className="w-full"
        loading={forgot.isPending}
        onClick={(e) => {
          if (!altcha) {
            e.preventDefault();
            toast.error(t("captcha.error"));
          }
        }}
      >
        {t("auth.sendResetLink")}
      </Button>
      <p className="text-center text-sm">
        <Link to="/login" className="text-primary hover:underline">
          {t("auth.backToLogin")}
        </Link>
      </p>
    </form>
  );
}

/* ---------------- reset password ---------------- */

export function ResetPassword() {
  const { t } = useTranslation();
  const navigate = useNavigate();
  const [sp] = useSearchParams();
  const token = sp.get("token") ?? "";
  const [password, setPassword] = React.useState("");
  const [confirm, setConfirm] = React.useState("");
  const [fieldError, setFieldError] = React.useState<string | null>(null);
  const [formError, setFormError] = React.useState<string | null>(null);

  const reset = useMutation({
    mutationFn: () => post("/auth/reset-password", { token, new_password: password }),
    onSuccess: () => {
      toast.success(t("auth.passwordChanged"));
      navigate("/login", { replace: true });
    },
    onError: (err: unknown) => setFormError(errorMessage(err, t("common.error"))),
  });

  if (!token) {
    return <p className="text-sm text-muted-foreground">{t("auth.noTokenPrompt")}</p>;
  }

  return (
    <form
      className="space-y-4"
      onSubmit={(e) => {
        e.preventDefault();
        setFieldError(null);
        setFormError(null);
        if (password !== confirm) {
          setFieldError(t("auth.passwordMismatch"));
          return;
        }
        reset.mutate();
      }}
    >
      <div>
        <h1 className="text-xl font-semibold">{t("auth.resetTitle")}</h1>
        <p className="mt-1 text-sm text-muted-foreground">{t("auth.passwordHint")}</p>
      </div>
      <Field label={t("auth.newPassword")} required>
        <Input type="password" autoComplete="new-password" value={password} onChange={(e) => setPassword(e.target.value)} required />
      </Field>
      <Field label={t("auth.confirmNewPassword")} required error={fieldError ?? undefined}>
        <Input type="password" autoComplete="new-password" value={confirm} onChange={(e) => setConfirm(e.target.value)} required />
      </Field>
      <ErrorText>{formError}</ErrorText>
      <Button type="submit" className="w-full" loading={reset.isPending}>
        {t("auth.resetPassword")}
      </Button>
    </form>
  );
}

/* ---------------- verify email ---------------- */

export function VerifyEmail() {
  const { t } = useTranslation();
  const [sp] = useSearchParams();
  const token = sp.get("token") ?? "";
  const started = React.useRef(false);
  const verify = useMutation({
    mutationFn: () => post("/auth/verify-email", { token }),
  });

  React.useEffect(() => {
    if (!token || started.current) return;
    started.current = true;
    verify.mutate();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [token]);

  if (!token) return <p className="text-sm text-muted-foreground">{t("auth.noTokenPrompt")}</p>;
  if (verify.isPending) return <Spinner />;
  if (verify.isError) return <ErrorText>{errorMessage(verify.error, t("common.error"))}</ErrorText>;
  if (verify.isSuccess) {
    return (
      <div className="space-y-4 text-center">
        <CheckCircle2 className="mx-auto h-12 w-12 text-emerald-500" />
        <h1 className="text-xl font-semibold">{t("auth.verifyTitle")}</h1>
        <p className="text-sm text-muted-foreground">{t("auth.verified")}</p>
        <Link to="/login" className="block text-sm text-primary hover:underline">
          {t("auth.backToLogin")}
        </Link>
      </div>
    );
  }
  return null;
}

/* ---------------- two-factor challenge ---------------- */

export function TwoFactorChallenge() {
  const { t } = useTranslation();
  const challengeToken = useAuthStore((s) => s.challengeToken);
  const finish = useFinishLogin();
  const [code, setCode] = React.useState("");
  const [mode, setMode] = React.useState<"code" | "recovery">("code");
  const [error, setError] = React.useState<string | null>(null);

  const challenge = useMutation({
    mutationFn: () =>
      post<LoginResponse>(
        "/auth/2fa/challenge",
        mode === "code" ? { challenge_token: challengeToken, code } : { challenge_token: challengeToken, recovery_code: code },
      ),
    onSuccess: (resp) => {
      if (!finish(resp, true)) setError(t("common.error"));
    },
    onError: (err: unknown) => {
      if (err instanceof ApiError && err.status === 401) setError(t("auth.invalidCode"));
      else setError(errorMessage(err, t("common.error")));
    },
  });

  if (!challengeToken) return <Navigate to="/login" replace />;

  const valid = mode === "code" ? /^\d{6}$/.test(code) : code.trim().length > 0;

  return (
    <form
      className="space-y-4"
      onSubmit={(e) => {
        e.preventDefault();
        setError(null);
        challenge.mutate();
      }}
    >
      <div className="text-center">
        <h1 className="text-xl font-semibold">{t("auth.twoFactorTitle")}</h1>
        <p className="mt-1 text-sm text-muted-foreground">
          {mode === "code" ? t("auth.twoFactorSubtitle") : t("auth.recoveryCode")}
        </p>
      </div>
      <Input
        value={code}
        onChange={(e) => setCode(e.target.value)}
        inputMode={mode === "code" ? "numeric" : "text"}
        autoComplete="one-time-code"
        maxLength={mode === "code" ? 6 : undefined}
        placeholder={mode === "code" ? "••••••" : undefined}
        className={mode === "code" ? "text-center text-lg tracking-[0.4em]" : undefined}
        autoFocus
      />
      <ErrorText>{error}</ErrorText>
      <Button type="submit" className="w-full" disabled={!valid} loading={challenge.isPending}>
        {t("auth.verify")}
      </Button>
      <p className="text-center text-sm">
        <button
          type="button"
          className="text-primary hover:underline"
          onClick={() => {
            setMode(mode === "code" ? "recovery" : "code");
            setCode("");
            setError(null);
          }}
        >
          {mode === "code" ? t("auth.useRecoveryCode") : t("auth.backToCode")}
        </button>
      </p>
    </form>
  );
}


/* ---------------- social login (django-allauth) ---------------- */

export const SOCIAL_LOGOS: Record<string, React.ComponentType<{ className?: string }>> = {
  google: GoogleLogo,
  microsoft: MicrosoftLogo,
  github: GithubLogo,
  apple: AppleLogo,
  facebook: FacebookLogo,
  linkedin: LinkedinLogo,
  discord: DiscordLogo,
  x: XLogo,
  gitlab: GitlabLogo,
  bitbucket: BitbucketLogo,
  amazon: AmazonLogo,
  spotify: SpotifyLogo,
  reddit: RedditLogo,
  slack: SlackLogo,
  twitch: TwitchLogo,
};

interface SocialProviderInfo {
  id: string;
  label: string;
  enabled: boolean;
  login_url: string | null;
}

interface SocialProvidersResponse {
  providers: SocialProviderInfo[];
  any_enabled: boolean;
}

export function SocialLoginButtons() {
  const { t } = useTranslation();
  const query = useQuery<SocialProvidersResponse>({
    queryKey: ["social-providers"],
    queryFn: () => get<SocialProvidersResponse>("/auth/social/providers"),
    staleTime: 60_000,
  });
  const enabled = (query.data?.providers ?? []).filter((p) => p.enabled);
  if (!enabled.length) return null;
  return (
    <div className="space-y-2">
      <div className="relative text-center text-2xs uppercase tracking-wide text-muted-foreground">
        <span className="relative z-10 bg-card px-2">{t("auth.orContinueWith")}</span>
        <span className="absolute left-0 top-1/2 h-px w-full bg-border" aria-hidden />
      </div>
      <div className="grid grid-cols-2 gap-2">
        {enabled.map((p) => {
          const Logo = SOCIAL_LOGOS[p.id];
          return (
            <a
              key={p.id}
              href={p.login_url ?? "#"}
              className="flex items-center justify-center gap-2 rounded-md border px-3 py-2 text-sm font-medium transition-colors hover:bg-accent"
              onClick={(e) => { if (!p.login_url) e.preventDefault(); }}
            >
              {Logo && <Logo className="h-4 w-4" />}
              {p.label}
            </a>
          );
        })}
      </div>
    </div>
  );
}

/* ---------------- social auth callback (exchange code for JWT) ---------------- */

export function SocialCallback() {
  const { t } = useTranslation();
  const navigate = useNavigate();
  const [params] = useSearchParams();
  const finish = useFinishLogin();
  const [error, setError] = React.useState<string | null>(null);
  const code = params.get("code");
  const exchangedRef = React.useRef(false);

  React.useEffect(() => {
    if (!code || exchangedRef.current) {
      if (!code) setError(t("auth.invalidCode"));
      return;
    }
    exchangedRef.current = true;
    post<LoginResponse>("/auth/social/exchange", { code })
      .then((resp) => {
        if (!finish(resp)) setError(t("auth.invalidCode"));
      })
      .catch(() => setError(t("auth.invalidCode")));
  }, [code, finish, navigate, t]);

  return (
    <div className="space-y-4 text-center">
      <h1 className="text-xl font-semibold">{t("auth.socialSigningIn")}</h1>
      {error ? (
        <>
          <ErrorText>{error}</ErrorText>
          <Button onClick={() => navigate("/login")}>{t("auth.backToLogin")}</Button>
        </>
      ) : (
        <Spinner />
      )}
    </div>
  );
}
